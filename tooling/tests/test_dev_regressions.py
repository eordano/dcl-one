"""CI inventory fixtures and a dependency-free Cargo build-context regression."""
import importlib.util
import json
import re
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("regressions", ROOT / "tooling/dev-regressions.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def cut_shard(rows, shard=None, table="", locale="C"):
    """Runs the shard cut of tooling/catalyst-test.sh over (source, kind, executable) rows and a table."""
    script = (ROOT / "tooling/catalyst-test.sh").read_text()
    select = script[script.index('shard="${CATALYST_TEST_SHARD:-1/1}"'):script.index('if [ "$planned" = true ]; then')]
    with tempfile.TemporaryDirectory() as logs:
        Path(logs, "binaries").write_text("".join("\t".join(row) + "\n" for row in rows))
        Path(logs, "durations").write_text(table)
        env = {**os.environ, "logs": logs, "durations": str(Path(logs, "durations")), "LC_ALL": locale}
        for variable in ("CATALYST_TEST_SHARD", "CATALYST_TEST_DOC_SHARD", guard.EXTERNAL_SHARD):
            env.pop(variable, None)
        if shard is not None:
            env["CATALYST_TEST_SHARD"] = shard
        result = subprocess.run(["bash", "-euo", "pipefail", "-c", select], env=env, capture_output=True, text=True)
        listed = Path(logs, "shard").read_text().splitlines() if result.returncode == 0 else []
        return result.returncode, listed, result.stderr


class AuthStressTests(unittest.TestCase):
    def test_external_timeout_preserves_partial_diagnostics_and_failure(self):
        for output in (b'RPC_WORKLOAD_latest\nFD count=42\n\xff',
                       'RPC_WORKLOAD_latest\nFD count=42\n', None):
            for show_output in (False, True):
                with self.subTest(output=output, show_output=show_output):
                    error = subprocess.TimeoutExpired(['fixture'], 210, output=output)
                    with mock.patch.object(guard, 'external_inventory'), \
                            mock.patch.object(guard.subprocess, 'run', side_effect=error) as execute, \
                            mock.patch('builtins.print') as printed, \
                            mock.patch.object(guard, 'verify_external_result') as verify, \
                            self.assertRaises(subprocess.TimeoutExpired) as raised:
                        guard.run_external('fixture', 'required', show_output=show_output)
                    self.assertIs(raised.exception, error)
                    expected = output.decode(errors='replace') if isinstance(output, bytes) else output or ''
                    printed.assert_any_call(expected, flush=True)
                    self.assertEqual(execute.call_args.kwargs['timeout'], 210)
                    self.assertEqual(execute.call_args.kwargs['stderr'], subprocess.STDOUT)
                    verify.assert_not_called()

    def test_auth_stress_compiles_same_graph_and_runs_exact_ignored_body_once(self):
        with mock.patch.object(guard, 'compiled_targets', return_value={'dcl_auth': 'fixture'}) as compile, \
                mock.patch.object(guard, 'run_external') as execute:
            guard.check_auth_stress()
        compile.assert_called_once_with(guard.SELECTION.split(), ROOT / 'services/catalyst',
                                        selected={'dcl_auth'}, kind='lib')
        execute.assert_called_once_with('fixture', guard.AUTH_STRESS, show_output=True)

    def test_auth_stress_never_displaces_ordinary_controls(self):
        name = 'rpc_validator::tests::controlled_rpc_workload_measures_latest_and_fallback_at_the_verification_envelope'
        self.assertIn(name, guard.MANDATORY_ARCHIPELAGO[('dcl_auth', 'lib')])
        self.assertNotIn(guard.AUTH_STRESS, guard.MANDATORY_ARCHIPELAGO[('dcl_auth', 'lib')])
        self.assertNotIn(guard.AUTH_STRESS, [name for _, _, name in guard.EXTERNAL])
        for script in ['tooling/dev-test.sh', 'tooling/catalyst-test.sh']:
            self.assertNotIn('prepare_catalyst_test_resources', (ROOT / script).read_text())

    def test_auth_stress_preserves_successful_workload_output_and_rejects_missing_target(self):
        name = guard.AUTH_STRESS
        output = f'test {name} ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored; 9 filtered out; finished in 0.01s\n'
        with mock.patch.object(guard, 'run', side_effect=[f'{name}: test\n', f'{name}: test\n']), \
                mock.patch.object(guard.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output)) as execute:
            guard.run_external('fixture', name, show_output=True)
        self.assertIn('--show-output', execute.call_args.args[0])
        with mock.patch.object(guard, 'compiled_targets', return_value={}), \
                mock.patch.object(guard, 'run_external') as execute, \
                self.assertRaisesRegex(ValueError, 'auth stress library target missing'):
            guard.check_auth_stress()
        execute.assert_not_called()


class CatalystV8Tests(unittest.TestCase):
    def test_cargo_in_catalyst_links_the_nix_v8_and_nowhere_else(self):
        archive = "/nix/store/example-librusty_v8.a"
        with mock.patch.dict(os.environ, {"CATALYST_RUSTY_V8_ARCHIVE": archive}):
            os.environ.pop("RUSTY_V8_ARCHIVE", None)
            self.assertEqual(guard.catalyst_env(ROOT / "services/catalyst")["RUSTY_V8_ARCHIVE"], archive)
            self.assertEqual(guard.catalyst_env(ROOT / "services/catalyst/worlds")["RUSTY_V8_ARCHIVE"], archive)
            self.assertIsNone(guard.catalyst_env(ROOT))
            self.assertIsNone(guard.catalyst_env(ROOT / "rendering/bevy-explorer/source"))
        with mock.patch.dict(os.environ, {"CATALYST_RUSTY_V8_ARCHIVE": ""}):
            self.assertIsNone(guard.catalyst_env(ROOT / "services/catalyst"))

    def test_run_passes_the_catalyst_environment(self):
        with mock.patch.dict(os.environ, {"CATALYST_RUSTY_V8_ARCHIVE": "/nix/store/example-librusty_v8.a"}):
            out = guard.run(["bash", "-c", 'echo "${RUSTY_V8_ARCHIVE-unset}"'], ROOT / "services/catalyst")
            self.assertEqual(out.strip(), "/nix/store/example-librusty_v8.a")
            os.environ.pop("RUSTY_V8_ARCHIVE", None)
            self.assertEqual(guard.run(["bash", "-c", 'echo "${RUSTY_V8_ARCHIVE-unset}"'], ROOT).strip(), "unset")


