#!/usr/bin/env python3
"""Check mandatory inventory and explicitly provisioned external libtests."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parent.parent
SELECTION = "--workspace --exclude dcl-scene-cli --exclude dcl-scene-authoring --exclude dcl-scene-build --exclude dcl-preview-tunnel --exclude dcl-preview-tunnel-protocol --features catalyst/test-support"
BROAD = "tooling/catalyst-test.sh " + SELECTION
VENDOR = "cargo test --locked --manifest-path library/vendor/rusty_enet/Cargo.toml --lib"
VENDOR_CHECK = "cargo check --locked --manifest-path library/vendor/rusty_enet/Cargo.toml --all-features --all-targets"
BEVY = 'cargo test --all "${runtime_features[@]}" --profile ci-test --locked -- --test-threads=1'
BEVY_RUNTIME_FEATURES = (
    "          runtime_features=()\n"
    '          if [ "$RUNNER_OS" = Linux ]; then\n'
    "            runtime_features=(--features dcl_deno_ipc/embed-scene-runtime)\n"
    "          fi\n"
)
EXTERNAL_COMMAND = "python3 tooling/dev-regressions.py --archipelago-external"
RUNTIME = 'make -C "$FOUNDATION_DEV_ROOT" catalyst-test || broad=$?'
SEQUENCE = [
    'broad=0',
    RUNTIME,
    'external=0',
    EXTERNAL_COMMAND + " || external=$?",
    '[ "$external" -eq 0 ] || echo "dev-test: the provisioned Archipelago tests failed with status $external"',
    '[ "$external" -eq 0 ] || [ "${GITHUB_ACTIONS:-}" != true ] || echo "::error title=Provisioned Archipelago tests failed::status $external"',
    '[ "$broad" -eq 0 ] || exit "$broad"',
    '[ "$external" -eq 0 ] || exit "$external" ;;',
]
AUTH_STRESS = "rpc_validator::tests::provisioned_rpc_workload_runs_3000_verifiers_at_nine_links"
EXTERNAL_SHARD = "CATALYST_TEST_PROVISIONED_SHARD"
EXTERNAL = [
    ("catalyst_comms", "lib", "pulse::cluster::nats::statistics_tests::statistics_live_broker_late_join_and_reconnect_recover_complete_state"),
    ("sockets_3", "test", "archipelago_socket_bounds::orderly_shutdown_drains_authenticated_disconnect_to_live_pulse"),
    ("sockets_3", "test", "archipelago_socket_bounds::idle_transport_retires_no_pong_but_preserves_pong_and_data_activity"),
]
MANDATORY_ARCHIPELAGO = {
    ("catalyst_comms", "lib"): [
        "stats::tests::http_tests::method_admission_preserves_the_stats_response_and_bounds_process_labels",
        "stats::tests::http_tests::process_http_metrics_cover_claimed_routes_nested_services_and_retired_scrapes",
        "stats::tests::http_tests::retired_scrapes_follow_the_stats_fallback_and_lifecycle_probes_keep_their_values",
        "archipelago::handlers::tests::diagnostics_record_into_the_process_and_the_connector_scrape_is_gone",
        "stats::runtime::tests::lifecycle_reports_real_listener_start_and_shutdown_without_dependency_probes",
        "archipelago::ws::io::bounds_tests::congestion_requires_ten_continuously_full_seconds_and_emits_1013_at_a_frame_boundary",
        "archipelago::ws::io::bounds_tests::full_queue_preserves_accepted_frames_and_rejects_later_assignments",
        "archipelago::registry::mailbox::tests::occupancy_deadline_survives_handoff_and_resets_only_after_release",
        "archipelago::registry::mailbox::tests::capacity_follows_accepted_assignments_through_validation_until_drop",
        "archipelago::ws::io::bounds_tests::blocked_direct_output_keeps_original_stamp_while_servicing_full_mailbox",
        "archipelago::registry::tests::full_assignment_retries_even_after_older_accepted_frames_flush",
        "gatekeeper::admission::relay_authority::tests::failed_generation_check_clears_only_the_matching_renewal_without_extending_its_lease",
        "protocol::bus::selection_view::tests::complete_bad_digest_fails_at_the_last_page_and_valid_empty_views_complete",
        "pulse::application_relay::http::tests::generation_loss_refuses_a_late_http_lease_and_further_cached_admission",
        "gatekeeper::admission::cluster::generation::tests::exact_operation_permission_is_single_use_and_never_refreshes_its_deadline",
        "protocol::bus::selection_view::tests::bounded_selection_view_transfers_more_than_one_reply_and_refuses_mixed_or_missing_pages",
        "protocol::bus::selection_view::tests::two_interleaved_readers_share_one_immutable_multpage_view",
        "protocol::bus::selection_view::tests::worst_case_selection_entry_and_page_encoding_fit_the_declared_bounds",
        "archipelago::config::tests::ban_sweep_resolve_keeps_milliseconds_from_process_config",
        "archipelago::config::tests::ban_sweep_environment_parser_keeps_defaults_delays_and_errors",
        "archipelago::enforcement::tests::ban_sweep_waits_for_default_first_interval",
        "archipelago::enforcement::tests::ban_sweep_first_pass_override_runs_immediately_without_resetting_cadence",
        "archipelago::enforcement::tests::ban_sweep_subsecond_ticks_skip_overlap_without_resetting_cadence",
        "archipelago::enforcement::tests::ban_sweep_missed_ticks_do_not_burst_or_accumulate_while_busy",
        "archipelago::enforcement::tests::ban_sweep_cancel_before_first_tick_starts_no_pass",
        "archipelago::enforcement::tests::ban_sweep_cancel_keeps_running_pass_owned_until_completion",
        "archipelago::enforcement::tests::ban_sweep_stuck_pass_uses_existing_shutdown_deadline",
        "archipelago::ws::raw_transport::tests::production_partial_write_retirement_keeps_capacity_until_the_reader_drops",
        "archipelago::ws::raw_transport::tests::axum_reader_and_writer_cannot_drain_a_partial_frame_after_retirement",
        "archipelago::ws::io::tests::capacity_is_retained_until_both_shared_transport_directions_drop",
        "archipelago::ws::raw_transport::tests::positive_raw_reads_observe_partial_headers_masks_and_payloads",
        "archipelago::ws::raw_transport::tests::admission_consumes_http_read_ahead_once_and_terminal_input_cannot_rearm",
        "archipelago::ws::raw_transport::tests::zero_and_error_reads_never_advance_activity_or_generation",
        "archipelago::ws::raw_transport::tests::ordinary_output_and_clean_close_still_reach_the_lower_transport",
        "archipelago::ws::raw_transport::tests::an_observed_read_wins_idle_retirement_and_terminal_state_is_permanent",
        "archipelago::ws::raw_transport::tests::mounted_partial_header_mask_and_payload_reset_idle_before_parsing",
        "archipelago::ws::raw_transport::tests::mounted_http_read_ahead_is_consumed_once_before_partial_frame_activity",
        "archipelago::ws::raw_transport::tests::ordinary_http_preserves_peer_address_and_stays_unarmed",
        "archipelago::registry::tests::legacy_candidates_follow_completion_rank_and_exact_generation",
        "archipelago::ws::io::bounds_tests::durable_selected_transport_delivery_retains_exact_binding_and_socket_generation",
        "gatekeeper::admission::cluster::fence::tests::selected_realm_transitions_require_exact_owned_or_lapsed_predecessors",
        "gatekeeper::admission::cluster::fence::tests::selected_hints_retain_one_bounded_latest_desire_without_claiming_authority",
        "gatekeeper::admission::cluster::fence::tests::selected_replay_rotates_beyond_queue_capacity_without_a_global_tick_and_retains_old_sources",
        "gatekeeper::admission::cluster::subscriber::wallet_queue::tests::maintenance_has_lifetime_credit_item_and_running_bounds_with_event_headroom",
        "gatekeeper::admission::cluster::subscriber::wallet_queue::tests::maintenance_credit_remains_charged_until_uncertain_mutation_settles",
        "gatekeeper::admission::cluster::subscriber::tests::shutdown_settles_all_selected_targets_independently_of_due_maintenance_filter",
        "gatekeeper::admission::cluster::fence::tests::healthy_owned_replay_waits_for_renewal_but_a_new_desire_is_due_immediately",
        "gatekeeper::admission::cluster::subscriber::wallet_queue::tests::maintenance_capacity_notifications_refill_more_than_the_global_queue_without_a_timer",
        "gatekeeper::admission::cluster::subscriber::wallet_queue::tests::an_urgent_retry_keeps_its_cold_credit_and_cannot_overtake_earlier_wallet_work",
        "gatekeeper::admission::cluster::subscriber::wallet_queue::tests::retained_mutation_credit_survives_work_completion_and_can_schedule_its_own_settlement_at_capacity",
        "archipelago::ws::legacy_decode::tests::locked_buffer_decoder_differential_corpus",
        "stats::tests::http_tests::source_handler_fixtures_match_pulse_state_and_all_http_aliases",
        "stats::tests::every_contiguous_change_is_visible_at_callback_completion_and_gaps_require_recovery",
        "archipelago::observations::tests::queue_saturation_and_unavailable_shutdown_count_every_lost_observation",
        "archipelago::tests::shutdown_waits_for_handler_observations_after_writers_are_gone",
        "pulse::cluster::nats::statistics_tests::statistics_publisher_recovers_during_single_item_refill",
        "pulse::cluster::nats::statistics_tests::statistics_publisher_preserves_checkpoint_prefix_during_continuous_backlog",
        "pulse::statistics::tests::overflow_and_failed_transfer_discard_pending_checkpoint_for_complete_recovery",
        "archipelago::ws::io::tests::legacy_heartbeat_encodings_receive_identical_rate_accounting",
        "stats::tests::http_tests::standalone_normalizes_dot_segments_without_collapsing_slashes",
        "archipelago::auth::tests::contract_challenge_is_verified_by_configured_validator",
        "archipelago::auth::tests::pending_contract_verifications_release_lock_and_commit_only_current_issuance_once",
        "archipelago::auth::tests::discarded_or_cancelled_contract_verification_cannot_consume_a_challenge",
        "archipelago::auth::tests::challenge_expiring_during_rpc_is_not_redeemed",
        "archipelago::auth::tests::contract_refusal_missing_provider_and_peer_trust_fail_closed",
        "archipelago::auth::tests::delegated_and_mixed_contract_chains_preserve_binding_expiry_and_ten_link_limit",
        "archipelago::auth::tests::a_cached_delegation_cannot_authorize_a_new_challenge_after_revocation",
        "archipelago::ws::tests::dedup_preserves_fractional_infinite_and_number_subtraction_boundaries",
        "stats::tests::http_tests::selected_sql_metadata_order_reaches_hot_scenes_http",
        "stats::tests::content_tests::selected_sql_content_applies_shared_denylist_before_top_100",
        "archipelago::tests::mounted_hot_scenes_share_local_content_policy_for_get_and_head",
        "archipelago::ws::io::bounds_tests::peer_close_drains_only_clean_readiness_and_never_partial_frames",
        "archipelago::ws::io::bounds_tests::clean_peer_close_discards_queue_and_preempts_kick_restart_without_start_send",
        "archipelago::ws::io::bounds_tests::owner_kick_sends_terminal_only_from_a_clean_frame_boundary",
        "archipelago::ws::io::bounds_tests::stalled_clean_control_flush_releases_permit_once_at_existing_deadline",
        "archipelago::ws::io::bounds_tests::peer_close_wakes_idle_production_writer_without_a_lost_notification",
        "archipelago::ws::io::bounds_tests::peer_close_during_production_authority_wait_never_begins_the_held_credential",
        "archipelago::ws::io::bounds_tests::physical_readiness_rechecks_selected_credentials_and_keeps_signaling_live",
        "archipelago::ws::io::bounds_tests::physical_readiness_rechecks_durable_policy_and_exact_configured_fence",
        "archipelago::ws::io::bounds_tests::same_session_replacement_during_fresh_authorization_never_starts_old_credential",
        "archipelago::ws::io::bounds_tests::a_completed_send_can_echo_but_failed_or_timed_out_sends_never_salvage",
        "archipelago::auth::tests::opaque_issuance_isolates_equal_nonces_and_stale_cleanup",
        "archipelago::auth::tests::same_wallet_challenges_survive_mismatch_and_invalid_signature",
        "archipelago::auth::tests::historical_lookup_and_call_preserve_opaque_issuance_consumption_reissue_and_expiry",
        "protocol::bus::control_position::tests::selected_intent_vectors_use_exact_closed_bytes_and_preserve_signed_zero",
        "protocol::bus::cluster::tests::complete_selected_reply_boundaries_match_canonical_bytes_without_truncating_pending",
        "protocol::bus::cluster::tests::selection_retirement_codec_is_exact_bounded_and_negative_only",
        "pulse::cluster::assignments::current_tests::retirement_requires_complete_absence_and_survives_record_and_control_gc",
        "pulse::cluster::assignments::current_tests::retirement_withholds_blocked_pending_and_successor_current_evidence",
        "pulse::cluster::control::tests::versions_share_wallet_capacity_and_unproved_mixed_heads_never_select",
        "pulse::cluster::control::tests::duplicate_does_not_refresh_live_expiry_for_either_version",
        "pulse::cluster::control::tests::explicit_withdrawal_is_terminal_but_live_expiry_can_resume",
        "pulse::cluster::control::tests::same_epoch_session_is_fixed",
        "pulse::cluster::control::tests::native_aba_preserves_cleanup_across_terminal_and_expired_control_heads",
        "pulse::cluster::assignments::current_tests::native_arrival_departure_without_pass_or_lookup_invalidates_all_legacy_variants",
        "pulse::cluster::assignments::current_tests::native_current_peer_and_exhausted_legacy_revalidation_never_reauthorize_old_stamps",
        "pulse::cluster::tests::native_reservation_survives_unusable_position_and_different_legacy_session",
        "pulse::cluster::tests::native_reservation_outweighs_legacy_owner_and_terminal_tombstone",
        "gatekeeper::admission::cluster::fence::tests::selected_wire_vectors_preserve_exact_u64_json_and_refuse_unknown_authority",
        "gatekeeper::admission::cluster::fence::tests::old_unknown_and_cleanup_only_snapshots_cannot_create_admission_stamps",
        "gatekeeper::admission::island_refresh::tests::selected_u64_domains_refresh_through_real_nats_and_persisted_assignment_documents",
        "archipelago::observations::tests::saturated_heartbeats_cannot_drop_or_overtake_a_waiting_disconnect",
        "archipelago::observations::tests::disconnect_waiters_retain_admission_credit_across_repeated_churn",
        "archipelago::observations::tests::disconnect_admission_ignores_link_readiness_but_counts_bus_and_shutdown_loss",
        "archipelago::observations::tests::refused_observations_count_every_loss_without_logging_on_the_socket_path",
        "pulse::statistics::tests::draining_changes_releases_bytes_while_the_backlog_stays_nonempty",
        "stats::tests::indexed_changes_preserve_order_and_rebuild_after_removal_and_recovery",
        "stats::tests::render_tests::f32_position_extremes_and_receipt_rounding_keep_exact_public_bytes",
        "stats::tests::render_tests::discovery_uses_absolute_strict_age_and_advertised_count",
        "stats::tests::content_tests::selected_metadata_keeps_index_key_order_and_distinguishes_omitted_fields",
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
        "entity::tests::deployment_metadata_retains_order_and_exact_scalars",
        "validator::jsjson::tests::strict_serialization_retains_exact_integer_boundaries",
        "sync_deployer::tests::ordered_projection_keeps_local_and_sync_structural_parsing_distinct",
        "sync_deployer::tests::flushed_batches_preserve_metadata_order_and_scalars",
        "sync_deployer::tests::metadata_guard_rejects_nul_even_on_conflict_and_rolls_back_mixed_batches",
        "sync_deployer::tests::metadata_unicode_refusals_distinguish_json_input_from_scene_index",
        "sync_deployer::tests::metadata_and_retry_cleanup_roll_back_when_content_insert_fails",
        "sync_deployer::tests::cancelling_a_flush_after_insert_keeps_retry_and_ordered_replay",
        "sync_deployer::tests::stalled_flush_backlog_retains_order_with_bounded_batches",
        "write_path_tests::a_signed_scene_deploys_serves_and_unpublishes_end_to_end",
        "write_path_tests::a_signed_positional_scene_keeps_metadata_and_immutable_bytes",
        "partial_deployments::tests::a_scene_uploaded_in_batches_is_published_by_its_last_batch",
        "validator::jsjson::tests::strict_deserialization_preserves_literal_number_marker",
        "validator::jsjson::tests::strict_nested_markers_duplicates_and_index_keys_keep_json_semantics",
        "validator::jsjson::tests::strict_parser_retains_existing_overflow_and_surrogate_refusals",
        "validator::jsjson::tests::strict_wide_objects_keep_first_position_with_last_decoded_value",
        "validator::item_hash::tests::item_hash_explicitly_retains_legacy_number_marker_interpretation",
        "validator::third_party::tests::third_party_hash_explicitly_retains_legacy_number_marker_interpretation",
        "tests::ordinary_content_routes_keep_value_metadata_projection",
        "write_path_tests::a_profile_with_nul_metadata_preserves_the_write_error_and_active_profile",
    ],
    ("catalyst_storage", "lib"): [
        "content::tests::store_file_links_a_spooled_file_and_leaves_the_source",
    ],
    ("catalyst_worlds", "lib"): [
        "core::tests::partial_uploads::two_replicas_completing_one_entity_publish_it_once",
        "core::tests::partial_uploads::a_completion_consumed_after_upsert_replays_before_reservation",
        "core::tests::partial_uploads::a_reservation_disappearance_without_a_receipt_is_refused",
        "core::tests::partial_uploads::a_reservation_disappearance_with_an_expired_receipt_is_refused",
        "core::tests::partial_uploads::a_reservation_disappearance_with_another_signers_receipt_is_refused",
    ],
    ("catalyst", "lib"): [
        "presence::tests::module_sources::validated_historical_sync_order_reaches_hot_scenes_http",
        "presence::tests::module_sources::numeric_statistics_reach_about_and_realm_routes_without_signed_narrowing",
        "presence::tests::module_sources::archive_retains_one_statistics_snapshot_while_content_awaits",
        "presence::tests::module_sources::archive_reads_selected_sql_metadata_and_omits_non_string_fields",
        "presence::tests::module_sources::selected_sql_archive_observes_shared_content_policy",
    ],
    ("node_2", "test"): [
        "stats_metrics_startup::cli_preflight_precedes_role_startup",
        "stats_metrics_startup::serve_warns_once_with_only_the_names_of_retired_metrics_settings",
        "comms_v4_assignment_fence::selected_identity_domains_survive_production_assignment_json_postgres_roundtrip",
        "comms_v4_assignment_fence::selected_realm_ownership_tracks_native_without_ws_and_borrows_external_rows_read_only",
        "comms_v4_assignment_fence::lost_selected_claim_and_publication_acknowledgments_reconcile_without_restoring_a_predecessor",
        "comms_v4_assignment_fence::recovery::started_native_periodic_replay_retries_a_borrowed_null_row_after_lapse",
        "comms_v4_assignment_fence::recovery::started_native_periodic_replay_retries_a_borrowed_assignment_row_after_lapse",
        "comms_v4_assignment_fence::recovery::started_native_periodic_replay_retries_a_foreign_row_after_lapse",
        "comms_v4_assignment_fence::recovery::started_native_periodic_replay_survives_one_lookup_failure_without_another_hint",
        "comms_v4_assignment_fence::recovery::started_selected_periodic_retirement_reclaims_capacity_across_native_and_legacy_churn",
        "comms_v4_assignment_fence::recovery::started_selected_retirement_rejects_a_delayed_negative_after_native_reconnect_or_successor",
        "comms_v4_assignment_fence::recovery::started_selected_retirement_retains_uncertain_attempt_credit_until_exact_sql_settlement",
        "comms_v4_assignment_fence::recovery::started_selected_retirement_waits_for_a_lease_and_preserves_a_real_foreign_successor",
        "comms_v4_assignment_fence::recovery::a_stationary_reconnect_refills_the_claim_once_despite_an_old_participant",
        "comms_v4_assignment_fence::recovery::a_stale_connect_cannot_refill_a_newer_owners_claim",
        "comms_v4_assignment_fence::recovery::same_room_control_handoffs_refill_same_and_different_session_claims",
        "comms_v4_assignment_fence::recovery::a_move_during_token_mint_rolls_back_then_recovers_the_current_room",
        "comms_v4_assignment_fence::recovery::same_room_recovery_renews_expired_credentials_without_periodic_churn",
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
        "archipelago_ws_island_dedup::replacement_socket_has_no_predecessor_delivery_state_or_delayed_predecessor_updates",
        "archipelago_ws_island_dedup::an_expired_window_delivers_the_identical_assignment_again",
        "archipelago_hot_scenes::active_content_updates_are_visible_without_a_tile_cache",
        "archipelago_ws_island_dedup::a_later_authentication_completion_replaces_the_same_sessions_socket",
        "pulse_generation::current_view_retains_exact_predecessor_until_reseed_and_reclaims_absent_slots_at_capacity",
        "pulse_generation::mint_and_delivery_use_fresh_exact_source_permissions_after_cutover",
        "pulse_generation::complete_view_recovery::started_strict_discovery_recovers_all_unchanged_targets_after_restart_without_hints",
        "pulse_generation::room_authority::source_cutover_rejects_old_requests_and_inflight_old_lease_issuance",
        "pulse_generation::generation_is_exclusive_monotonic_and_does_not_persist_assignments",
        "pulse_generation::held_generation_connection_loss_revokes_local_capability_before_reuse",
        "pulse_generation::lost_generation_commit_ack_never_publishes_a_capability_and_fresh_acquisition_rotates",
        "pulse_generation::unregistered_sources_allocate_no_slots_and_complete_new_generation_reclaims_only_known_old_slots",
    ],
    ("retry_keeps_the_record_until_written", "test"): [
        "a_retried_deployment_keeps_its_record_until_its_write_commits",
    ],
    ("sockets_3", "test"): [
        "archipelago_socket_bounds::initial_http_read_ahead_preserves_partial_frame_and_ordinary_challenge",
        "archipelago_socket_bounds::repeated_and_unknown_wire_fields_reach_the_socket_statistics_boundary",
        "archipelago_socket_bounds::unknown_auth_field_does_not_replace_a_valid_legacy_signature",
        "archipelago_socket_bounds::sustained_excess_heartbeats_close_the_real_socket_with_1008",
        "archipelago_socket_bounds::contract_socket_auth_uses_configured_fresh_validator_and_admits_derived_session_once",
        "archipelago_socket_bounds::pending_contract_auth_is_cancelled_by_deadline_restart_close_and_invalid_stage_data",
        "archipelago_socket_bounds::clean_peer_close_echoes_exact_reason_and_ends_tcp_at_each_application_stage",
        "archipelago_socket_bounds::server_first_close_does_not_send_a_second_close_for_the_peer_reply",
        "archipelago_socket_bounds::verified_principal_overrides_claim_for_direct_and_delegated_eoa",
        "archipelago_socket_bounds::verified_principal_overrides_claim_for_direct_and_delegated_contract",
        "archipelago_socket_bounds::already_connected_observes_claim_without_authorizing_it",
        "archipelago_socket_bounds::claimed_deny_and_verified_deny_or_ban_fail_before_admission",
        "archipelago_socket_bounds::local_registration_follows_successful_completion_and_preserves_other_devices",
        "archipelago_socket_bounds::local_reconnect_replaces_only_the_verified_device_and_moves_it_newest",
        "archipelago_socket_bounds::another_sockets_nonce_cannot_redeem_or_discard_the_live_issuance",
        "archipelago_socket_bounds::verified_policy_waits_cancel_on_close_restart_and_deadline",
        "archipelago_socket_bounds::contract_fallback_accepts_verified_principal_through_configured_rpc",
        "archipelago_socket_bounds::every_fallback_rpc_phase_cancels_without_admission_or_a_following_request",
    ],
    ("catalyst_config", "lib"): [
        "worlds::tests::ban_sweep_interval_defaults_to_thirty_seconds",
        "worlds::tests::ban_sweep_interval_uses_numeric_prefixes_and_timer_delay_bounds",
        "worlds::tests::ban_sweep_interval_rejects_missing_numeric_prefix",
        "worlds::tests::island_dedup_uses_ecmascript_numeric_prefixes",
    ],
    ("dcl_auth", "lib"): [
        "validation_cache::tests::fresh_validation_bypasses_nested_caches_after_revocation_without_changing_cached_calls",
        "rpc_validator::tests::verification_selector_preserves_order_shortcuts_equality_and_fractional_time",
        "rpc_validator::tests::complete_latest_pair_precedes_lookup_and_complete_history_pair",
        "rpc_validator::tests::selector_errors_stop_before_historical_signature_and_ordinary_calls_stay_latest",
        "rpc_validator::tests::every_contract_link_uses_same_start_time_and_its_own_fresh_lookup",
        "rpc_validator::tests::fresh_fallback_bypasses_nested_success_cache_without_changing_ordinary_callers",
        "rpc_validator::tests::late_bad_link_wrong_payload_and_malformed_signature_never_accept_partial_history",
        "rpc_validator::tests::repeated_nan_candidate_rejects_the_pure_recursive_failure",
        "rpc_validator::tests::successful_cached_refinement_yields_and_can_be_dropped",
        "rpc_validator::tests::refinement_read_cancellation_drops_work_without_a_following_rpc",
        "rpc_validator::tests::controlled_rpc_workload_measures_latest_and_fallback_at_the_verification_envelope",
        "rpc_validator::tests::workload_transport_diagnostics_keep_io_causes_without_endpoint_data",
        "rpc_validator::tests::selector_degenerate_and_provider_number_cases_fail_closed_or_preserve_selection",
    ],
    ("sockets_2", "test"): [
        "archipelago_feed_stats::assignment_pressure_preserves_fifo_and_rejects_oversize",
        "archipelago_control_extensions_websocket::configured_legacy_heartbeat_reaches_real_pulse_clustering_over_nats",
        "archipelago_control_extensions_websocket::configured_authority_failure_keeps_authenticated_signaling_available",
        "archipelago_control_extensions_websocket::later_configured_authentication_completion_replaces_the_same_session_without_sql",
        "archipelago_control_extensions_websocket::control_heartbeats_publish_completion_ranked_v2_and_epoch_scoped_closes",
        "archipelago_control_extensions_websocket::legacy_heartbeat_authority_deadline_preserves_signaling_without_publishing_an_unverified_intent",
        "archipelago_control_extensions_websocket::contract_authentication_preserves_configured_owner_fences",
        "archipelago_control_extensions_websocket::fenced_completed_assignment_peer_close_echoes_and_preserves_selected_native_owner",
        "archipelago_control_extensions_websocket::configured_verified_principal_owns_sql_and_preserves_exact_release",
        "archipelago_control_extensions_websocket::configured_claim_and_principal_policy_denials_never_claim_sql",
        "archipelago_control_extensions_websocket::configured_distinct_sessions_keep_signaling_without_claiming_a_room",
        "archipelago_control_extensions_websocket::configured_close_during_blocked_room_sql_does_not_claim_from_authentication",
        "archipelago_control_extensions_websocket::historical_contract_authentication_keeps_verified_principal_and_configured_fences",
        "pulse_cluster_lookup::real_selection_retirement_exchange_requires_complete_absence_and_exact_source",
        "pulse_cluster_lookup::real_versioned_control_readers_preserve_single_class_service_and_refuse_unproved_mixture",
        "pulse_cluster_lookup::complete_lookup_cap_keeps_pending_recovery_and_refuses_one_byte_over",
        "pulse_cluster_lookup::real_versioned_control_ordering_expiry_and_reconnect_keep_exact_authority",
        "pulse_cluster_lookup::real_versioned_control_heads_share_one_wallet_capacity",
        "pulse_nats_live::cancelled_terminal_disconnect_is_not_replayed_after_real_broker_reconnect",
    ],
}
TEST_SCRIPT = [
    'durations="$root/tooling/catalyst-test-durations.tsv"',
    'inventory=',
    'targets=(--lib --bins)',
    'if [ "${1:-}" = "--write-inventory" ]; then',
    'inventory="$2"',
    'cargo test --locked "$@" --no-run --message-format=json-render-diagnostics | tee "${inventory:-/dev/null}" | python3 -c \'',
    'if artifact.get("executable") and artifact.get("profile", {}).get("test"):',
    'print(os.path.relpath(target["src_path"]), ",".join(target["kind"]), artifact["executable"], sep="\\t")',
    'python3 "$root/tooling/catalyst-test-targets.py" plan "$@" > "$logs/binaries"',
    'if [ "$planned" = false ]; then build_targets "$@" > "$logs/binaries"; fi',
    '[ -s "$logs/binaries" ] || { echo "catalyst-test: no test binaries found" >&2; exit 1; }',
    'shard="${CATALYST_TEST_SHARD:-1/1}"',
    'index="${shard%/*}" total="${shard#*/}"',
    '[[ "$shard" =~ ^[1-9][0-9]*/[1-9][0-9]*$ ]] && [ "$index" -le "$total" ] || { echo "catalyst-test: CATALYST_TEST_SHARD must be i/n with i from 1 to n" >&2; exit 1; }',
    'doc="${CATALYST_TEST_DOC_SHARD:-$index}"',
    '[[ "$doc" =~ ^[1-9][0-9]*$ ]] && [ "$doc" -le "$total" ] || { echo "catalyst-test: CATALYST_TEST_DOC_SHARD must name one shard from 1 to $total" >&2; exit 1; }',
    'same=$(cut -f1,2 "$logs/binaries" | LC_ALL=C sort | LC_ALL=C uniq -d)',
    '[ -z "$same" ] || { echo "catalyst-test: two test binaries have one source file and kind: $same" >&2; exit 1; }',
    'LC_ALL=C sort "$logs/binaries" | python3 -c \'',
    'raw_rows = [line.rstrip("\\n").split("\\t", 2) for line in sys.stdin]',
    'for part in range(1, count + 1):',
    'rows.append((row[0], row[1], f"{row[2]}\\tslice={part}/{count}", per, (row[0], row[1])))',
    'order = lambda shard: sorted(shard, key=lambda row: (time(row) is not None, -(time(row) or 0)))',
    'for number, row in enumerate(rows):',
    'if time(row) is None:',
    'shards[number % total].append(row)',
    'for row in sorted((row for row in rows if time(row) is not None), key=lambda row: (not socket(row), -time(row))):',
    'best = min((i for i in range(total) if taken[i] == min(taken)), key=lambda i: (cost(shards[i] + [row], i), i))',
    'shards[best].append(row)',
    'for row in order(shards[index - 1]):',
    'print(row[2])',
    '\' "$index" "$total" "$durations" > "$logs/shard"',
    '*) targets+=(--test "${target#test/}") ;;',
    'done < "$logs/shard"',
    'build_targets "$@" "${targets[@]}" > "$logs/artifacts"',
    'python3 "$root/tooling/catalyst-test-targets.py" resolve "$logs/shard" "$logs/binaries" "$logs/artifacts" > "$logs/executables"',
    'mv "$logs/executables" "$logs/shard"',
    'if [ -n "$inventory" ]; then exit 0; fi',
    'grep -E \'/sockets_[^/]*$\' "$logs/shard" > "$logs/sockets" || [ $? -eq 1 ]',
    'grep -v -E \'/sockets_[^/]*$\' "$logs/shard" > "$logs/others" || [ $? -eq 1 ]',
    'xargs -P "$1" -I{} "$root/tooling/catalyst-test-binary.sh" {} "$logs" "$group_threads" "$socket_threads"',
    'run "$jobs" < "$logs/others"',
    'run "$socket_jobs" < "$logs/sockets"',
    'if [ "$doc" -eq "$index" ]; then',
    'cargo test --locked "$@" --doc',
]
BINARY_SCRIPT = [
    'deadline="${CATALYST_TEST_BINARY_TIMEOUT:-900}"',
    "*[!0-9]*) echo \"catalyst-test: CATALYST_TEST_BINARY_TIMEOUT must be whole seconds, not '$deadline'\" >&2; exit 1 ;;",
    '"$binary" > "$log" 2>&1 &',
    'selected = sorted(names)[part - 1 :: total]',
    'os.execv(binary, [binary, "--exact", *selected])',
    """(nap=; trap 'kill "$nap" 2>/dev/null; exit 0' TERM; sleep "$deadline" & nap=$!; wait "$nap"; : > "$overdue"; kill -9 "$running" 2>/dev/null) >/dev/null 2>&1 &""",
    """trap '[ -z "$watchdog" ] || kill "$watchdog" 2>/dev/null; kill -9 "$running" 2>/dev/null; exit 130' INT TERM""",
    'wait "$running" || status=$?',
    'sed -n "s|^test result|$label|p" "$log"',
    'cat "$log"',
    'echo "$line" >> "$logs/failures"',
]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory_entries(output):
    entries = []
    for line in output.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([^\s]+): (test|benchmark)", line)
        require(match is not None, f"malformed libtest inventory: {line!r}")
        entries.append((match[1], match[2]))
    return entries


def inventory(output):
    names = [name for name, kind in inventory_entries(output) if kind == "test"]
    require(len(names) == len(set(names)), "duplicate libtest inventory")
    return Counter(names)


def verify(required, normal, ignored, label):
    require(required and len(required) == len(set(required)), f"{label}: empty/duplicate manifest")
    all_names, ignored_names = inventory(normal), inventory(ignored)
    for name in required:
        require(all_names[name] == 1, f"{label}: required test absent/renamed: {name}")
        require(ignored_names[name] == 0, f"{label}: required test ignored: {name}")
    print(f"{label}: {len(required)} mandatory tests present once, zero ignored", flush=True)


def validate_invocation(output, environ):
    # Deliberately a fixed contract, not a Makefile or shell parser. make -n sees
    # command-line/environment overrides exactly as the following real make does.
    require(output.strip() == BROAD, "catalyst-test must run the unfiltered locked workspace including catalyst; remove target/name/skip/ignored overrides")
    for variable in ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
        require(not environ.get(variable, "").strip(), f"unexpected {variable} override")


def validate_test_script(script, runner=None):
    # Pins the lines that keep the run complete: bash under set -e, the selected targets compiled,
    # every listed binary of the shard (all of them without CATALYST_TEST_SHARD) run
    # without arguments in both phases under the per-binary deadline, the doc-tests in one shard
    # (every shard without CATALYST_TEST_DOC_SHARD), and an early return for inventory builds.
    # Comment lines are inert.
    if runner is None:
        runner = (ROOT / "tooling/catalyst-test-binary.sh").read_text()
    runner_lines = [line.strip() for line in runner.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    found = [[index for index, line in enumerate(runner_lines) if line == pinned] for pinned in BINARY_SCRIPT]
    require(all(len(places) == 1 for places in found) and found == sorted(found),
            "catalyst-test-binary.sh must run its binary under the deadline, kill it when it passes one and report its log; update the guard's pinned lines with the script")
    require(script.splitlines()[:1] == ["#!/usr/bin/env bash"], "catalyst-test.sh must run under bash")
    lines = [line.strip() for line in script.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    require(lines[:1] == ["set -euo pipefail"], "catalyst-test.sh must stop at the first failing step")
    positions = [[index for index, line in enumerate(lines) if line == pinned] for pinned in TEST_SCRIPT]
    require(all(len(found) == 1 for found in positions) and positions == sorted(positions),
            "catalyst-test.sh must build the selected targets, run every assigned binary without arguments and run the designated doc-tests; update the guard's pinned lines with the script")
    require(not any(line.startswith("exit") for line in lines), "catalyst-test.sh must not exit before the doc-tests")


def catalyst_env(cwd):
    """The environment for a command in `cwd`: in catalyst's workspace it links the nix shell's V8 (flake.nix)."""
    archive = os.environ.get("CATALYST_RUSTY_V8_ARCHIVE")
    catalyst = ROOT / "services/catalyst"
    if not archive or not Path(cwd).resolve().is_relative_to(catalyst):
        return None
    return {**os.environ, "RUSTY_V8_ARCHIVE": archive}


def run(command, cwd=ROOT):
    result = subprocess.run(command, cwd=cwd, env=catalyst_env(cwd), text=True, stdout=subprocess.PIPE, check=True)
    return result.stdout


def compiled_targets(arguments, cwd, *, selected=None, kind=None):
    if selected and kind == "lib":
        arguments = [*arguments, "--lib"]
    output = run(["cargo", "test", "--locked", *arguments, "--no-run", "--message-format=json-render-diagnostics"], cwd)
    return artifact_targets(output, selected, kind=kind)


def artifact_targets(output, selected=None, *, kind=None):
    targets = {}
    for line in output.splitlines():
        message = json.loads(line)
        if message.get("reason") == "compiler-artifact" and message.get("executable") and message.get("profile", {}).get("test"):
            target = message["target"]
            if kind is not None and kind not in target["kind"]:
                continue
            name = target["name"]
            if selected is not None and name not in selected:
                continue
            require(name not in targets, f"duplicate executable target: {name}")
            targets[name] = message["executable"]
    return targets


def verify_external_result(name, output):
    require(output.splitlines().count(f"test {name} ... ok") == 1,
            f"provisioned test absent, skipped or unsuccessful: {name}")
    summaries = [line for line in output.splitlines() if line.startswith("test result:")]
    require(len(summaries) == 1 and re.fullmatch(
        r"test result: ok\. 1 passed; 0 failed; 0 ignored; (?:0 measured; )?\d+ filtered out; finished in .+", summaries[0]),
        f"provisioned test must execute exactly once with zero ignored/failed: {name}")


def external_inventory(executable, name):
    normal = inventory(run([executable, "--list", "--format", "terse"]))
    ignored = inventory(run([executable, "--list", "--ignored", "--format", "terse"]))
    require(normal[name] == 1 and ignored[name] == 1,
            f"provisioned ignored test absent/renamed or annotation changed: {name}")


def run_external(executable, name, *, show_output=False):
    external_inventory(executable, name)
    command = [executable, name, "--exact", "--ignored", "--test-threads=1", "--color", "never"]
    if show_output:
        command.append("--show-output")
    print("provisioned Archipelago test: " + " ".join(command), flush=True)
    try:
        result = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=210)
    except subprocess.TimeoutExpired as error:
        # Timeout output can be bytes even with text=True, including a partial
        # multibyte character when the process is killed.
        output = error.output
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        print(output or "", flush=True)
        raise
    print(result.stdout, flush=True)
    require(result.returncode == 0, f"provisioned test failed ({result.returncode}): {name}")
    verify_external_result(name, result.stdout)


def external_prerequisites(environ):
    binary = environ.get("PULSE_NATS_SERVER_BIN", "")
    require(bool(binary.strip()) and Path(binary).is_file() and os.access(binary, os.X_OK),
            "provisioned Archipelago tests require executable PULSE_NATS_SERVER_BIN")
    require(bool(environ.get("CATALYST_TEST_DATABASE_URL", "").strip()),
            "provisioned Archipelago tests require disposable CATALYST_TEST_DATABASE_URL")
    return binary


def external_shard(environ):
    # The provisioned tests take a fixed time and do not depend on the cut of the binaries, so one
    # shard of a run executes them. An empty value reads as unset, as in tooling/catalyst-test.sh.
    shard = environ.get("CATALYST_TEST_SHARD") or "1/1"
    chosen = environ.get(EXTERNAL_SHARD) or "1"
    # The same pattern and limit as the CATALYST_TEST_SHARD line of tooling/catalyst-test.sh, which
    # this guard pins as text: change both together.
    require(re.fullmatch(r"[1-9][0-9]*/[1-9][0-9]*", shard) is not None,
            "CATALYST_TEST_SHARD must be i/n with i from 1 to n")
    index, total = map(int, shard.split("/"))
    require(index <= total, "CATALYST_TEST_SHARD must be i/n with i from 1 to n")
    # A value outside 1 to n fails every shard, so no setting makes all shards skip the tests.
    require(re.fullmatch(r"[1-9][0-9]*", chosen) is not None and int(chosen) <= total,
            f"{EXTERNAL_SHARD} must name one shard from 1 to {total}")
    return index == int(chosen), f"{int(chosen)}/{total}"


def external_targets():
    return set(MANDATORY_ARCHIPELAGO) | {(target, kind) for target, kind, _ in EXTERNAL}


def check_external():
    binary = external_prerequisites(os.environ)
    execute, owner = external_shard(os.environ)
    version = subprocess.run([binary, "--version"], text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, check=True, timeout=10)
    print(version.stdout, flush=True)
    # Preserve the broad runner's feature graph; choose targets from this exact build.
    selected = external_targets()
    filters = ["--lib"]
    for name, kind in sorted(selected):
        if kind != "lib":
            filters.extend([f"--{kind}", name])
    output = run(["cargo", "test", "--locked", *SELECTION.split(), *filters, "--no-run",
                  "--message-format=json-render-diagnostics"], ROOT / "services/catalyst")
    targets = {kind: artifact_targets(output, {target for target, selected_kind in selected
                                              if selected_kind == kind}, kind=kind)
               for kind in {kind for _, kind in selected}}
    for (target, kind), names in MANDATORY_ARCHIPELAGO.items():
        require(target in targets[kind], f"missing provisioned {kind} target: {target}")
        # The broad runner executes these normally; guard their presence without a second run.
        check_executable(names, targets[kind][target], f"mandatory {target} corpus/transitions")
    for target, kind, name in EXTERNAL:
        require(target in targets[kind], f"missing provisioned {kind} target: {target}")
        if execute:
            run_external(targets[kind][target], name)
        else:
            # Every shard checks that the test is present and ignored by default.
            external_inventory(targets[kind][target], name)
            print(f"provisioned Archipelago test runs in shard {owner}: {name}", flush=True)


def verify_resolution(root=ROOT):
    vendor = (root / "library/vendor/rusty_enet").resolve()
    for workspace, relative in [("services/catalyst", "../../library/vendor/rusty_enet"),
                                ("rendering/bevy-explorer/source", "../../../library/vendor/rusty_enet")]:
        directory = root / workspace
        manifest = tomllib.loads((directory / "Cargo.toml").read_text())
        dependency = manifest["workspace"]["dependencies"]["rusty_enet"]
        require(dependency == {"path": relative, "version": "0.4.0"}, f"{workspace}: ENet must use the single pinned vendor path")
        require((directory / dependency["path"]).resolve() == vendor, f"{workspace}: ENet vendor path diverged")
        lock = tomllib.loads((directory / "Cargo.lock").read_text())
        entries = [entry for entry in lock["package"] if entry["name"] == "rusty_enet"]
        require(len(entries) == 1 and entries[0]["version"] == "0.4.0" and "source" not in entries[0] and "checksum" not in entries[0], f"{workspace}: ENet lock must resolve exactly one local 0.4.0")
    for consumer in ["services/catalyst/comms", "rendering/bevy-explorer/source/crates/comms"]:
        manifest = tomllib.loads((root / consumer / "Cargo.toml").read_text())
        dependencies = manifest["dependencies"] if consumer.startswith("services/") else manifest["target"]['cfg(not(target_arch = "wasm32"))']["dependencies"]
        require(dependencies.get("rusty_enet") == {"workspace": True}, f"{consumer}: ENet must inherit the shared workspace dependency")
    # Basis Universal: the Explorer pins it for its textures, and dcl-satellite-tiles, which both workspaces link, names
    # the same copy. The tiles crate inherits nothing, so the Explorer builds it from library/ alone.
    manifest = lambda relative: tomllib.loads((root / relative / "Cargo.toml").read_text())
    tiles = manifest("library/dcl-satellite-tiles")
    require(tiles["dependencies"].get("basisu") == {"path": "../vendor/basisu", "version": "=0.1.0"},
            "library/dcl-satellite-tiles: basisu must use the single pinned vendor path")
    engine = manifest("rendering/bevy-explorer/source")["workspace"]["dependencies"]
    require(engine.get("basisu") == {"path": "../../../library/vendor/basisu", "version": "=0.1.0"},
            "rendering/bevy-explorer/source: basisu must use the single pinned vendor path")
    require(manifest("rendering/bevy-explorer/source/crates/image_processing")["dependencies"].get("basisu") == {"workspace": True},
            "image_processing: basisu must inherit the shared workspace dependency")
    for workspace, relative, consumer in [
            ("services/catalyst", "../../library/dcl-satellite-tiles", "services/catalyst/explore"),
            ("rendering/bevy-explorer/source", "../../../library/dcl-satellite-tiles",
             "rendering/bevy-explorer/source/crates/image_processing")]:
        require(manifest(workspace)["workspace"]["dependencies"].get("dcl-satellite-tiles") == {"path": relative},
                f"{workspace}: dcl-satellite-tiles must use the library crate")
        require(manifest(consumer)["dependencies"].get("dcl-satellite-tiles") == {"workspace": True},
                f"{consumer}: dcl-satellite-tiles must inherit the shared workspace dependency")
        lock = tomllib.loads((root / workspace / "Cargo.lock").read_text())
        for name in ("basisu", "dcl-satellite-tiles"):
            entries = [entry for entry in lock["package"] if entry["name"] == name]
            require(len(entries) == 1 and "source" not in entries[0] and "checksum" not in entries[0],
                    f"{workspace}: the {name} lock must resolve exactly one local crate")
            require(name != "basisu" or entries[0]["version"] == "0.1.0", f"{workspace}: the basisu lock must be 0.1.0")


def verify_targets(required, targets):
    for target, names in required.items():
        require(target in targets, f"missing required target: {target}")
        check_executable(names, targets[target], target)


def check_executable(required, executable, label, required_ignored=()):
    normal = run([executable, "--list", "--format", "terse"])
    ignored = run([executable, "--list", "--ignored", "--format", "terse"])
    verify(required, normal, ignored, label)
    for name in required_ignored:
        require(inventory(normal)[name] == 1 and inventory(ignored)[name] == 1, f"{label}: provisioned external test must remain ignored by default: {name}")


def check_auth_stress():
    targets = compiled_targets(SELECTION.split(), ROOT / "services/catalyst",
                               selected={"dcl_auth"}, kind="lib")
    require("dcl_auth" in targets, "auth stress library target missing")
    run_external(targets["dcl_auth"], AUTH_STRESS, show_output=True)


def regression_targets(required):
    if os.environ.get("CATALYST_TEST_SHARD", "1/1") == "1/1":
        return compiled_targets(SELECTION.split(), ROOT / "services/catalyst", selected=required, kind="test")
    names = set(required) | {name for name, kind in external_targets() if kind == "test"}
    with tempfile.TemporaryDirectory() as temporary:
        inventory = Path(temporary) / "artifacts.jsonl"
        subprocess.run([str(ROOT / "tooling/catalyst-test.sh"), "--write-inventory", str(inventory),
                        *sorted(names), "--", *SELECTION.split()], check=True)
        return artifact_targets(inventory.read_text(), required, kind="test")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bevy-artifacts", type=Path)
    parser.add_argument("--archipelago-external", action="store_true")
    parser.add_argument("--auth-stress", action="store_true")
    args = parser.parse_args()
    require(sum([bool(args.bevy_artifacts), args.archipelago_external, args.auth_stress]) <= 1,
            "select only one regression mode")
    if args.auth_stress:
        check_auth_stress()
        return
    if args.archipelago_external:
        check_external()
        return
    manifest = json.loads((ROOT / "tooling/dev-regressions.json").read_text())
    verify_resolution()
    if args.bevy_artifacts:
        targets = artifact_targets(args.bevy_artifacts.read_text(encoding="utf-8-sig"), {"comms"})
        require("comms" in targets, "native Bevy comms lib target missing")
        verify_targets(manifest["bevy"], targets)
        return
    validate_test_script((ROOT / "tooling/catalyst-test.sh").read_text())
    validate_invocation(run(["make", "--no-print-directory", "-n", "catalyst-test"]), os.environ)
    required = manifest["catalyst"]
    if os.name != "nt":
        for target, names in manifest["unix"].items():
            required[target] += names
    # Match the runtime selection so Cargo reuses the same feature graph and binaries.
    targets = regression_targets(required)
    verify_targets(required, targets)
    vendor_targets = compiled_targets(["--manifest-path", "library/vendor/rusty_enet/Cargo.toml", "--lib"], ROOT)
    require("rusty_enet" in vendor_targets, "missing vendor lib target")
    check_executable(manifest["vendor"], vendor_targets["rusty_enet"], "vendored ENet deterministic suite", manifest["vendor_ignored"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        sys.exit(f"mandatory regression guard: {error}")