class InventoryTests(unittest.TestCase):
    def test_assignment_fifo_bodies_cannot_disappear_or_be_ignored(self):
        cases = {
            ("sockets_2", "test"): [
                "archipelago_feed_stats::assignment_pressure_preserves_fifo_and_rejects_oversize",
            ],
            ("catalyst_comms", "lib"): [
                "archipelago::registry::tests::full_assignment_retries_even_after_older_accepted_frames_flush",
                "archipelago::ws::io::bounds_tests::blocked_direct_output_keeps_original_stamp_while_servicing_full_mailbox",
                "archipelago::registry::mailbox::tests::capacity_follows_accepted_assignments_through_validation_until_drop",
                "archipelago::registry::mailbox::tests::occupancy_deadline_survives_handoff_and_resets_only_after_release",
                "archipelago::ws::io::bounds_tests::full_queue_preserves_accepted_frames_and_rejects_later_assignments",
            ],
            ("sockets_1", "test"): [
                "archipelago_ws_island_dedup::production_ping_at_full_mailbox_delivers_pong_and_every_accepted_assignment",
                "archipelago_ws_island_dedup::production_full_mailbox_ping_preserves_kick_restart_and_retirement",
                "archipelago_ws_island_dedup::assignment_fifo_crosses_mailbox_validation_and_physical_writer_in_order",
                "archipelago_ws_island_dedup::assignment_capacity_stays_charged_through_validation_and_physical_flush",
                "archipelago_ws_island_dedup::full_assignment_budget_keeps_terminal_kick_and_releases_cancelled_work",
                "archipelago_ws_island_dedup::an_assignment_backlog_preserves_every_accepted_room_in_order",
                "archipelago_ws_island_dedup::source_contract_dedup_compares_received_assignment_bytes",
                "archipelago_ws_island_dedup::a_suppressed_repeat_does_not_extend_the_original_acceptance_window",
            ],
        }
        for target, names in cases.items():
            required = guard.MANDATORY_ARCHIPELAGO[target]
            normal = "".join(f"{name}: test\n" for name in required)
            guard.verify(required, normal, "", str(target))
            for name in names:
                self.assertIn(name, required)
                for changed, ignored in [(normal.replace(f"{name}: test\n", ""), ""),
                                         (normal, f"{name}: test\n")]:
                    with self.subTest(target=target, name=name), self.assertRaises(ValueError):
                        guard.verify(required, changed, ignored, str(target))

    def test_maintenance_review_regressions_resolve_exact_source_and_inventory(self):
        cases = {
            "comms/src/gatekeeper/admission/cluster/fence.rs": ("gatekeeper::admission::cluster::fence::tests::", [
                "selected_replay_rotates_beyond_queue_capacity_without_a_global_tick_and_retains_old_sources",
                "healthy_owned_replay_waits_for_renewal_but_a_new_desire_is_due_immediately",
            ]),
            "comms/src/gatekeeper/admission/cluster/subscriber/tests.rs": ("gatekeeper::admission::cluster::subscriber::tests::", [
                "shutdown_settles_all_selected_targets_independently_of_due_maintenance_filter",
            ]),
            "comms/src/gatekeeper/admission/cluster/subscriber/wallet_queue/tests.rs": ("gatekeeper::admission::cluster::subscriber::wallet_queue::tests::", [
                "maintenance_has_lifetime_credit_item_and_running_bounds_with_event_headroom",
                "maintenance_credit_remains_charged_until_uncertain_mutation_settles",
                "maintenance_capacity_notifications_refill_more_than_the_global_queue_without_a_timer",
                "an_urgent_retry_keeps_its_cold_credit_and_cannot_overtake_earlier_wallet_work",
            ]),
        }
        required = guard.MANDATORY_ARCHIPELAGO[("catalyst_comms", "lib")]
        for path, (prefix, names) in cases.items():
            source = (ROOT / "services/catalyst" / path).read_text()
            for name in names:
                self.assertEqual(len(re.findall(r"\bfn\s+" + name + r"\s*\(", source)), 1)
                self.assertEqual(required.count(prefix + name), 1)

    def test_selected_retirement_catalog_resolves_source_and_started_runtime_cases(self):
        cases = [
            ("tests/pulse_cluster_lookup.rs", "pulse_cluster_lookup::", [
                "real_selection_retirement_exchange_requires_complete_absence_and_exact_source",
            ]),
            ("comms/src/protocol/bus/cluster.rs", "protocol::bus::cluster::tests::", [
                "selection_retirement_codec_is_exact_bounded_and_negative_only",
            ]),
            ("comms/src/pulse/cluster/assignments.rs", "pulse::cluster::assignments::current_tests::", [
                "retirement_requires_complete_absence_and_survives_record_and_control_gc",
                "retirement_withholds_blocked_pending_and_successor_current_evidence",
            ]),
            ("tests/comms_v4_assignment_fence/recovery.rs", "comms_v4_assignment_fence::recovery::", [
                "started_selected_periodic_retirement_reclaims_capacity_across_native_and_legacy_churn",
                "started_selected_retirement_rejects_a_delayed_negative_after_native_reconnect_or_successor",
                "started_selected_retirement_retains_uncertain_attempt_credit_until_exact_sql_settlement",
                "started_selected_retirement_waits_for_a_lease_and_preserves_a_real_foreign_successor",
            ]),
        ]
        for path, prefix, names in cases:
            target = ("sockets_2", "test") if path == "tests/pulse_cluster_lookup.rs" else (("node_2", "test") if path.startswith("tests/") else ("catalyst_comms", "lib"))
            required = guard.MANDATORY_ARCHIPELAGO[target]
            source = (ROOT / "services/catalyst" / path).read_text(encoding="utf-8")
            bodies = re.findall(r"#\[(?:tokio::)?test(?:\([^\]]*\))?\]\s*(?:async\s+)?fn\s+(\w+)", source)
            for name in names:
                with self.subTest(target=target, name=name):
                    self.assertIn(prefix + name, required)
                    self.assertEqual(bodies.count(name), 1)

    def test_configured_socket_catalog_and_guards_resolve_current_source_names(self):
        target, group = "archipelago_control_extensions_websocket", "sockets_2"
        catalog = json.loads((ROOT / "tooling/dev-regressions.json").read_text(encoding="utf-8"))
        selected = set(catalog["catalyst"][group]) | set(guard.MANDATORY_ARCHIPELAGO[(group, "test")])
        required = {name.removeprefix(target + "::") for name in selected if name.startswith(target + "::")}
        source = (ROOT / "services/catalyst/tests" / (target + ".rs")).read_text(encoding="utf-8")
        bodies = re.findall(r"#\[(?:tokio::)?test(?:\([^\]]*\))?\]\s*(?:async\s+)?fn\s+(\w+)", source)
        for name in sorted(required):
            with self.subTest(name=name):
                self.assertEqual(bodies.count(name), 1, "mandatory selectors must track the actual current socket test body")
        self.assertIn("configured_replica_signaling_cannot_steal_a_fresh_foreign_room", required)

    def test_bot_review_bodies_are_bound_to_their_existing_targets(self):
        bodies = {
            ("catalyst_comms", "lib"): [
                "archipelago::observations::tests::saturated_heartbeats_cannot_drop_or_overtake_a_waiting_disconnect",
                "archipelago::observations::tests::disconnect_waiters_retain_admission_credit_across_repeated_churn",
                "archipelago::observations::tests::disconnect_admission_ignores_link_readiness_but_counts_bus_and_shutdown_loss",
                "archipelago::observations::tests::refused_observations_count_every_loss_without_logging_on_the_socket_path",
                "pulse::statistics::tests::draining_changes_releases_bytes_while_the_backlog_stays_nonempty",
                "stats::tests::indexed_changes_preserve_order_and_rebuild_after_removal_and_recovery",
                "stats::tests::content_tests::thumbnail_only_sql_matches_full_projection_for_metadata_and_selection_variants",
                "gatekeeper::bus::broker::tests::terminal_submission_waits_for_capacity_without_admission_readiness",
                "gatekeeper::bus::broker::tests::cancelled_terminal_heads_cannot_publish_after_a_link_rebuild",
                "gatekeeper::bus::broker::tests::retained_head_is_bounded_and_cancellation_before_sdk_start_prevents_publication",
                "gatekeeper::bus::broker::tests::retained_capability_rejects_every_non_disconnect_payload",
                "archipelago::observations::tests::shutdown_deadline_cancels_unsubmitted_disconnect_and_counts_all_forced_loss_once",
                "gatekeeper::bus::broker::tests::retained_sdk_deadline_and_link_changes_leave_submission_unconfirmed",
                "archipelago::observations::tests::producer_registration_is_lazy_and_recovers_restart_without_replaying_events",
                "pulse::statistics::tests::invalid_observations_are_counted_without_changing_population",
                "pulse::statistics::tests::capacity_refuses_registration_without_forgetting_any_cursor",
                "pulse::statistics::tests::capacity_metrics_report_retention_and_only_refused_registration_attempts",
                "pulse::statistics::tests::candidate_confirmation_and_restart_preserve_exact_fences",
                "pulse::statistics::tests::repeated_handovers_keep_every_outgoing_connectors_events_and_cursors",
                "pulse::statistics::tests::backlog_recovery_retains_complete_state_across_handovers",
            ],
            ("catalyst_content", "lib"): [
                "write_path_tests::a_profile_with_nul_metadata_preserves_the_write_error_and_active_profile",
            ],
            ("sockets_2", "test"): [
                "pulse_nats_live::cancelled_terminal_disconnect_is_not_replayed_after_real_broker_reconnect",
            ],
        }
        for target, names in bodies.items():
            required = guard.MANDATORY_ARCHIPELAGO[target]
            normal = "".join(f"{name}: test\n" for name in required)
            guard.verify(required, normal, "", str(target))
            for name in names:
                self.assertIn(name, required)
                others = normal.replace(f"{name}: test\n", "")
                for changed, ignored in [
                    (others, ""),
                    (others + f"{name}_renamed: test\n", ""),
                    (normal, f"{name}: test\n"),
                    (normal + f"{name}: test\n", ""),
                    (others + f"{name}: benchmark\n", ""),
                ]:
                    with self.subTest(target=target, name=name, changed=changed, ignored=ignored), self.assertRaises(ValueError):
                        guard.verify(required, changed, ignored, str(target))

    def test_statistics_boundary_bodies_remain_required_and_unignored(self):
        targets = {
            ("catalyst_comms", "lib"): [
                "stats::tests::render_tests::f32_position_extremes_and_receipt_rounding_keep_exact_public_bytes",
                "stats::tests::render_tests::discovery_uses_absolute_strict_age_and_advertised_count",
                "stats::tests::content_tests::selected_metadata_keeps_index_key_order_and_distinguishes_omitted_fields",
            ],
            ("catalyst", "lib"): [
                "presence::tests::module_sources::numeric_statistics_reach_about_and_realm_routes_without_signed_narrowing",
                "presence::tests::module_sources::archive_retains_one_statistics_snapshot_while_content_awaits",
            ],
        }
        for target, names in targets.items():
            required = guard.MANDATORY_ARCHIPELAGO[target]
            normal = "".join(f"{name}: test\n" for name in required)
            guard.verify(required, normal, "", str(target))
            for name in names:
                self.assertIn(name, required)
                without = normal.replace(f"{name}: test\n", "")
                for changed, ignored in [(without, ""), (normal, f"{name}: test\n")]:
                    with self.subTest(target=target, name=name), self.assertRaises(ValueError):
                        guard.verify(required, changed, ignored, str(target))

    def test_selected_reader_bodies_cannot_disappear_from_the_ordinary_inventory(self):
        for target in [("catalyst_comms", "lib"), ("sockets_2", "test"), ("node_2", "test")]:
            required = guard.MANDATORY_ARCHIPELAGO[target]
            normal = "".join(f"{name}: test\n" for name in required)
            guard.verify(required, normal, "", str(target))
            for name in required:
                others = normal.replace(f"{name}: test\n", "")
                for changed, ignored in [
                    (others, ""),
                    (others + f"{name}_renamed: test\n", ""),
                    (normal, f"{name}: test\n"),
                    (normal + f"{name}: test\n", ""),
                    (others + f"{name}: benchmark\n", ""),
                ]:
                    with self.subTest(target=target, name=name, changed=changed, ignored=ignored), self.assertRaises(ValueError):
                        guard.verify(required, changed, ignored, str(target))

    def test_rpc_diagnostic_body_cannot_disappear_from_the_ordinary_inventory(self):
        name = "rpc_validator::tests::workload_transport_diagnostics_keep_io_causes_without_endpoint_data"
        required = guard.MANDATORY_ARCHIPELAGO[("dcl_auth", "lib")]
        others = "".join(f"{entry}: test\n" for entry in required if entry != name)
        normal = others + f"{name}: test\n"
        guard.verify(required, normal, "", "auth diagnostics")
        for changed, ignored in [
            (others, ""),
            (others + f"{name}_renamed: test\n", ""),
            (normal, f"{name}: test\n"),
            (normal + f"{name}: test\n", ""),
        ]:
            with self.subTest(normal=changed, ignored=ignored), self.assertRaises(ValueError):
                guard.verify(required, changed, ignored, "auth diagnostics")

    def test_external_result_requires_exact_success_without_skips(self):
        validate = getattr(guard, "verify_external_result", None)
        self.assertTrue(callable(validate), "provisioned tests need an exact execution-result guard")
        validate("required", "test required ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored; 9 filtered out; finished in 0.01s\n")
        for output in ["test result: ok. 0 passed; 0 failed; 0 ignored; 9 filtered out; finished in 0.00s\n",
                       "test required ... ignored\ntest result: ok. 0 passed; 0 failed; 1 ignored; 9 filtered out; finished in 0.00s\n",
                       "test other ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored; 9 filtered out; finished in 0.01s\n"]:
            with self.subTest(output=output), self.assertRaises(ValueError):
                validate("required", output)

    def test_external_result_rejects_duplicate_or_failed_summary(self):
        good = "test required ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 9 filtered out; finished in 0.01s\n"
        guard.verify_external_result("required", good)
        for output in [good + good, good.replace("1 passed", "2 passed"),
                       good.replace("0 failed", "1 failed"), good.split("test result:")[0]]:
            with self.subTest(output=output), self.assertRaises(ValueError):
                guard.verify_external_result("required", output)

    def test_external_inventory_selects_the_exact_ignored_body(self):
        output = "test required ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 9 filtered out; finished in 0.01s\n"
        with mock.patch.object(guard, "run", side_effect=["required: test\nother: test\n", "required: test\n"]), \
             mock.patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output)) as execute:
            guard.run_external("fixture", "required")
        self.assertEqual(execute.call_args.args[0], ["fixture", "required", "--exact", "--ignored", "--test-threads=1", "--color", "never"])
        for normal, ignored in [("other: test\n", ""), ("required: test\n", ""),
                                ("required: test\nrequired: test\n", "required: test\n")]:
            with self.subTest(normal=normal), mock.patch.object(guard, "run", side_effect=[normal, ignored]), \
                 mock.patch.object(guard.subprocess, "run") as execute, self.assertRaises(ValueError):
                guard.run_external("fixture", "required")
            execute.assert_not_called()

    def test_external_process_failure_is_not_a_pass(self):
        with mock.patch.object(guard, "run", side_effect=["required: test\n", "required: test\n"]), \
             mock.patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 7, "failed")), \
             self.assertRaisesRegex(ValueError, "failed \\(7\\)"):
            guard.run_external("fixture", "required")

    def test_external_prerequisites_fail_before_compilation(self):
        for environment in [{}, {"PULSE_NATS_SERVER_BIN": "missing", "CATALYST_TEST_DATABASE_URL": "fixture"}]:
            with mock.patch.dict(guard.os.environ, environment, clear=True), \
                 mock.patch.object(guard, "run") as execute, self.assertRaisesRegex(ValueError, "PULSE_NATS_SERVER_BIN"):
                guard.check_external()
            execute.assert_not_called()
        with mock.patch.object(Path, "is_file", return_value=True), mock.patch.object(guard.os, "access", return_value=True):
            with self.assertRaisesRegex(ValueError, "CATALYST_TEST_DATABASE_URL"):
                guard.external_prerequisites({"PULSE_NATS_SERVER_BIN": "fixture"})
            self.assertEqual(guard.external_prerequisites({"PULSE_NATS_SERVER_BIN": "fixture", "CATALYST_TEST_DATABASE_URL": "fixture"}), "fixture")

    def test_external_target_selection_includes_lib_and_root_integration(self):
        import json
        artifacts = [
            {"reason": "compiler-artifact", "executable": "unit", "profile": {"test": True}, "target": {"name": "catalyst_comms", "kind": ["lib"]}},
            {"reason": "compiler-artifact", "executable": "socket", "profile": {"test": True}, "target": {"name": "sockets_3", "kind": ["test"]}},
            {"reason": "compiler-artifact", "executable": "config", "profile": {"test": True}, "target": {"name": "catalyst_config", "kind": ["lib"]}},
            {"reason": "compiler-artifact", "executable": "auth", "profile": {"test": True}, "target": {"name": "dcl_auth", "kind": ["lib"]}},
            {"reason": "compiler-artifact", "executable": "owner", "profile": {"test": True}, "target": {"name": "sockets_2", "kind": ["test"]}},
            {"reason": "compiler-artifact", "executable": "content", "profile": {"test": True}, "target": {"name": "catalyst_content", "kind": ["lib"]}},
            {"reason": "compiler-artifact", "executable": "root", "profile": {"test": True}, "target": {"name": "catalyst", "kind": ["lib"]}},
            {"reason": "compiler-artifact", "executable": "root-bin", "profile": {"test": True}, "target": {"name": "catalyst", "kind": ["bin"]}},
            {"reason": "compiler-artifact", "executable": "retry", "profile": {"test": True}, "target": {"name": "retry_keeps_the_record_until_written", "kind": ["test"]}},
            {"reason": "compiler-artifact", "executable": "retry-lib", "profile": {"test": True}, "target": {"name": "retry_keeps_the_record_until_written", "kind": ["lib"]}},
        ]
        output = "\n".join(map(json.dumps, artifacts))
        required = {(entry["target"]["name"], entry["target"]["kind"][0]): [f"required_{index}"]
                    for index, entry in enumerate(artifacts) if entry["executable"] not in ("root-bin", "retry-lib")}
        with mock.patch.object(guard, "MANDATORY_ARCHIPELAGO", required), \
             mock.patch.dict(guard.os.environ, {}, clear=True), \
             mock.patch.object(guard, "external_prerequisites", return_value="nats"), \
             mock.patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "nats fixture")), \
             mock.patch.object(guard, "run", return_value=output) as build, \
             mock.patch.object(guard, "check_executable") as mandatory, \
             mock.patch.object(guard, "run_external") as execute:
            guard.check_external()
        self.assertEqual([call.args[0] for call in execute.call_args_list], ["unit", "socket", "socket"])
        self.assertEqual([call.args[1] for call in execute.call_args_list], [entry[2] for entry in guard.EXTERNAL])
        self.assertEqual([call.args[0] for call in mandatory.call_args_list], list(required.values()))
        self.assertEqual([call.args[1] for call in mandatory.call_args_list], ["unit", "socket", "config", "auth", "owner", "content", "root", "retry"])
        expected = ["cargo", "test", "--locked", *guard.SELECTION.split(), "--lib"]
        for name, kind in sorted(set(required) | {(n, k) for n, k, _ in guard.EXTERNAL}):
            if kind == "test":
                expected.extend(["--test", name])
        self.assertEqual(build.call_args.args[0], [*expected, "--no-run", "--message-format=json-render-diagnostics"])
        for absent, kind in (("content", "lib"), ("root", "lib"), ("retry", "test")):
            incomplete = "\n".join(json.dumps(entry) for entry in artifacts if entry["executable"] != absent)
            with self.subTest(absent=absent), mock.patch.object(guard, "MANDATORY_ARCHIPELAGO", required), \
                 mock.patch.dict(guard.os.environ, {}, clear=True), \
                 mock.patch.object(guard, "external_prerequisites", return_value="nats"), \
                 mock.patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "nats fixture")), \
                 mock.patch.object(guard, "run", return_value=incomplete), \
                 mock.patch.object(guard, "check_executable"), mock.patch.object(guard, "run_external") as execute, \
                 self.assertRaisesRegex(ValueError, f"missing provisioned {kind} target"):
                guard.check_external()
            execute.assert_not_called()
        with mock.patch.dict(guard.os.environ, {}, clear=True), \
             mock.patch.object(guard, "external_prerequisites", return_value="nats"), \
             mock.patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "nats fixture")), \
             mock.patch.object(guard, "run", return_value=""), self.assertRaisesRegex(ValueError, "missing provisioned"):
            guard.check_external()

    def test_one_shard_of_a_run_executes_the_provisioned_tests(self):
        setting = guard.EXTERNAL_SHARD
        self.assertEqual(guard.external_shard({}), (True, "1/1"))
        self.assertEqual(guard.external_shard({"CATALYST_TEST_SHARD": "", setting: ""}), (True, "1/1"))
        # A run that sets neither variable executes them.
        for total in range(1, 6):
            for chosen in range(1, total + 1):
                owners = [guard.external_shard({"CATALYST_TEST_SHARD": f"{index}/{total}", setting: str(chosen)})
                          for index in range(1, total + 1)]
                self.assertEqual([index for index, (execute, _) in enumerate(owners, 1) if execute], [chosen])
                self.assertEqual({owner for _, owner in owners}, {f"{chosen}/{total}"})
            # Without the setting the first shard executes them.
            self.assertEqual([guard.external_shard({"CATALYST_TEST_SHARD": f"{index}/{total}"})[0]
                              for index in range(1, total + 1)], [True] + [False] * (total - 1))
        for environment in [{"CATALYST_TEST_SHARD": "1/3", setting: "4"}, {"CATALYST_TEST_SHARD": "3/3", setting: "0"},
                            {"CATALYST_TEST_SHARD": "2/3", setting: "2/3"}, {"CATALYST_TEST_SHARD": "1/3", setting: " 2"},
                            {setting: "2"}, {"CATALYST_TEST_SHARD": "4/3", setting: "2"},
                            {"CATALYST_TEST_SHARD": "0/3"}, {"CATALYST_TEST_SHARD": "2"}]:
            with self.subTest(environment=environment), self.assertRaises(ValueError):
                guard.external_shard(environment)

    def test_the_other_shards_check_the_provisioned_tests_and_do_not_run_them(self):
        import json
        artifacts = [{"reason": "compiler-artifact", "executable": executable, "profile": {"test": True},
                      "target": {"name": name, "kind": [kind]}}
                     for executable, name, kind in [("unit", "catalyst_comms", "lib"), ("socket", "sockets_3", "test")]]
        output = "\n".join(map(json.dumps, artifacts))
        names = [entry[2] for entry in guard.EXTERNAL]

        def check(environment, listed):
            with mock.patch.object(guard, "MANDATORY_ARCHIPELAGO", {("catalyst_comms", "lib"): ["required"]}), \
                 mock.patch.dict(guard.os.environ, environment, clear=True), \
                 mock.patch.object(guard, "external_prerequisites", return_value="nats"), \
                 mock.patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "nats fixture")) as process, \
                 mock.patch.object(guard, "run", side_effect=lambda command, *rest: output if command[0] == "cargo" else listed) as called, \
                 mock.patch.object(guard, "check_executable") as mandatory, \
                 mock.patch.object(guard, "run_external") as execute:
                guard.check_external()
            return called, mandatory, execute, process

        listed = "".join(name + ": test\n" for name in names)
        for shard in ("1/3", "3/3"):
            called, mandatory, execute, process = check({"CATALYST_TEST_SHARD": shard, guard.EXTERNAL_SHARD: "2"}, listed)
            execute.assert_not_called()
            # Only the version probe of the broker starts a process; no test body runs.
            self.assertEqual([call.args[0] for call in process.call_args_list], [["nats", "--version"]])
            self.assertEqual(mandatory.call_count, 1)
            self.assertEqual([call.args[0] for call in called.call_args_list[1:]],
                             [[executable, "--list", *ignored, "--format", "terse"]
                              for executable in ("unit", "socket", "socket") for ignored in ([], ["--ignored"])])
        called, mandatory, execute, _ = check({"CATALYST_TEST_SHARD": "2/3", guard.EXTERNAL_SHARD: "2"}, listed)
        self.assertEqual([call.args for call in execute.call_args_list], list(zip(("unit", "socket", "socket"), names)))
        self.assertEqual(mandatory.call_count, 1)
        # A shard that does not run the tests still fails when one is renamed or no longer ignored.
        with self.assertRaisesRegex(ValueError, "absent/renamed or annotation changed"):
            check({"CATALYST_TEST_SHARD": "1/3", guard.EXTERNAL_SHARD: "2"}, listed.replace(names[1], "renamed"))
        with self.assertRaisesRegex(ValueError, guard.EXTERNAL_SHARD):
            check({"CATALYST_TEST_SHARD": "1/3", guard.EXTERNAL_SHARD: "4"}, listed)

    def test_database_generator_tracks_root_across_shared_cargo_target(self):
        # Exercise Cargo's cached build-script dependency contract, not its source text.
        with tempfile.TemporaryDirectory(prefix="db-build-context-") as temporary:
            probe = Path(temporary)
            fixture = probe / "crate"
            (fixture / "src").mkdir(parents=True)
            shutil.copyfile(ROOT / "services/catalyst/db/build.rs", fixture / "build.rs")
            (fixture / "Cargo.toml").write_text(
                '[package]\nname="db-build-context-probe"\nversion="0.0.0"\nedition="2024"\n[workspace]\n',
                encoding="utf-8",
            )
            (fixture / "Cargo.lock").write_text(
                'version = 4\n\n[[package]]\nname = "db-build-context-probe"\nversion = "0.0.0"\n',
                encoding="utf-8",
            )
            (fixture / "src/main.rs").write_text(
                'fn main() { print!("{}\n-- PROBE MIGRATIONS --\n{}", '
                'include_str!(concat!(env!("OUT_DIR"), "/schema.sql")), '
                'include_str!(concat!(env!("OUT_DIR"), "/migrations.sql"))); }\n',
                encoding="utf-8",
            )
            release_definitions = [
                Path("schemas/releases/v3/41_social_voice_notifications.sql"),
                Path("schemas/releases/v3/42_social_private_voice_indexes.sql"),
            ]
            roots = []
            for marker in ("A", "B"):
                source = probe / ("root-" + marker)
                migrations = source / "schemas/migrations"
                migrations.mkdir(parents=True)
                (source / "schemas/00_context.sql").write_text(
                    f"-- SCHEMA_CONTEXT_{marker}\nCREATE TABLE context_{marker.lower()}(id integer);\n",
                    encoding="utf-8",
                )
                (migrations / "0001_context.sql").write_text(
                    f"-- MIGRATION_CONTEXT_{marker}\nALTER TABLE context_{marker.lower()} ADD COLUMN label text;\n",
                    encoding="utf-8",
                )
                (source / "schemas/45_after_release.sql").write_text(
                    f"-- AFTER_RELEASE_CONTEXT_{marker}\n", encoding="utf-8",
                )
                for relative in release_definitions:
                    destination = source / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / relative, destination)
                    with destination.open("ab") as body:
                        body.write(f"\n-- NESTED_CONTEXT_{marker}_{relative.stem}\n".encode())
                # build.rs also renders the release `schema migrate --release` embeds.
                release = Path("schemas/releases/v3-private-voice-pending.sql")
                shutil.copyfile(ROOT / release, source / release)
                roots.append((marker, source))
            source_state = {
                path: (path.read_bytes(), path.stat().st_mtime_ns)
                for directory in [fixture, *(source for _, source in roots)]
                for path in directory.rglob("*") if path.is_file()
            }
            target = probe / "shared-target"
            executable = target / "debug" / ("db-build-context-probe.exe" if os.name == "nt" else "db-build-context-probe")
            previous = None
            generated_paths = None
            for marker, source in roots:
                result = subprocess.run(
                    ["cargo", "build", "--locked", "--offline", "--manifest-path",
                     str(fixture / "Cargo.toml"), "--target-dir", str(target)],
                    cwd=fixture,
                    env={**os.environ, "DCL_ONE_ROOT": str(source)},
                    capture_output=True, text=True, timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                schemas = list((target / "debug/build").glob("db-build-context-probe-*/out/schema.sql"))
                self.assertEqual(len(schemas), 1)
                paths = (schemas[0], schemas[0].with_name("migrations.sql"))
                if generated_paths is not None:
                    self.assertEqual(paths, generated_paths, "one shared Cargo output directory is reused")
                generated_paths = paths
                generated = tuple(path.read_bytes() for path in paths)
                other = "B" if marker == "A" else "A"
                for kind, content in zip(("SCHEMA", "MIGRATION"), generated):
                    self.assertIn(f"{kind}_CONTEXT_{marker}".encode(), content)
                    self.assertNotIn(f"{kind}_CONTEXT_{other}".encode(), content)
                for relative in release_definitions:
                    canonical = (ROOT / relative).read_bytes().rstrip(b"\n")
                    self.assertEqual(generated[0].count(canonical), 1, "canonical release DDL is enrolled once")
                    self.assertIn(f"NESTED_CONTEXT_{marker}_{relative.stem}".encode(), generated[0])
                    self.assertNotIn(f"NESTED_CONTEXT_{other}_{relative.stem}".encode(), generated[0])
                ordered = [Path("schemas/00_context.sql"), *release_definitions, Path("schemas/45_after_release.sql")]
                positions = [generated[0].index(f"-- ════ {path.as_posix()} ════".encode()) for path in ordered]
                self.assertEqual(positions, sorted(positions), "nested release DDL follows filename order")
                self.assertEqual(
                    {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in source_state},
                    source_state, "changing DCL_ONE_ROOT rebuilds without touching source files",
                )
                embedded = subprocess.run([str(executable)], capture_output=True, timeout=10, check=True).stdout
                self.assertEqual(embedded, generated[0] + b"\n-- PROBE MIGRATIONS --\n" + generated[1])
                if previous is not None:
                    self.assertNotEqual(generated[0], previous[0])
                    self.assertNotEqual(generated[1], previous[1])
                previous = generated

    def test_good(self):
        guard.verify(["required"], "required: test\nother: test\n", "other: test\n", "fixture")

    def test_known_bad_inventories(self):
        for normal, ignored in [("", ""), ("renamed: test\n", ""),
                                ("required: test\n", "required: test\n"),
                                ("required: test\nrequired: test\n", ""),
                                ("required: test\nmalformed\n", "")]:
            with self.subTest(normal=normal, ignored=ignored), self.assertRaises(ValueError):
                guard.verify(["required"], normal, ignored, "bad fixture")
        for required in [[], ["required", "required"]]:
            with self.assertRaises(ValueError):
                guard.verify(required, "required: test\n", "", "bad manifest")

    def test_active_broad_invocation(self):
        guard.validate_invocation(guard.BROAD + "\n", {})
        for invocation in [guard.BROAD.replace("--workspace", "-p catalyst-comms"),
                           guard.BROAD + " --exclude catalyst", guard.BROAD + " case_name",
                           guard.BROAD + " -- --skip required", guard.BROAD + " -- --ignored",
                           guard.BROAD.replace(" --features catalyst/test-support", ""),
                           guard.BROAD.replace("catalyst-test.sh", "catalyst-test.sh --test unrelated")]:
            with self.subTest(invocation=invocation), self.assertRaises(ValueError):
                guard.validate_invocation(invocation, {})
        with self.assertRaises(ValueError):
            guard.validate_invocation(guard.BROAD, {"MAKEFLAGS": "NODE_CRATES=-p catalyst-comms"})

    def test_catalyst_inventory_compiles_the_runtime_selection(self):
        runtime = ["cargo", "test", "--locked", *guard.SELECTION.split()]
        manifest = '{"catalyst": {"required": ["case"]}, "unix": {}}'
        with (
            mock.patch.object(guard, "run", side_effect=[guard.BROAD, ""]) as execute,
            mock.patch.object(guard.sys, "argv", ["dev-regressions.py"]),
            mock.patch.dict(guard.os.environ, clear=True),
            mock.patch.object(Path, "read_text", side_effect=[manifest, ""]),
            mock.patch.object(guard, "verify_resolution"),
            mock.patch.object(guard, "validate_test_script"),
            self.assertRaisesRegex(ValueError, "missing required target: required"),
        ):
            guard.main()
        self.assertEqual(execute.call_args_list, [
            mock.call(["make", "--no-print-directory", "-n", "catalyst-test"]),
            mock.call([*runtime, "--no-run", "--message-format=json-render-diagnostics"], ROOT / "services/catalyst"),
        ])

    def test_inventory_distinguishes_same_named_targets_by_kind(self):
        import json
        unit = {"reason": "compiler-artifact", "executable": "unit-test", "profile": {"test": True},
                "target": {"name": "required", "kind": ["lib"]}}
        integration = {**unit, "executable": "integration-test", "target": {"name": "required", "kind": ["test"]}}
        output = "\n".join(map(json.dumps, [unit, integration]))
        self.assertEqual(guard.artifact_targets(output, {"required"}, kind="test"), {"required": "integration-test"})
        self.assertEqual(guard.artifact_targets(json.dumps(unit), {"required"}, kind="test"), {})

    def test_existing_bevy_artifact_inventory_requires_native_comms_target(self):
        import json
        artifact = {"reason": "compiler-artifact", "executable": "comms-test", "profile": {"test": True}, "target": {"name": "comms"}}
        output = json.dumps(artifact) + "\n"
        self.assertEqual(guard.artifact_targets(output, {"comms"}), {"comms": "comms-test"})
        self.assertEqual(guard.artifact_targets(output, {"removed"}), {})
        with self.assertRaisesRegex(ValueError, "duplicate executable"):
            guard.artifact_targets(output + output, {"comms"})
        with self.assertRaisesRegex(ValueError, "missing required target"):
            guard.verify_targets({"comms": ["pulse::native::tests::native_frame_mapping_preserves_channels_and_explicit_throttle_bypass"]}, {})

    def test_native_external_vendor_case_stays_ignored_by_default(self):
        with mock.patch.object(guard, "run", side_effect=["required: test\nexternal: test\n", "external: test\n"]):
            guard.check_executable(["required"], "fake", "vendor", ["external"])
        with mock.patch.object(guard, "run", side_effect=["required: test\nexternal: test\n", ""]):
            with self.assertRaisesRegex(ValueError, "remain ignored by default"):
                guard.check_executable(["required"], "fake", "vendor", ["external"])

    FAILING_FIXTURE = ("printf '%s\\n' 'test a::passes ... ok' 'test a::breaks ... FAILED' "
                       "'test result: FAILED. 1 passed; 1 failed'\nexit 101\n")
    KILLED_FIXTURE = "printf '%s\\n' 'test b::slow has been running for over 60 seconds'\nkill -9 $$\n"
    PASSING_FIXTURE = "printf '%s\\n' 'test c::passes ... ok' 'test result: ok. 1 passed; 0 failed'\n"

    HANGING_FIXTURE = ("printf '%s\\n' 'test d::stalls has been running for over 60 seconds'\n"
                       "sleep 60\n")

    def run_binaries(self, directory, fixtures, github_actions, deadline="60"):
        # Runs the script's own report and run functions over the fixture binaries.
        script = (ROOT / "tooling/catalyst-test.sh").read_text()
        body = script.split("run() {\n", 1)[1].split("\n}\n", 1)[0]
        report = script.split("report() {\n", 1)[1].split("\n}\n", 1)[0]
        for name, text in fixtures.items():
            (directory / name).write_text("#!/bin/sh\n" + text)
            (directory / name).chmod(0o755)
        env = {key: value for key, value in os.environ.items() if key != "GITHUB_ACTIONS"}
        env["CATALYST_TEST_BINARY_TIMEOUT"] = deadline
        if github_actions:
            env["GITHUB_ACTIONS"] = "true"
        return subprocess.run(
            [shutil.which("bash"), "-c", 'set -euo pipefail; root="' + ROOT.as_posix() + '"; '
             'logs="$1"; failures="$1/failures"; group_threads=1; socket_threads=1; shift; '
             ': > "$failures"; phase="running the test binaries"; report() {\n' + report + '\n}; trap report EXIT; '
             'run() {\n' + body + '\n}; printf "%s\\n" "$@" | run 3', "_", directory.as_posix(),
             *(str(directory / name) for name in fixtures)],
            capture_output=True, text=True, env=env,
        )

    def test_every_failing_binary_is_named_with_its_status_or_signal_and_failed_tests(self):
        with tempfile.TemporaryDirectory(prefix="failing-binaries-") as temporary:
            directory = Path(temporary)
            fixtures = {"failing-fixture": self.FAILING_FIXTURE, "killed-fixture": self.KILLED_FIXTURE,
                        "passing-fixture": self.PASSING_FIXTURE}
            result = self.run_binaries(directory, fixtures, github_actions=True)
            # GNU xargs exits 123 when a command fails, BSD xargs 1.
            self.assertIn(result.returncode, (1, 123), result.stdout + result.stderr)
            failing = "catalyst-test: failing-fixture exited with status 101; failed tests: a::breaks"
            killed = "catalyst-test: killed-fixture was killed by signal 9; failed tests: none reported, see the end of its log above"
            self.assertEqual(sorted((directory / "failures").read_text().splitlines()), [failing, killed])
            self.assertIn("test b::slow has been running for over 60 seconds", result.stdout)
            self.assertIn("passing-fixture: ok. 1 passed; 0 failed", result.stdout)
            self.assertIn(f"catalyst-test: failed with status {result.returncode} while running the test binaries", result.stdout)
            # The summary follows the dumped logs on their stream, then the annotations.
            summary = result.stdout.split(f"catalyst-test: failed with status {result.returncode}", 1)[1].splitlines()[1:]
            self.assertEqual(sorted(summary[:2]), [failing, killed])
            self.assertEqual(sorted(summary[2:]), ["::error title=Rust test binary failed::" + line for line in (failing, killed)])

    def test_a_binary_past_its_deadline_is_killed_and_names_the_tests_it_left_running(self):
        with tempfile.TemporaryDirectory(prefix="hanging-binaries-") as temporary:
            directory = Path(temporary)
            fixtures = {"hanging-fixture": self.HANGING_FIXTURE, "passing-fixture": self.PASSING_FIXTURE}
            result = self.run_binaries(directory, fixtures, github_actions=True, deadline="1")
            self.assertIn(result.returncode, (1, 123), result.stdout + result.stderr)
            hanging = "catalyst-test: hanging-fixture ran past the 1s deadline; unfinished tests: d::stalls"
            self.assertEqual((directory / "failures").read_text().splitlines(), [hanging])
            self.assertIn("passing-fixture: ok. 1 passed; 0 failed", result.stdout)
            self.assertIn("::error title=Rust test binary failed::" + hanging, result.stdout)

    def run_binary(self, directory, text, deadline, **env):
        binary = directory / "fixture"
        binary.write_text("#!/bin/sh\n" + text)
        binary.chmod(0o755)
        environment = {**os.environ, "CATALYST_TEST_BINARY_TIMEOUT": deadline, **env}
        return subprocess.Popen(
            [ROOT / "tooling/catalyst-test-binary.sh", binary, directory],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)

    def watchdog_sleeps(self, deadline):
        found = subprocess.run(["pgrep", "-fx", f"sleep {deadline}"], capture_output=True, text=True)
        return found.stdout.split()

    def test_a_deadline_that_is_not_whole_seconds_refuses_to_run_the_binary(self):
        with tempfile.TemporaryDirectory(prefix="deadline-binary-") as temporary:
            directory = Path(temporary)
            for deadline in ("15m", "abc", "-1"):
                with self.subTest(deadline=deadline):
                    marker = directory / "ran"
                    process = self.run_binary(directory, f': > "{marker}"\n', deadline)
                    out, err = process.communicate(timeout=10)
                    self.assertEqual(process.returncode, 1, out + err)
                    self.assertIn("CATALYST_TEST_BINARY_TIMEOUT must be whole seconds", err)
                    self.assertFalse(marker.exists())

    def test_the_deadline_names_only_the_tests_that_never_reported_a_result(self):
        with tempfile.TemporaryDirectory(prefix="deadline-binary-") as temporary:
            directory = Path(temporary)
            fixture = ("printf '%s\\n' 'test x::late has been running for over 60 seconds' 'test x::late ... ok' "
                       "'test z::panics has been running for over 60 seconds' 'test z::panics - should panic ... ok' "
                       "'test y::stuck has been running for over 60 seconds'\nexec sleep 60\n")
            out, err = self.run_binary(directory, fixture, "1").communicate(timeout=30)
            self.assertIn("ran past the 1s deadline; unfinished tests: y::stuck\n", out, err)

    def test_a_single_threaded_binary_past_the_deadline_names_the_test_it_started_last(self):
        with tempfile.TemporaryDirectory(prefix="deadline-binary-") as temporary:
            directory = Path(temporary)
            fixture = "printf 'test a::one ... ok\\ntest b::two ... '\nexec sleep 60\n"
            out, err = self.run_binary(directory, fixture, "1").communicate(timeout=30)
            self.assertIn("\ncatalyst-test: fixture ran past the 1s deadline; unfinished tests: b::two\n", out, err)

    def test_a_passing_binary_leaves_no_watchdog_behind(self):
        with tempfile.TemporaryDirectory(prefix="deadline-binary-") as temporary:
            process = self.run_binary(Path(temporary), self.PASSING_FIXTURE, "7919")
            out, err = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, out + err)
            self.assertEqual(self.watchdog_sleeps("7919"), [])

    def test_an_interrupt_stops_the_binary_and_its_watchdog(self):
        with tempfile.TemporaryDirectory(prefix="deadline-binary-") as temporary:
            directory = Path(temporary)
            pid_file = directory / "pid"
            process = self.run_binary(directory, 'echo $$ > "$PID_FILE"\nexec sleep 60\n', "7907",
                                      PID_FILE=str(pid_file))
            for _ in range(100):
                if pid_file.exists() and pid_file.read_text().strip() and self.watchdog_sleeps("7907"):
                    break
                subprocess.run(["sleep", "0.1"])
            binary = int(pid_file.read_text())
            process.send_signal(signal.SIGINT)
            out, err = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 130, out + err)
            subprocess.run(["sleep", "0.2"])
            try:
                os.kill(binary, 0)
            except ProcessLookupError:
                pass
            else:
                stat = Path(f"/proc/{binary}/stat")
                self.assertTrue(not stat.exists() or ") Z " in stat.read_text(), "binary still alive after SIGINT")
            self.assertEqual(self.watchdog_sleeps("7907"), [])

    def test_failing_binaries_outside_github_actions_print_no_annotations(self):
        with tempfile.TemporaryDirectory(prefix="failing-binaries-") as temporary:
            directory = Path(temporary)
            fixtures = {"failing-fixture": self.FAILING_FIXTURE, "passing-fixture": self.PASSING_FIXTURE}
            result = self.run_binaries(directory, fixtures, github_actions=False)
            self.assertIn(result.returncode, (1, 123), result.stdout + result.stderr)
            failing = "catalyst-test: failing-fixture exited with status 101; failed tests: a::breaks"
            summary = result.stdout.split(f"catalyst-test: failed with status {result.returncode}", 1)[1].splitlines()[1:]
            self.assertEqual(summary, [failing])
            self.assertNotIn("::error", result.stdout + result.stderr)

    def test_passing_binaries_report_no_failure(self):
        with tempfile.TemporaryDirectory(prefix="passing-binaries-") as temporary:
            directory = Path(temporary)
            fixtures = {"passing-fixture": self.PASSING_FIXTURE, "other-passing-fixture": self.PASSING_FIXTURE}
            result = self.run_binaries(directory, fixtures, github_actions=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((directory / "failures").read_text(), "")
            self.assertIn("passing-fixture: ok. 1 passed; 0 failed", result.stdout)
            self.assertIn("other-passing-fixture: ok. 1 passed; 0 failed", result.stdout)
            self.assertNotIn("catalyst-test: failed", result.stdout + result.stderr)
            self.assertNotIn("::error", result.stdout + result.stderr)

    def test_the_doc_tests_run_in_exactly_the_named_shard(self):
        script = (ROOT / "tooling/catalyst-test.sh").read_text()
        select = script[script.index('shard="${CATALYST_TEST_SHARD:-1/1}"'):script.index('if [ "$planned" = true ]; then')]
        decide = script[script.index('if [ "$doc" -eq "$index" ]; then'):]
        decide = decide[:decide.index("fi\n") + 3].replace('cargo test --locked "$@" --doc', "echo doc")

        def run(shard, doc):
            with tempfile.TemporaryDirectory() as logs:
                Path(logs, "binaries").write_text("tests/a.rs\ttest\t/target/a\n")
                Path(logs, "durations").write_text("")
                env = {**os.environ, "logs": logs, "durations": str(Path(logs, "durations")), "CATALYST_TEST_SHARD": shard}
                env.pop("CATALYST_TEST_DOC_SHARD", None)
                env.pop(guard.EXTERNAL_SHARD, None)
                if doc is not None:
                    env["CATALYST_TEST_DOC_SHARD"] = doc
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", select + decide], env=env,
                                        capture_output=True, text=True)
                return result.returncode, result.stdout.split(), result.stderr

        for doc, runs in [(None, [1, 2, 3]), ("", [1, 2, 3]), ("2", [2]), ("3", [3])]:
            with self.subTest(doc=doc):
                ran = [index for index in (1, 2, 3) if run(f"{index}/3", doc)[:2] == (0, ["doc"])]
                self.assertEqual(ran, runs)
                self.assertTrue(all(run(f"{index}/3", doc)[0] == 0 for index in (1, 2, 3)))
        for doc in ("0", "4", "x"):
            with self.subTest(doc=doc):
                code, out, error = run("2/3", doc)
                self.assertEqual((code, out), (1, []))
                self.assertIn("CATALYST_TEST_DOC_SHARD must name one shard from 1 to 3", error)

    def test_the_shards_of_the_actual_test_script_run_every_binary_once(self):
        # "B" sorts before "a" in byte order and after it in a language locale.
        keys = [(f"tests/{name}.rs", "test") for name in "gfeDcBa"] + [("src/lib.rs", "lib"), ("src/main.rs", "bin")]

        def run(value, hashes, keys=keys, locale="C", table=""):
            # One line per test binary, as the build step writes it: source file, kind, executable.
            rows = [(source, kind, f"/target/debug/deps/{hashed}") for (source, kind), hashed in zip(keys, hashes)]
            return cut_shard(rows, value, table, locale)

        # Two machines give one binary two hashes; the lib and the bin of one crate share a name.
        here = [f"catalyst-{index:02x}" if source.startswith("src/") else f"{source[6]}-{index:02x}"
                for index, (source, _) in enumerate(keys)]
        there = [name[:-2] + f"{255 - index:02x}" for index, name in enumerate(here)]
        in_byte_order = [hashed for _, hashed in sorted(zip(keys, here))]
        # Without recorded times the cut is every n-th binary of the byte order from the i-th.
        self.assertEqual(run(None, here)[:2], (0, [f"/target/debug/deps/{name}" for name in in_byte_order]))
        for total in (2, 3):
            for index in range(1, total + 1):
                self.assertEqual(run(f"{index}/{total}", here)[1],
                                 [f"/target/debug/deps/{name}" for name in in_byte_order[index - 1::total]])
        # The other locale must give plain sort another order here, or this test cannot see a list that follows it.
        language = "en_US.UTF-8"
        lines = "tests/B.rs\ntests/a.rs\n"
        sorted_there = subprocess.run(["sort"], input=lines, env={**os.environ, "LC_ALL": language},
                                      capture_output=True, text=True).stdout
        other_order = sorted_there != lines
        # Recorded times for some binaries, ties among them, and one without a time.
        recorded = "# comment\n" + "".join(f"{source}\t{kind}\t{seconds}\n" for (source, kind), seconds in
                                           zip(keys, [30, 5, 30, 0, 12, 12, 7, 90]))
        for table in ("", recorded):
            for total in (1, 2, 3, 4, 7, 9):
                shards = [run(f"{index}/{total}", here, table=table) for index in range(1, total + 1)]
                self.assertEqual([code for code, _, _ in shards], [0] * total)
                self.assertEqual(sorted(name for _, shard, _ in shards for name in shard),
                                 sorted(f"/target/debug/deps/{name}" for name in here))
                # A shard on another machine, with other hashes and another locale, takes the same targets.
                for index, (_, shard, _) in enumerate(shards if other_order else [], 1):
                    other = run(f"{index}/{total}", there, locale=language, table=table)[1]
                    self.assertEqual([here[there.index(name.rsplit("/", 1)[1])] for name in other],
                                     [name.rsplit("/", 1)[1] for name in shard])
        code, _, error = run("1/3", here + ["catalyst-ff"], keys=keys + [("src/lib.rs", "lib")])
        self.assertEqual(code, 1)
        self.assertIn("one source file and kind: src/lib.rs\tlib", error)
        # A tab inside the path of a binary stays in the list.
        self.assertEqual(run(None, ["a\tb"], keys=[("tests/a.rs", "test")])[1], ["/target/debug/deps/a\tb"])
        for bad in ("3", "0/3", "4/3", "1/0", "a/b", "1/3/3", "/3", "2/3x", " 2/3", "02/03", "-1/3"):
            with self.subTest(bad=bad):
                self.assertEqual(run(bad, here)[0], 1)
        self.assertEqual(run("1/3", here, table="tests/a.rs\ttest\tlong\n")[0], 1)
        if not other_order:
            self.skipTest(f"sort does not follow {language} on this machine: the other locale was not checked")

    def test_recorded_times_balance_the_shards_and_run_the_longest_first(self):
        rows = [(f"{name}/src/lib.rs", "lib", f"/deps/{name}") for name in ("a", "b", "c", "d", "e", "f")]
        rows += [(f"tests/{group}_{index}.rs", "test", f"/deps/{group}_{index}") for group in ("node", "sockets")
                 for index in (1, 2)]
        rows.append(("new/src/lib.rs", "lib", "/deps/new"))
        seconds = {"a": 100, "b": 60, "c": 50, "d": 40, "e": 10, "f": 10,
                   "node_1": 70, "node_2": 70, "sockets_1": 30, "sockets_2": 20}
        table = "".join(f"{source}\t{kind}\t{seconds[path.rsplit('/', 1)[1]]}\n"
                        for source, kind, path in rows if path.rsplit("/", 1)[1] in seconds)
        shards = [cut_shard(rows, f"{index}/2", table)[1] for index in (1, 2)]
        names = [[path.rsplit("/", 1)[1] for path in shard] for shard in shards]
        # Greedy longest first: 2 effective slots (4-core runner running 4-thread binaries against shared Postgres),
        # then the socket binaries; one of each group per shard.
        # The binary without a time keeps its byte-order place (7th of 11: shard 1 of 2) and runs first.
        self.assertEqual(names, [["new", "node_1", "b", "c", "sockets_1", "f"],
                                 ["a", "node_2", "d", "sockets_2", "e"]])
        self.assertEqual(sorted(sum(names, [])), sorted(path.rsplit("/", 1)[1] for _, _, path in rows))

    def test_sliced_binary_spreads_all_slices_across_shards_and_stays_unsliced_on_single_shard(self):
        script = (ROOT / "tooling/catalyst-test.sh").read_text()
        select = script[script.index('shard="${CATALYST_TEST_SHARD:-1/1}"'):script.index('if [ "$planned" = true ]; then')]

        def cut_lines(rows, shard, table):
            with tempfile.TemporaryDirectory() as logs:
                Path(logs, "binaries").write_text("".join("\t".join(row) + "\n" for row in rows))
                Path(logs, "durations").write_text(table)
                env = {**os.environ, "logs": logs, "durations": str(Path(logs, "durations")), "LC_ALL": "C"}
                for variable in ("CATALYST_TEST_SHARD", "CATALYST_TEST_DOC_SHARD", guard.EXTERNAL_SHARD):
                    env.pop(variable, None)
                if shard is not None:
                    env["CATALYST_TEST_SHARD"] = shard
                res = subprocess.run(["bash", "-euo", "pipefail", "-c", select], env=env, capture_output=True, text=True)
                lines = Path(logs, "shard").read_text().splitlines() if res.returncode == 0 else []
                return res.returncode, lines, res.stderr

        rows = [
            ("shop/src/lib.rs", "lib", "/deps/catalyst_shop"),
            ("builder/src/lib.rs", "lib", "/deps/catalyst_builder"),
            ("social/src/lib.rs", "lib", "/deps/catalyst_social"),
            ("tests/sockets_1.rs", "test", "/deps/sockets_1"),
            ("tests/sockets_2.rs", "test", "/deps/sockets_2"),
            ("tests/sockets_3.rs", "test", "/deps/sockets_3"),
        ]
        table = (
            "shop/src/lib.rs\tlib\t492\t6\n"
            "builder/src/lib.rs\tlib\t189\n"
            "social/src/lib.rs\tlib\t174\n"
            "tests/sockets_1.rs\ttest\t154\n"
            "tests/sockets_2.rs\ttest\t39\n"
            "tests/sockets_3.rs\ttest\t50\n"
        )
        # Single-shard run (1/1) keeps the binary unsliced.
        code, single, err = cut_lines(rows, "1/1", table)
        self.assertEqual(code, 0, err)
        self.assertIn("/deps/catalyst_shop", single)
        self.assertFalse(any("\tslice=" in line for line in single))

        # Multi-shard runs spread all 6 slices evenly across shards without overlap or omission.
        for total in (2, 3, 4):
            shards = [cut_lines(rows, f"{index}/{total}", table) for index in range(1, total + 1)]
            self.assertEqual([c for c, _, _ in shards], [0] * total)
            all_lines = [line for _, lines, _ in shards for line in lines]
            shop_slices = [line for line in all_lines if line.startswith("/deps/catalyst_shop\tslice=")]
            self.assertEqual(sorted(shop_slices), [f"/deps/catalyst_shop\tslice={p}/6" for p in range(1, 7)])
            if total == 3:
                per_shard = [sum(line.startswith("/deps/catalyst_shop\tslice=") for line in lines) for _, lines, _ in shards]
                self.assertEqual(per_shard, [2, 2, 2])

        # Invalid slice counts and slicing socket binaries fail closed.
        for bad_table in (
            "shop/src/lib.rs\tlib\t492\t0\n",
            "shop/src/lib.rs\tlib\t492\t-2\n",
            "shop/src/lib.rs\tlib\t492\tbad\n",
            "shop/src/lib.rs\tlib\t-1\n",
            "tests/sockets_1.rs\ttest\t154\t2\n",
        ):
            with self.subTest(bad_table=bad_table):
                code, _, _ = cut_lines(rows, "1/3", bad_table)
                self.assertNotEqual(code, 0)

        # The checked-in tooling/catalyst-test-durations.tsv slices shop/src/lib.rs cleanly across 8 shards.
        real_table = (ROOT / "tooling/catalyst-test-durations.tsv").read_text()
        self.assertIn("shop/src/lib.rs\tlib\t", real_table)
        shards = [cut_lines(rows, f"{index}/8", real_table) for index in range(1, 9)]
        self.assertEqual([c for c, _, _ in shards], [0] * 8)
        shop_slices = [line for _, lines, _ in shards for line in lines if line.startswith("/deps/catalyst_shop\tslice=")]
        self.assertEqual(sorted(shop_slices), [f"/deps/catalyst_shop\tslice={p}/8" for p in range(1, 9)])

    def test_binary_runner_slices_partition_all_tests_disjointly_and_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="sliced-binary-") as temporary:
            directory = Path(temporary)
            recorded = directory / "executed.txt"
            tests = [f"mod_{i % 3}::case_{i:02d}" for i in range(13)]
            ignored = ["mod_0::ignored_case"]
            mock_bin = directory / "catalyst_shop-deadbeef"
            mock_bin.write_text(
                f"#!/usr/bin/env python3\n"
                f"import sys\n"
                f"tests = {tests!r}\n"
                f"ignored = {ignored!r}\n"
                f"args = sys.argv[1:]\n"
                f"if args == ['--list', '--format', 'terse']:\n"
                f"    for t in tests + ignored:\n"
                f"        print(f'{{t}}: test')\n"
                f"    print('mod_0::bench_case: benchmark')\n"
                f"    sys.exit(0)\n"
                f"assert args and args[0] == '--exact', f'unexpected args: {{args}}'\n"
                f"selected = args[1:]\n"
                f"ran = [t for t in selected if t in tests]\n"
                f"ign = [t for t in selected if t in ignored]\n"
                f"with open({str(recorded)!r}, 'a') as fh:\n"
                f"    for t in ran:\n"
                f"        fh.write(t + '\\n')\n"
                f"print(f'test result: ok. {{len(ran)}} passed; 0 failed; {{len(ign)}} ignored; 0 measured; 0 filtered out; finished in 0.01s')\n"
            )
            mock_bin.chmod(0o755)

            for parts in (3, 6, 20):
                recorded.write_text("")
                outputs = []
                for part in range(1, parts + 1):
                    res = subprocess.run(
                        [ROOT / "tooling/catalyst-test-binary.sh", f"{mock_bin}\tslice={part}/{parts}", directory, "4", "4"],
                        capture_output=True, text=True,
                        env={**os.environ, "CATALYST_TEST_BINARY_TIMEOUT": "30"},
                    )
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertIn(f"catalyst_shop-deadbeef[{part}/{parts}]: ok.", res.stdout)
                    outputs.append(res.stdout)
                executed = recorded.read_text().splitlines()
                self.assertEqual(sorted(executed), sorted(tests), f"parts={parts}")
                self.assertEqual(len(executed), len(tests), f"duplicate execution for parts={parts}")

            # Invalid slice specs fail closed.
            for bad in ("0/3", "4/3", "1/0", "a/3", "1/b", "01/3"):
                with self.subTest(bad=bad):
                    res = subprocess.run(
                        [ROOT / "tooling/catalyst-test-binary.sh", f"{mock_bin}\tslice={bad}", directory, "4", "4"],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(res.returncode, 1)
                    self.assertIn("invalid slice", res.stderr)

            # Malformed or duplicate --list output fails closed.
            for bad_out in ("garbage line\n", "dup: test\ndup: test\n", ""):
                bad_bin = directory / "bad_list"
                bad_bin.write_text(f"#!/usr/bin/env python3\nprint({bad_out!r}, end='')\n")
                bad_bin.chmod(0o755)
                res = subprocess.run(
                    [ROOT / "tooling/catalyst-test-binary.sh", f"{bad_bin}\tslice=1/2", directory, "4", "4"],
                    capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)

            # Timeout watchdog kills a stuck sliced binary cleanly and labels the slice.
            hang_bin = directory / "hang_slice"
            hang_bin.write_text(
                "#!/usr/bin/env python3\n"
                "import sys, time\n"
                "if sys.argv[1:] == ['--list', '--format', 'terse']:\n"
                "    print('a::ok: test\\nb::hang: test')\n"
                "    sys.exit(0)\n"
                "print('test b::hang has been running for over 60 seconds', flush=True)\n"
                "time.sleep(60)\n"
            )
            hang_bin.chmod(0o755)
            res = subprocess.run(
                [ROOT / "tooling/catalyst-test-binary.sh", f"{hang_bin}\tslice=2/2", directory, "4", "4"],
                capture_output=True, text=True,
                env={**os.environ, "CATALYST_TEST_BINARY_TIMEOUT": "1"},
            )
            self.assertEqual(res.returncode, 1)
            self.assertIn("catalyst-test: hang_slice[2/2] ran past the 1s deadline; unfinished tests: b::hang", res.stdout)

    def test_actual_test_script_rejects_filters_skipped_binaries_and_early_exit(self):
        script = (ROOT / "tooling/catalyst-test.sh").read_text()
        guard.validate_test_script(script)
        guard.validate_test_script(script.replace("# Run the node", "# Runs the node"))
        for bad in [script.replace("#!/usr/bin/env bash", "#!/usr/bin/env true"),
                    script.replace("set -euo pipefail", "set -uo pipefail"),
                    script.replace('"$@" --no-run', '"$@" --test unrelated --no-run'),
                    script.replace('"$root/tooling/catalyst-test-binary.sh" {}', '"$root/tooling/catalyst-test-binary.sh" --skip required {}'),
                    script.replace("shards[number % total].append(row)", "pass"),
                    script.replace("for number, row in enumerate(rows):", "for number, row in enumerate(rows[:1]):"),
                    script.replace("order = lambda shard: sorted(shard,", "order = lambda shard: sorted(shard[:1],"),
                    script.replace("best = min((i for i in range(total)", "best = min((i for i in range(1)"),
                    script.replace("    shards[best].append(row)", "    shards[best].append(row) if time(row) else None"),
                    script.replace("for row in order(shards[index - 1]):", "for row in order(shards[0]):"),
                    script.replace('"$durations" > "$logs/shard"', '/dev/null > "$logs/shard"'),
                    script.replace('durations="$root/', 'durations="${durations:-$root/'),
                    script.replace('${CATALYST_TEST_SHARD:-1/1}', '${CATALYST_TEST_SHARD:-1/2}'),
                    script.replace('[[ "$shard" =~ ^[1-9][0-9]*/[1-9][0-9]*$ ]] && ', ''),
                    script.replace('< "$logs/others"', '< <(head -n 1 "$logs/others")'),
                    script.replace('run "$socket_jobs" < "$logs/sockets"\n', ''),
                    script.replace('artifact["executable"], sep="\\t")', 'artifact["executable"], sep="\\t") if "comms" not in artifact["executable"] else None'),
                    script.replace('LC_ALL=C sort "$logs/binaries" | python3', 'sort -k3 "$logs/binaries" | python3'),
                    script.replace('LC_ALL=C sort "$logs/binaries" | python3', 'sort "$logs/binaries" | python3'),
                    script.replace('[ -z "$same" ] || ', ''),
                    script.replace('same=$(cut -f1,2 "$logs/binaries" | LC_ALL=C sort | LC_ALL=C uniq -d)\n', 'same=\n'),
                    script.replace('cargo test --locked "$@" --doc\n', ''),
                    script.replace('${CATALYST_TEST_DOC_SHARD:-$index}', '${CATALYST_TEST_DOC_SHARD:-0}'),
                    script.replace(' && [ "$doc" -le "$total" ]', ''),
                    script.replace('if [ "$doc" -eq "$index" ]; then', 'if [ "$doc" -ne "$index" ]; then'),
                    script.replace('for part in range(1, count + 1):', 'for part in range(1, count):'),
                    script.replace("cores=", "exit 0\ncores=")]:
            with self.subTest(bad=bad[-100:]), self.assertRaisesRegex(ValueError, "catalyst-test.sh"):
                guard.validate_test_script(bad)

    def test_actual_binary_runner_rejects_a_removed_deadline_or_a_silenced_report(self):
        script = (ROOT / "tooling/catalyst-test.sh").read_text()
        runner = (ROOT / "tooling/catalyst-test-binary.sh").read_text()
        guard.validate_test_script(script, runner)
        watchdog = """(nap=; trap 'kill "$nap" 2>/dev/null; exit 0' TERM; sleep "$deadline" & nap=$!; wait "$nap"; : > "$overdue"; kill -9 "$running" 2>/dev/null) >/dev/null 2>&1 &"""
        interrupt = """trap '[ -z "$watchdog" ] || kill "$watchdog" 2>/dev/null; kill -9 "$running" 2>/dev/null; exit 130' INT TERM"""
        for bad in [runner.replace(watchdog, ""),
                    runner.replace(watchdog, watchdog.replace("kill -9", "true")),
                    runner.replace('deadline="${CATALYST_TEST_BINARY_TIMEOUT:-900}"', "deadline=0"),
                    runner.replace("*[!0-9]*)", "*[!0-9a-z]*)"),
                    runner.replace(interrupt, ""),
                    runner.replace('"$binary" > "$log" 2>&1 &', '"$binary" > "$log" 2>&1'),
                    runner.replace('selected = sorted(names)[part - 1 :: total]', 'selected = sorted(names)[:1]'),
                    runner.replace('wait "$running" || status=$?', "status=0"),
                    runner.replace('echo "$line" >> "$logs/failures"', ""),
                    runner.replace('\ncat "$log"\n', "\n")]:
            with self.subTest(bad=bad[-100:]), self.assertRaisesRegex(ValueError, "catalyst-test-binary.sh"):
                guard.validate_test_script(script, bad)

    def test_shared_vendor_resolution_rejects_fork_and_registry_lock(self):
        guard.verify_resolution()
        with tempfile.TemporaryDirectory(prefix="enet-resolution-") as tmp:
            root = Path(tmp)
            for relative in ["services/catalyst/Cargo.toml", "services/catalyst/Cargo.lock",
                             "services/catalyst/comms/Cargo.toml", "rendering/bevy-explorer/source/Cargo.toml",
                             "rendering/bevy-explorer/source/Cargo.lock", "rendering/bevy-explorer/source/crates/comms/Cargo.toml",
                             "library/dcl-satellite-tiles/Cargo.toml", "services/catalyst/explore/Cargo.toml",
                             "rendering/bevy-explorer/source/crates/image_processing/Cargo.toml"]:
                destination = root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, destination)
            guard.verify_resolution(root)
            manifest = root / "rendering/bevy-explorer/source/Cargo.toml"
            original = manifest.read_text()
            manifest.write_text(original.replace('../../../library/vendor/rusty_enet', '../../../library/vendor/client_fork'))
            with self.assertRaisesRegex(ValueError, "single pinned vendor path"):
                guard.verify_resolution(root)
            manifest.write_text(original)
            lock = root / "services/catalyst/Cargo.lock"
            lock.write_text(lock.read_text().replace('name = "rusty_enet"\nversion = "0.4.0"', 'name = "rusty_enet"\nversion = "0.4.0"\nsource = "registry+https://example.invalid/index"'))
            with self.assertRaisesRegex(ValueError, "exactly one local"):
                guard.verify_resolution(root)
            lock.write_text((ROOT / "services/catalyst/Cargo.lock").read_text())
            guard.verify_resolution(root)
            # basisu: a second copy for the tiles crate, a registry lock, or a consumer off the shared pin
            tiles = root / "library/dcl-satellite-tiles/Cargo.toml"
            original = tiles.read_text()
            tiles.write_text(original.replace('path = "../vendor/basisu"', 'path = "../../rendering/vendor/basisu"'))
            with self.assertRaisesRegex(ValueError, "dcl-satellite-tiles: basisu must use the single pinned vendor path"):
                guard.verify_resolution(root)
            tiles.write_text(original)
            engine_lock = root / "rendering/bevy-explorer/source/Cargo.lock"
            original = engine_lock.read_text()
            engine_lock.write_text(original.replace('name = "basisu"\nversion = "0.1.0"', 'name = "basisu"\nversion = "0.1.0"\nsource = "registry+https://example.invalid/index"'))
            with self.assertRaisesRegex(ValueError, "the basisu lock must resolve exactly one local crate"):
                guard.verify_resolution(root)
            engine_lock.write_text(original)
            explore = root / "services/catalyst/explore/Cargo.toml"
            explore.write_text(explore.read_text().replace("dcl-satellite-tiles.workspace = true", 'dcl-satellite-tiles = { path = "../../../library/dcl-satellite-tiles" }'))
            with self.assertRaisesRegex(ValueError, "explore: dcl-satellite-tiles must inherit"):
                guard.verify_resolution(root)

    def test_missing_or_renamed_target(self):
        # The executable map, not source attribute scanning, defines available targets.
        with unittest.mock.patch.object(guard, "run", return_value='{"reason":"build-finished","success":true}\n'):
            targets = guard.compiled_targets([], ROOT)
            with self.assertRaisesRegex(ValueError, "missing required target"):
                guard.verify_targets({"removed": ["required"]}, targets)
        with self.assertRaisesRegex(ValueError, "missing required target"):
            guard.verify_targets({"renamed": ["required"]}, {"old": "unused"})


class IntegrationTargetTests(unittest.TestCase):
    """The node's integration tests link as a few grouped binaries (autotests = false)."""

    def setUp(self):
        self.node = ROOT / "services/catalyst"
        self.manifest = tomllib.loads((self.node / "Cargo.toml").read_text())
        self.targets = {target["name"]: target["path"] for target in self.manifest["test"]}

    def test_every_file_under_tests_runs_in_exactly_one_target(self):
        self.assertIs(self.manifest["package"]["autotests"], False)
        tests = self.node / "tests"
        roots = {(self.node / path).resolve() for path in self.targets.values()}
        modules = []
        for root in roots:
            for path, name in re.findall(r'^#\[path = "([^"/]+)\.rs"\]\nmod (\w+);$', root.read_text(), re.M):
                self.assertEqual(path, name, f"{root.name}: a module is named after its file")
                modules.append(path)
        self.assertEqual(len(modules), len(set(modules)), "a file runs in one target only")
        files = {path.stem for path in tests.glob("*.rs") if path.resolve() not in roots}
        self.assertEqual(set(modules), files, "every tests/*.rs file is a module of one grouped target")
        mains = {f"tests/{path.parent.name}/main.rs" for path in tests.glob("*/main.rs")}
        self.assertLessEqual(mains, set(self.targets.values()), "every tests/<dir>/main.rs is a [[test]] target")

    def test_every_recorded_time_names_a_test_target(self):
        # A stale line would only be ignored, so every line names a real target once.
        recorded = [line.split("\t") for line in (ROOT / "tooling/catalyst-test-durations.tsv").read_text().splitlines()
                    if line.strip() and not line.startswith("#")]
        self.assertEqual(len(recorded), len({(fields[0], fields[1]) for fields in recorded}))
        for fields in recorded:
            self.assertIn(len(fields), (3, 4))
            source, kind, seconds = fields[:3]
            with self.subTest(source=source):
                self.assertTrue((self.node / source).is_file())
                self.assertIn(kind, ("lib", "bin", "test"))
                self.assertRegex(seconds, r"^(0|[1-9][0-9]*)$")
                if len(fields) == 4:
                    self.assertRegex(fields[3], r"^[1-9][0-9]*$")
                    self.assertFalse(Path(source).stem.startswith("sockets_"))


class DevScriptTests(unittest.TestCase):
    def run_fixture(self, scenario="good", ci="true", platform="Darwin", kernel="65536"):
        bash = shutil.which("bash")
        if os.name == "nt":
            bash = str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe")
        if not bash or not Path(bash).exists():
            self.skipTest("bash unavailable")
        with tempfile.TemporaryDirectory(prefix="dev-regression-") as tmp:
            root = Path(tmp)
            tools = root / "bin"
            tools.mkdir()
            log = root / "calls"
            def executable(name, body):
                path = tools / name
                path.write_text("#!/bin/bash\nset -eu\n" + body + "\n", newline="\n")
                path.chmod(0o755)
            executable("foundation-dev", r'''echo "foundation:$*" >> "$CALLS"
if [ "$1" = env ]; then
  printf 'export FOUNDATION_DEV_ROOT=%q\n' "$FIXTURE_ROOT"
  if [ "$SCENARIO" != unset-pg ]; then
    printf 'export FOUNDATION_DEV_TEST_DATABASE_URL=%q\n' "$FIXTURE_PG"
  fi
fi''')
            executable("nats-server", 'echo "nats:$*" >> "$CALLS"; [ "$SCENARIO" != bad-nats ]; echo "nats-server fixture"')
            # Exercise the macOS resource branch on every host without depending
            # on /usr/sbin or changing the machine's actual resource limits.
            executable("uname", '[ "$*" = -s ]; echo "$FIXTURE_PLATFORM"')
            executable("sysctl", '''[ "$*" = '-n kern.maxfilesperproc' ]
echo "resource:sysctl $*" >> "$CALLS"
echo "$FIXTURE_KERNEL"''')
            executable("python3", '''echo "python:$*" >> "$CALLS"
[ "$SCENARIO" != guard-fail ]
if [ "$*" = "tooling/dev-regressions.py --archipelago-external" ]; then
  # Outlasts the broad run, which must not stop the stack before it ends.
  sleep 1
  echo "provisioned fixture output"
  echo external-done >> "$CALLS"
  if [ "$SCENARIO" = external-fail ]; then exit 8; fi
fi''')
            executable("cargo", 'echo "cargo:$*" >> "$CALLS"; if [ "$1" = check ] && [ "$SCENARIO" = check-fail ]; then exit 7; fi')
            executable("make", r'''echo "make:$*" >> "$CALLS"
[ "$PULSE_NATS_SERVER_BIN" = "$ARCHIPELAGO_NATS_SERVER_BIN" ]
[ "$PULSE_NATS_SERVER_BIN" = "$(command -v nats-server)" ]
[ "$CATALYST_TEST_DATABASE_URL" = "$FIXTURE_PG" ]
[ "${GITHUB_ACTIONS-unset}" = "$EXPECTED_CI" ]
echo verified-exports >> "$CALLS"
if [ "$SCENARIO" = broad-fail ]; then exit 9; fi''')
            if scenario == "missing-nats":
                (tools / "nats-server").unlink()
            environment = dict(os.environ, CALLS=log.as_posix(), FIXTURE_ROOT=root.as_posix(),
                               FIXTURE_PG=" " if scenario == "blank-pg" else "postgres://fixture",
                               SCENARIO=scenario, EXPECTED_CI=ci if ci is not None else "unset",
                               FIXTURE_PLATFORM=platform, FIXTURE_KERNEL=kernel)
            environment.pop("FOUNDATION_DEV_TEST_DATABASE_URL", None)
            if scenario == "missing-pg":
                environment["FIXTURE_PG"] = ""
            if ci is None:
                environment.pop("GITHUB_ACTIONS", None)
            else:
                environment["GITHUB_ACTIONS"] = ci
            # Git Bash converts Windows paths passed through PATH differently; set it in bash.
            command = 'export PATH="$1:/usr/bin:/bin"; bash "$2" rust'
            if os.name == "nt":
                command = 'export PATH="$(cygpath -u "$1"):/usr/bin:/bin"; bash "$2" rust'
            command = '''ulimit() {
  case "$*" in -Sn) echo 65536 ;; -Hn) echo unlimited ;; *) return 77 ;; esac
}
export -f ulimit
''' + command
            result = subprocess.run([bash, "-c", command, "fixture", tools.as_posix(),
                                     (ROOT / "tooling/dev-test.sh").as_posix()], env=environment,
                                    text=True, capture_output=True)
            return result, log.read_text() if log.exists() else ""

    def test_macos_ordinary_suite_does_not_probe_stress_resources(self):
        result, calls = self.run_fixture()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("resource:sysctl", calls)
        self.assertNotIn("descriptors", result.stdout)
        self.assertIn("verified-exports", calls)
        self.assertEqual(calls.count("foundation:down"), 1, calls)

    def test_macos_stock_kernel_runs_ordinary_suite_without_stress_floor(self):
        result, calls = self.run_fixture(kernel="61440")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("resource:sysctl", calls)
        for command in ("python:", "cargo:", "make:"):
            self.assertIn(command, calls)
        self.assertEqual(calls.count("foundation:down"), 1, calls)

    def test_good_exports_cleanup_and_one_broad_run(self):
        for ci in ["true", "false", None]:
            result, calls = self.run_fixture(ci=ci)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls.count("make:"), 1, calls)
            self.assertIn("verified-exports", calls)
            self.assertEqual(calls.count("foundation:down"), 1, calls)
            self.assertIn("foundation:up --postgres-only", calls)
            self.assertIn("foundation:wait --postgres-only", calls)
            self.assertEqual(calls.count("python:tooling/dev-regressions.py --archipelago-external"), 1, calls)
            self.assertEqual(calls.count("python:tooling/archipelago-fixtures.py check"), 1, calls)

    def test_the_provisioned_tests_start_after_the_broad_run_has_finished(self):
        result, calls = self.run_fixture()
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = calls.splitlines()
        self.assertLess(lines.index("verified-exports"),
                        lines.index("python:tooling/dev-regressions.py --archipelago-external"), calls)

    def test_external_failure_fails_the_step_after_the_broad_runtime(self):
        result, calls = self.run_fixture("external-fail")
        self.assertEqual(result.returncode, 8, result.stdout + result.stderr)
        self.assertEqual(calls.count("python:tooling/dev-regressions.py --archipelago-external"), 1, calls)
        self.assertEqual(calls.count("make:"), 1, calls)
        self.assertIn("provisioned fixture output", result.stdout)
        self.assertIn("dev-test: the provisioned Archipelago tests failed with status 8", result.stdout)
        self.assertLess(calls.index("external-done"), calls.index("foundation:down"), calls)
        self.assertEqual(calls.count("foundation:down"), 1, calls)

    def test_broad_failure_still_waits_for_and_shows_the_provisioned_tests(self):
        result, calls = self.run_fixture("broad-fail")
        self.assertEqual(result.returncode, 9, result.stdout + result.stderr)
        self.assertEqual(calls.count("python:tooling/dev-regressions.py --archipelago-external"), 1, calls)
        self.assertIn("provisioned fixture output", result.stdout)
        self.assertNotIn("provisioned Archipelago tests failed", result.stdout)
        self.assertLess(calls.index("external-done"), calls.index("foundation:down"), calls)
        self.assertEqual(calls.count("foundation:down"), 1, calls)

    def test_vendor_compile_failure_stops_before_runtime(self):
        result, calls = self.run_fixture("check-fail")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("cargo:check --locked --manifest-path library/vendor/rusty_enet/Cargo.toml --all-features --all-targets", calls)
        self.assertNotIn("cargo:test", calls)
        self.assertNotIn("make:", calls)
        self.assertEqual(calls.count("foundation:down"), 1, calls)

    def test_missing_bad_prerequisites_and_guard_never_run_bodies(self):
        scenarios = ["bad-nats", "missing-pg", "unset-pg", "blank-pg", "guard-fail"]
        if not Path("/bin/nats-server").exists():
            scenarios.insert(0, "missing-nats")
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                result, calls = self.run_fixture(scenario)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                if scenario in ["missing-pg", "unset-pg", "blank-pg"]:
                    self.assertIn("FOUNDATION_DEV_TEST_DATABASE_URL must name disposable PostgreSQL", result.stderr)
                    self.assertNotIn("unbound variable", result.stderr)
                self.assertNotIn("make:", calls)
                self.assertNotIn("cargo:", calls)
                self.assertEqual(calls.count("foundation:down"), 1, calls)


if __name__ == "__main__":
    unittest.main()
