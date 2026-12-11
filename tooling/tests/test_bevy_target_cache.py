"""The Explorer's native Cargo cache: keyed by what Cargo's fingerprints depend on, with the workspace crates in it."""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('bevy_target_cache', ROOT / 'tooling/bevy-target-cache.py')
cache = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cache)

ENV = {'RUNNER_OS': 'Linux', 'RUNNER_ARCH': 'X64', 'CC': '/opt/hostedtoolcache/llvm-21.1.8/bin/clang',
       'CXX': '/opt/hostedtoolcache/llvm-21.1.8/bin/clang++', 'CEF_PATH': '/opt/cef',
       'LD_LIBRARY_PATH': '/opt/cef', 'PATH': os.environ['PATH']}
RUSTC = 'rustc 1.99.1 (abcdef012 2026-10-01)\nhost: x86_64-unknown-linux-gnu\n'


class KeyTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / 'rendering/bevy-explorer/source'
        self.git('init', '-q')
        self.git('config', 'maintenance.auto', 'false')
        self.git('config', 'gc.auto', '0')
        for name, text in {'rendering/bevy-explorer/vendor/bevy_dui/src/lib.rs': 'pub fn layout() {}\n',
                           'library/vendor/rusty_enet/src/lib.rs': 'pub fn host() {}\n',
                           'library/vendor/basisu/src/lib.rs': 'pub fn transcode() {}\n',
                           'library/dcl-satellite-tiles/src/lib.rs': 'pub fn tile_jpeg() {}\n',
                           'rendering/bevy-explorer/scene-runtime/scene_rewrite/src/lib.rs': 'pub fn rewrite() {}\n',
                           'rendering/bevy-explorer/source/Cargo.lock': 'version = 4\n',
                           'rendering/bevy-explorer/source/Cargo.toml': '[workspace]\nmembers = ["crates/*"]\n',
                           'rendering/bevy-explorer/source/.cargo/config.toml': '[env]\nRUST_BACKTRACE = "1"\n',
                           '.cargo/config.toml': '[env]\nDCL_ONE_ROOT = { value = "", relative = true }\n',
                           'rendering/bevy-explorer/source/crates/common/Cargo.toml': '[package]\nname = "common"\n',
                           'rendering/bevy-explorer/source/src/lib.rs': 'fn main() {}\n',
                           'library/explorer-core/features/shop/commerceWire.json': '{}',
                           'library/explorer-core/lib/trustedRealmCases.json': '[]',
                           'library/protocol/proto/decentraland/common/vectors.proto': 'syntax = "proto3";\n'}.items():
            self.write(name, text)
        self.commit()
        manifests = [self.source / 'Cargo.toml', self.source / 'crates/common/Cargo.toml']
        for target, value in (('workspace', manifests), ('rustc', RUSTC)):
            patcher = patch.object(cache, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def git(self, *args):
        return subprocess.check_output(['git', '-c', 'user.name=CI', '-c', 'user.email=ci@example.invalid', '-c', 'commit.gpgsign=false', *args],
                                       cwd=self.root, text=True).strip()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')

    def key(self, lane='test', env=ENV):
        return cache.key(lane, env, self.root, self.source)

    def test_key_names_lane_platform_compiler_tools_sources_and_members(self):
        exact, fallbacks = self.key()
        self.assertRegex(exact, r'^bevy-native-v1-test-Linux-X64-[0-9a-f]{16}-[0-9a-f]{16}-[0-9a-f]{16}-[0-9a-f]{16}$')
        self.assertEqual(fallbacks, [exact[:-17], exact[:-33], exact[:-50]])
        self.assertNotEqual(self.key('clippy')[0], exact)
        self.assertNotEqual(self.key(env={**ENV, 'RUNNER_OS': 'macOS', 'RUNNER_ARCH': 'ARM64'})[0], exact)

    def test_the_scheduled_cleanup_bounds_the_caches_of_this_key(self):
        # The cleanup keeps the newest cache of each prefix on a ref; the prefix ends with the platform.
        cleanup = (ROOT / '.github/workflows/closed-pr-cache.yml').read_text()
        family = re.search(r"r'\|\^(bevy-native-[^']+)'", cleanup).group(1)
        workflow = (ROOT / '.github/workflows/bevy-explorer-ci.yml').read_text()
        lanes = re.findall(r'bevy-target-cache\.py" key --lane ([a-z0-9-]+)\n', workflow)
        self.assertTrue(lanes)
        self.assertEqual(len(lanes), workflow.count('bevy-target-cache.py" key'))
        # Every lane runs on Linux; only the test lane also runs on Windows and macOS.
        keys = [(lane, 'Linux', 'X64') for lane in lanes] + [('test', 'macOS', 'ARM64'), ('test', 'Windows', 'X64')]
        for lane, system, arch in keys:
            with self.subTest(lane=lane, system=system):
                exact = self.key(lane, {**ENV, 'RUNNER_OS': system, 'RUNNER_ARCH': arch})[0]
                match = re.match(family, exact)
                self.assertEqual(match and match.group(0), exact[:-67])

    def test_the_tool_environment_changes_the_tools_digest_only(self):
        exact, fallbacks = self.key()
        moved, moved_fallbacks = self.key(env={**ENV, 'CC': '/opt/hostedtoolcache/llvm-22.1.0/bin/clang'})
        self.assertNotEqual(moved, exact)
        self.assertEqual(moved[-16:], exact[-16:])
        self.assertEqual(moved[-33:], exact[-33:])
        self.assertNotEqual(moved_fallbacks[0], fallbacks[0])
        self.assertNotEqual(moved_fallbacks[1], fallbacks[1])
        self.assertEqual(moved_fallbacks[2], fallbacks[2])
        self.assertEqual(self.key(env={**ENV, 'LD_LIBRARY_PATH': '/elsewhere', 'PATH': '/opt/bin'})[0], exact)

    def test_cargo_inputs_and_vendored_trees_change_the_sources_digest_only(self):
        exact, fallbacks = self.key()
        for name, text in (('rendering/bevy-explorer/source/Cargo.lock', 'version = 4\n[[package]]\nname = "cc"\n'),
                           ('rendering/bevy-explorer/source/crates/common/Cargo.toml', '[package]\nname = "common"\nversion = "0.2.0"\n'),
                           ('rendering/bevy-explorer/source/.cargo/config.toml', '[env]\nRUST_BACKTRACE = "full"\n'),
                           ('.cargo/config.toml', '[build]\nrustflags = ["-Cdebuginfo=0"]\n'),
                           ('rendering/bevy-explorer/vendor/bevy_dui/src/lib.rs', 'pub fn layout() { }\n'),
                           ('library/vendor/rusty_enet/src/lib.rs', 'pub fn host() { }\n'),
                           ('library/vendor/basisu/src/lib.rs', 'pub fn transcode() { }\n'),
                           ('library/dcl-satellite-tiles/src/lib.rs', 'pub fn tile_jpeg() { }\n'),
                           ('rendering/bevy-explorer/scene-runtime/scene_rewrite/src/lib.rs', 'pub fn rewrite() { }\n')):
            with self.subTest(name=name):
                self.write(name, text)
                self.commit()
                changed, changed_fallbacks = self.key()
                self.assertNotEqual(changed, exact)
                self.assertNotEqual(changed_fallbacks[0], fallbacks[0])
                self.assertEqual(changed_fallbacks[1:], fallbacks[1:])
                exact, fallbacks = changed, changed_fallbacks

    def test_workspace_sources_and_protocol_definitions_change_the_members_digest_only(self):
        # The entry holds the workspace crates: main saves one for each state of what they compile from,
        # and a pull request finds the newest of them under the unchanged first fallback.
        exact, fallbacks = self.key()
        for name, text in (('rendering/bevy-explorer/source/src/lib.rs', 'fn main() { }\n'),
                           ('library/protocol/proto/decentraland/common/vectors.proto', 'syntax = "proto3";\npackage common;\n'),
                           ('library/explorer-core/features/shop/commerceWire.json', '{"events":{}}'),
                           ('library/explorer-core/lib/trustedRealmCases.json', '[{}]')):
            with self.subTest(name=name):
                self.write(name, text)
                self.commit()
                changed, changed_fallbacks = self.key()
                self.assertNotEqual(changed, exact)
                self.assertEqual(changed[:-16], exact[:-16])
                self.assertEqual(changed_fallbacks, fallbacks)
                exact = changed

    def test_a_file_outside_the_cargo_inputs_changes_no_key(self):
        exact = self.key()[0]
        self.write('docs/development.md', 'notes\n')
        self.commit()
        self.assertEqual(self.key()[0], exact)

    def test_a_compiler_change_shares_no_fallback(self):
        exact, fallbacks = self.key()
        with patch.object(cache, 'rustc', return_value='rustc 1.100.0 (123456789 2026-11-20)\n'):
            bumped, bumped_fallbacks = self.key()
        self.assertNotEqual(bumped, exact)
        self.assertFalse(set(bumped_fallbacks) & set(fallbacks))

    def test_the_key_command_writes_github_output_in_its_multiline_form(self):
        exact, fallbacks = self.key()
        output = self.root / 'output'
        with patch('sys.argv', ['bevy-target-cache.py', 'key', '--lane', 'test']), \
                patch.dict(os.environ, {**ENV, 'GITHUB_OUTPUT': str(output)}, clear=True), \
                patch.object(cache, 'ROOT', self.root), patch.object(cache, 'SOURCE', self.source), \
                patch('sys.stdout', new_callable=io.StringIO) as stdout:
            cache.main()
        self.assertEqual(output.read_text(), f'key={exact}\ndependencies={fallbacks[0]}\nrestore-keys<<KEYS\n'
                                             f'{fallbacks[0]}\n{fallbacks[1]}\n{fallbacks[2]}\nKEYS\n')
        self.assertTrue(exact.startswith(fallbacks[0] + '-'))
        self.assertIn(exact, stdout.getvalue())


class PruneTest(unittest.TestCase):
    KEPT = ('release/deps/libbevy_ecs-1a.rlib', 'release/deps/libbevy_ecs-1a.rmeta', 'release/deps/bevy_ecs-1a.d',
            'release/deps/libbasisu-2b.rlib', 'release/deps/liblibsqlite3_sys-3c.rlib',
            'release/build/openssl-sys-4d/output', 'release/build/openssl-sys-4d/out/lib/libssl.a',
            'release/build/basisu-2b/output', 'release/.fingerprint/bevy_ecs-1a/lib-bevy_ecs',
            'release/.fingerprint/openssl-sys-4d/run-build-script-build-script-build', 'release/.fingerprint/bevy-mtimes.json',
            'ci-test/deps/libbevy_app-5e.rlib', 'ci-test/.fingerprint/bevy_app-5e/lib-bevy_app',
            'x86_64-unknown-linux-gnu/release/deps/libcc-6f.rlib', 'x86_64-unknown-linux-gnu/release/.fingerprint/cc-6f/lib-cc',
            'release/gn_out/obj/librusty_v8.a', 'release/gn_out/obj/librusty_v8.sum',
            'x86_64-pc-windows-msvc/release/gn_out/obj/rusty_v8.lib', 'x86_64-pc-windows-msvc/release/deps/libv8-5f.rlib',
            'CACHEDIR.TAG', '.rustc_info.json')
    # The workspace crates' artifacts, build script outputs and fingerprints stay: a later run reuses them.
    WORKSPACE = ('release/deps/libwebgpu_build-7a.rlib', 'release/deps/webgpu_build-7a.d', 'release/deps/benchmark-8b',
                 'release/deps/benchmark-8b.exe', 'release/deps/benchmark-8b.pdb', 'release/deps/libharness_util-9c.rmeta',
                 'release/build/decentra-bevy-7a/output', 'release/build/decentra-bevy-7a/build_script_build-7a',
                 'release/.fingerprint/decentra-bevy-7a/lib-webgpu_build', 'release/.fingerprint/benchmark-8b/bin-benchmark',
                 'ci-test/deps/webgpu_build-7b', 'ci-test/.fingerprint/decentra-bevy-7b/test-lib-webgpu_build',
                 'x86_64-unknown-linux-gnu/release/deps/libdcl_scene_wasm-0d.rlib')
    PRUNED = ('release/incremental/webgpu_build-xyz/s-abc.lock', 'release/examples/demo-1', 'release/avatar_render',
              'release/.cargo-lock', 'ci-test/webgpu_build', 'x86_64-unknown-linux-gnu/release/dcl_scene_wasm.wasm',
              'cargo-timings/cargo-timing.html', 'native-test-artifacts.jsonl', 'sccache-stats.json', 'tmp/scratch')
    # The Cargo home is the runner's own: the prune removes nothing in it, saved path or not.
    HOME_KEPT = ('registry/index/index.crates.io-1cd66030c949c28d/config.json',
                 'registry/cache/index.crates.io-1cd66030c949c28d/cc-1.2.57.crate', 'git/db/livekit-abc/HEAD', 'bin/export-cef-dir',
                 'registry/src/index.crates.io-1cd66030c949c28d/cc-1.2.57/src/lib.rs',
                 'git/checkouts/livekit-abc/def/Cargo.toml', '.package-cache', '.package-cache-mutate', 'credentials.toml')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Resolved, as the prune command resolves its target: the macOS temporary directory is behind a link.
        root = Path(temporary.name).resolve()
        self.target = root / 'target'
        self.home = root / 'cargo-home'
        for name in self.KEPT + self.WORKSPACE + self.PRUNED:
            self.write(self.target / name)
        for name in self.HOME_KEPT:
            self.write(self.home / name)

    def write(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('x')

    def assert_pruned(self):
        for name in self.KEPT + self.WORKSPACE:
            self.assertTrue((self.target / name).exists(), name)
        for name in self.PRUNED:
            self.assertFalse((self.target / name).exists(), name)
        for name in self.HOME_KEPT:
            self.assertTrue((self.home / name).exists(), name)
        for directory in ('release/incremental', 'release/examples', 'tmp', 'cargo-timings'):
            self.assertFalse((self.target / directory).exists(), directory)

    def test_prune_keeps_every_crates_artifacts_and_the_cargo_home_and_drops_final_binaries_and_reports(self):
        removed = []
        cache.prune_target(self.target, removed)
        self.assert_pruned()
        for name in self.PRUNED:
            path = (self.target / name).resolve()
            self.assertTrue(any(path == gone or gone in path.parents for gone in removed), name)
        for name in self.KEPT + self.WORKSPACE + tuple(f'../cargo-home/{name}' for name in self.HOME_KEPT):
            path = (self.target / name).resolve()
            self.assertFalse(any(path == gone or gone in path.parents for gone in removed), name)

    def test_the_prune_command_reports_what_it_removed(self):
        with patch('sys.argv', ['bevy-target-cache.py', 'prune', str(self.target)]), \
                patch.dict(os.environ, {'CARGO_HOME': str(self.home)}), \
                patch('sys.stdout', new_callable=io.StringIO) as stdout:
            cache.main()
        self.assert_pruned()
        self.assertRegex(stdout.getvalue(), r'^::warning::no Cargo message in \S+ names a unit: every build generation stays '
                                            r'in the cache\n\d+ entries pruned; \d+ MB left in \S+\n$')

    def test_the_size_does_not_follow_a_link_and_skips_what_it_cannot_read(self):
        # A build script of a git dependency leaves a link to the crate's checkout in its output.
        outside = self.target.parent / 'checkout'
        (outside / 'src').mkdir(parents=True)
        (outside / 'src/lib.rs').write_bytes(b'x' * 4096)
        out = self.target / 'release/build/webrtc-sys-5a/out/cxxbridge/crate'
        out.mkdir(parents=True)
        os.symlink(outside, out / 'webrtc-sys', target_is_directory=True)
        os.symlink(self.target / 'missing', self.target / 'dangling')
        measured = cache.size(self.target)
        self.assertLess(measured, 4096)
        scandir = os.scandir

        def refuse(path):  # On Windows a listing at the link failed with WinError 5.
            if Path(path) == out:
                raise PermissionError(13, 'Access is denied')
            return scandir(path)
        with patch.object(cache.os, 'scandir', side_effect=refuse):
            self.assertEqual(cache.size(self.target), measured)
        with patch.object(cache.os, 'lstat', side_effect=PermissionError(13, 'Access is denied')):
            self.assertEqual(cache.size(self.target), 0)
        self.assertEqual(cache.size(self.target / 'absent'), 0)


def unit(prefix):
    return prefix * 8


class GenerationTest(unittest.TestCase):
    """A dependency change leaves the old build of every unit it reaches; the prune keeps only the units Cargo named."""
    LIVE, STALE = unit('a1'), unit('b2')
    KEPT = (f'release/deps/libbevy_ecs-{LIVE}.rlib', f'release/deps/libbevy_ecs-{LIVE}.rmeta',
            f'release/deps/bevy_ecs-{LIVE}.d', f'release/deps/bevy_ecs-{LIVE}.bevy_ecs.abc123-cgu.0.rcgu.o',
            f'release/.fingerprint/bevy_ecs-{LIVE}/lib-bevy_ecs',
            f'release/build/openssl-sys-{unit("c3")}/build-script-build',
            f'release/.fingerprint/openssl-sys-{unit("c3")}/build-script-build-script-build',
            f'release/build/openssl-sys-{unit("d4")}/out/lib/libssl.a', f'release/build/openssl-sys-{unit("d4")}/output',
            f'release/.fingerprint/openssl-sys-{unit("d4")}/run-build-script-build-script-build',
            f'release/.fingerprint/decentra-bevy-{unit("a6")}/bin-decentra-bevy',
            f'release/.fingerprint/headless-{unit("a8")}/bin-headless',
            'release/deps/libwebgpu_build.rlib', 'release/deps/libwebgpu_build.so',
            f'release/.fingerprint/decentra-bevy-{unit("f0")}/lib-webgpu_build',
            'release/deps/benchmark.exe', f'release/.fingerprint/benchmark-{unit("0f")}/bin-benchmark',
            'release/.fingerprint/bevy-mtimes.json',
            f'release/deps/sidecar-{unit("aa")}', f'release/deps/sidecar-{unit("ab")}',
            f'fork-tests/debug/deps/libbevy_image-{unit("ac")}.rlib',
            f'wasm32-unknown-unknown/debug/deps/dcl_wasm-{unit("ad")}.wasm')
    STALE_ENTRIES = (f'release/deps/libbevy_ecs-{STALE}.rlib', f'release/deps/libbevy_ecs-{STALE}.rmeta',
                     f'release/deps/bevy_ecs-{STALE}.d', f'release/.fingerprint/bevy_ecs-{STALE}/lib-bevy_ecs',
                     f'release/build/openssl-sys-{unit("e5")}/output',
                     f'release/.fingerprint/openssl-sys-{unit("e5")}/run-build-script-build-script-build',
                     f'release/deps/decentra_bevy-{unit("b7")}', f'release/.fingerprint/decentra-bevy-{unit("b7")}/bin-decentra-bevy',
                     f'release/deps/headless-{unit("b9")}',
                     f'fork-tests/debug/deps/libbevy_image-{unit("bc")}.rlib',
                     f'wasm32-unknown-unknown/debug/deps/dcl_wasm-{unit("bd")}.wasm')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.target = Path(temporary.name).resolve() / 'target'
        for name in self.KEPT + self.STALE_ENTRIES:
            self.write(name, 'x')
        # Cargo links a built binary into the profile on Linux and copies it on macOS.
        self.write('release/decentra-bevy', 'engine')
        os.link(self.target / 'release/decentra-bevy', self.target / f'release/deps/decentra_bevy-{unit("a6")}')
        self.write('release/headless', 'headless')
        self.write(f'release/deps/headless-{unit("a8")}', 'headless')
        self.write(f'release/deps/headless-{unit("b9")}', 'headless, older')
        self.write('release/sidecar', 'no deps file holds these bytes')
        artifact = self.artifact
        self.messages = [artifact(f'release/deps/libbevy_ecs-{self.LIVE}.rlib', f'release/deps/libbevy_ecs-{self.LIVE}.rmeta'),
                         artifact(f'release/build/openssl-sys-{unit("c3")}/build-script-build'),
                         {'reason': 'build-script-executed', 'out_dir': str(self.target / f'release/build/openssl-sys-{unit("d4")}/out')},
                         artifact('release/decentra-bevy', executable='release/decentra-bevy'),
                         artifact('release/headless', executable='release/headless'),
                         artifact('release/sidecar', executable='release/sidecar'),
                         artifact('release/libwebgpu_build.so', 'release/libwebgpu_build.rlib'),
                         artifact('release/benchmark.exe', executable='release/benchmark.exe'),
                         artifact(f'fork-tests/debug/deps/libbevy_image-{unit("ac")}.rlib'),
                         artifact(f'wasm32-unknown-unknown/debug/deps/dcl_wasm-{unit("ad")}.wasm'),
                         {'reason': 'compiler-message', 'message': {'rendered': 'warning: unused'}},
                         {'reason': 'build-finished', 'success': True}]

    def write(self, name, text):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def artifact(self, *names, executable=None):
        return {'reason': 'compiler-artifact', 'fresh': True, 'filenames': [str(self.target / name) for name in names],
                'executable': executable and str(self.target / executable)}

    def prune(self, lines):
        self.write('cargo-messages/native-tests.jsonl', ''.join(f'{line}\n' for line in lines))
        with patch('sys.argv', ['bevy-target-cache.py', 'prune', str(self.target)]), \
                patch('sys.stdout', new_callable=io.StringIO) as stdout:
            cache.main()
        return stdout.getvalue()

    def test_the_prune_keeps_the_units_cargo_named_and_removes_the_other_generations(self):
        output = self.prune(['test result: ok. 3 passed', *map(json.dumps, self.messages)])
        for name in self.KEPT:
            self.assertTrue((self.target / name).exists(), name)
        for name in self.STALE_ENTRIES:
            self.assertFalse((self.target / name).exists(), name)
        self.assertFalse((self.target / 'cargo-messages').exists())
        self.assertRegex(output, r'^\d+ live units; 11 entries of stale generations removed \(\d+ MB\)\n'
                                 r'\d+ entries pruned; \d+ MB left in \S+\n$')

    def test_an_msvc_executable_keeps_no_hash_so_only_its_live_test_harness_stays(self):
        live, stale = unit('c1'), unit('c2')
        kept = ('ci-test/deps/dcl_deno_ipc.exe', f'ci-test/deps/dcl_deno_ipc-{live}.exe', f'ci-test/deps/dcl_deno_ipc-{live}.pdb',
                f'ci-test/.fingerprint/dcl_deno_ipc-{live}/test-bin-dcl_deno_ipc',
                f'ci-test/.fingerprint/dcl_deno_ipc-{unit("ce")}/bin-dcl_deno_ipc')
        gone = (f'ci-test/deps/dcl_deno_ipc-{stale}.exe', f'ci-test/deps/dcl_deno_ipc-{stale}.pdb',
                f'ci-test/.fingerprint/dcl_deno_ipc-{stale}/test-bin-dcl_deno_ipc')
        for name in kept + gone:
            self.write(name, 'harness')
        self.write('ci-test/deps/dcl_deno_ipc.exe', 'sidecar')
        os.link(self.target / 'ci-test/deps/dcl_deno_ipc.exe', self.target / 'ci-test/dcl_deno_ipc.exe')
        self.prune(map(json.dumps, [*self.messages,
                                    self.artifact('ci-test/dcl_deno_ipc.exe', executable='ci-test/dcl_deno_ipc.exe'),
                                    self.artifact(f'ci-test/deps/dcl_deno_ipc-{live}.exe', f'ci-test/deps/dcl_deno_ipc-{live}.pdb',
                                                  executable=f'ci-test/deps/dcl_deno_ipc-{live}.exe')]))
        for name in kept:
            self.assertTrue((self.target / name).exists(), name)
        for name in gone:
            self.assertFalse((self.target / name).exists(), name)

    def test_a_binary_keeps_its_linked_unit_over_an_equal_copy_and_every_candidate_when_unsure(self):
        linked, equal, copy, other, gone, also_gone = (unit(p) for p in ('d1', 'd2', 'd3', 'd4', 'd5', 'd6'))
        self.write(f'release/deps/app-{equal}', 'app')
        self.write('release/app', 'app')
        os.link(self.target / 'release/app', self.target / f'release/deps/app-{linked}')
        for name in (f'release/deps/tool-{copy}', f'release/deps/tool-{other}', 'release/tool'):
            self.write(name, 'tool')
        for name in (f'release/deps/gone-{gone}', f'release/deps/gone-{also_gone}'):
            self.write(name, 'gone')
        self.prune(map(json.dumps, [*self.messages, *(self.artifact(f'release/{name}', executable=f'release/{name}')
                                                       for name in ('app', 'tool', 'gone'))]))
        self.assertTrue((self.target / f'release/deps/app-{linked}').exists())
        self.assertFalse((self.target / f'release/deps/app-{equal}').exists())
        for name in (f'tool-{copy}', f'tool-{other}', f'gone-{gone}', f'gone-{also_gone}'):
            self.assertTrue((self.target / 'release/deps' / name).exists(), name)

    def test_an_uplifted_library_keeps_its_linked_unit(self):
        live, stale = unit('e1'), unit('e2')
        for name, text in ((f'release/deps/libpm-{live}.so', 'pm'), (f'release/deps/libpm-{stale}.so', 'pm, older'),
                           (f'release/.fingerprint/pm-{live}/lib-pm', 'x'), (f'release/.fingerprint/pm-{stale}/lib-pm', 'x')):
            self.write(name, text)
        os.link(self.target / f'release/deps/libpm-{live}.so', self.target / 'release/libpm.so')
        self.prune(map(json.dumps, [*self.messages, self.artifact('release/libpm.so')]))
        for name in (f'release/deps/libpm-{live}.so', f'release/.fingerprint/pm-{live}/lib-pm'):
            self.assertTrue((self.target / name).exists(), name)
        for name in (f'release/deps/libpm-{stale}.so', f'release/.fingerprint/pm-{stale}/lib-pm'):
            self.assertFalse((self.target / name).exists(), name)

    def test_without_a_message_that_names_a_unit_every_generation_stays(self):
        for lines in ([], ['not json'], [json.dumps({'reason': 'build-finished', 'success': True})]):
            with self.subTest(lines=lines):
                output = self.prune(lines)
                self.assertTrue(output.startswith('::warning::no Cargo message in '), output)
                for name in self.KEPT + self.STALE_ENTRIES:
                    self.assertTrue((self.target / name).exists(), name)

    def test_the_prune_follows_no_link_out_of_the_target(self):
        outside = self.target.parent / 'elsewhere'
        kept = (outside / f'profile/deps/libbevy_ecs-{self.STALE}.rlib', outside / f'profile/.fingerprint/bevy_ecs-{self.STALE}/lib',
                outside / f'deps/libbevy_ecs-{self.STALE}.rmeta')
        for path in kept:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x')
        os.symlink(outside / 'profile', self.target / 'linked', target_is_directory=True)
        self.write('linked-deps/.fingerprint/bevy-mtimes.json', '{}')
        os.symlink(outside / 'deps', self.target / 'linked-deps/deps', target_is_directory=True)
        self.prune(map(json.dumps, self.messages))
        for path in kept:
            self.assertTrue(path.exists(), path)

    def test_an_entry_that_cannot_be_removed_stays_and_is_reported(self):
        stale = self.target / f'release/deps/libbevy_ecs-{self.STALE}.rlib'
        remove = cache.remove

        def refuse(path, removed):
            if path == stale:
                raise PermissionError(13, 'Access is denied')
            remove(path, removed)
        self.write('cargo-messages/native-tests.jsonl', ''.join(f'{json.dumps(m)}\n' for m in self.messages))
        live = cache.live_units(self.target)
        with patch.object(cache, 'remove', side_effect=refuse):
            _, failed = cache.prune_generations(self.target, live, [])
        self.assertTrue(stale.exists())
        self.assertEqual(len(failed), 1)
        self.assertIn('Access is denied', failed[0])
        self.assertFalse((self.target / f'release/deps/libbevy_ecs-{self.STALE}.rmeta').exists())


class V8GuardTest(unittest.TestCase):
    """A restore that is not exact may bring v8's fresh build script records without the gn_out library they link."""
    URL = 'https://github.com/denoland/rusty_v8/releases/download/v{0}/librusty_v8_release_x86_64-unknown-linux-gnu.a.gz'
    RUN, SCRIPT, LIB = unit('a1'), unit('b2'), unit('c3')
    BYSTANDERS = ('build/v8.fslock', f'.fingerprint/deno_v8-{unit("d4")}/lib-deno_v8',
                  f'.fingerprint/serde_v8-{unit("e5")}/lib-serde_v8', f'deps/libv8-{unit("c3")}.rlib')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.target = Path(temporary.name).resolve() / 'target'

    def write(self, name, text='x'):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def v8(self, profile='release', host=None, library='librusty_v8.a', checksum=True, version='150.4.0', search=None,
           directive='cargo:'):
        """The layout v8's build script and Cargo leave; with --target the script's compile records go to the host profile."""
        url = self.URL.format(version)
        if version == '150.4.0':
            line, sum_text = f'static lib URL: {url}', url
        else:
            line, sum_text = f'static lib URLs: ["{url}"]', f'url {url}\narchive-sha256 0abc\nsha256 1def\n'
        search = self.target / profile / 'gn_out/obj' if search is None else search
        output = f'{line}\n' + (f'{directive}rustc-link-search={search}\n' if search else '') + f'{directive}rustc-link-lib=static=rusty_v8\n'
        self.write(f'{profile}/build/v8-{self.RUN}/output', output)
        self.write(f'{profile}/.fingerprint/v8-{self.RUN}/run-build-script-build-script-build')
        self.write(f'{profile}/.fingerprint/v8-{self.LIB}/lib-v8')
        self.write(f'{host or profile}/build/v8-{self.SCRIPT}/build-script-build')
        self.write(f'{host or profile}/.fingerprint/v8-{self.SCRIPT}/build-script-build-script-build')
        if library:
            self.write(f'{profile}/gn_out/obj/{library}')
        if checksum:
            self.write(f'{profile}/gn_out/obj/{Path(library or "librusty_v8.a").with_suffix(".sum")}', sum_text)
        for name in self.BYSTANDERS:
            self.write(f'{profile}/{name}')

    def records(self, profile='release'):
        return sorted((self.target / profile / 'build').glob('v8-*')) + sorted((self.target / profile / '.fingerprint').glob('v8-*'))

    def assert_kept(self, *profiles):
        lines = cache.guard_v8(self.target)
        self.assertCountEqual(lines, [f'{self.target / profile}: v8 library present, records kept' for profile in profiles])
        for profile in profiles:
            self.assertTrue((self.target / profile / 'gn_out/obj').is_dir(), profile)
            self.assertTrue(self.records(profile), profile)

    def assert_cleared(self, reason, profile='release'):
        lines = cache.guard_v8(self.target)
        self.assertEqual(len(lines), 1)
        self.assertIn(f': {reason}; removed gn_out and the v8 script, run and library records', lines[0])
        self.assertEqual(self.records(profile), [])
        self.assertFalse((self.target / profile / 'gn_out').exists())
        for name in self.BYSTANDERS:
            self.assertTrue((self.target / profile / name).exists(), name)

    def test_a_full_miss_restores_no_target_and_the_guard_does_nothing(self):
        self.assertEqual(cache.guard_v8(self.target), [])
        with patch('sys.argv', ['bevy-target-cache.py', 'v8-guard', str(self.target)]), \
                patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(cache.main(), 0)
        self.assertEqual(stdout.getvalue(), f'no v8 build script output in {self.target}\n')

    def test_the_library_its_outputs_link_keeps_the_records_whatever_the_v8_version_or_checksum(self):
        self.v8()
        self.v8(profile='ci-test', version='152.2.0')
        self.v8(profile='x86_64-pc-windows-msvc/release', library='rusty_v8.lib', checksum=False)
        self.assert_kept('ci-test', 'release', 'x86_64-pc-windows-msvc/release')

    def test_the_cargo_double_colon_directive_links_the_library_too(self):
        self.v8(version='152.2.0', directive='cargo::')
        self.assert_kept('release')

    def test_a_cross_build_judges_the_target_profile_and_leaves_the_host_compile_records(self):
        self.v8(profile='x86_64-unknown-linux-gnu/release', host='release')
        self.assert_kept('x86_64-unknown-linux-gnu/release')
        (self.target / 'x86_64-unknown-linux-gnu/release/gn_out/obj/librusty_v8.a').unlink()
        self.assert_cleared('no library in gn_out', 'x86_64-unknown-linux-gnu/release')
        self.assertEqual([path.name for path in self.records()], [f'v8-{self.SCRIPT}', f'v8-{self.SCRIPT}'])

    def test_a_profile_without_gn_out_loses_its_records(self):
        self.v8(library=None, checksum=False)
        self.assert_cleared('no library in gn_out')

    def test_a_checksum_without_its_library_goes_with_the_records(self):
        # v8's build script skips the download while the checksum matches, library or not.
        self.v8(library=None)
        self.assert_cleared('no library in gn_out')

    def test_an_output_linking_from_another_directory_loses_the_records(self):
        self.v8(search=self.target.parent / 'moved/target/release/gn_out/obj')
        self.assert_cleared('the build script output links from another directory')

    def test_an_output_without_a_link_search_path_loses_the_records(self):
        self.v8(search='')
        self.assert_cleared('no link search path in the build script output')

    def test_a_record_that_cannot_be_removed_warns_instead_of_failing(self):
        self.v8(library=None)
        with patch.object(cache, 'remove', side_effect=PermissionError(13, 'Access is denied')), \
                patch('sys.argv', ['bevy-target-cache.py', 'v8-guard', str(self.target)]), \
                patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(cache.main(), 0)
        self.assertRegex(stdout.getvalue(), r'^::warning::could not repair the v8 build records in \S+: .*Access is denied\n$')

    def test_a_gn_out_that_cannot_be_removed_leaves_no_fresh_record(self):
        self.v8(search=self.target.parent / 'moved/target/release/gn_out/obj')
        remove = cache.remove

        def refuse_gn_out(path, removed):
            if path.name == 'gn_out':
                raise PermissionError(13, 'Access is denied')
            remove(path, removed)
        with patch.object(cache, 'remove', side_effect=refuse_gn_out):
            lines = cache.guard_v8(self.target)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('::warning::could not repair the v8 build records in '), lines)
        self.assertEqual(self.records(), [])

    def test_a_linked_build_or_fingerprint_folder_is_not_walked(self):
        outside = self.target.parent / 'outside'
        (outside / f'v8-{self.LIB}').mkdir(parents=True)
        (outside / f'v8-{self.LIB}/lib-v8').write_text('x')
        self.v8(library=None)
        shutil.rmtree(self.target / 'release/.fingerprint')
        os.symlink(outside, self.target / 'release/.fingerprint', target_is_directory=True)
        cache.guard_v8(self.target)
        self.assertTrue((outside / f'v8-{self.LIB}/lib-v8').exists())
        self.assertFalse(list((self.target / 'release/build').glob('v8-*')))
        self.v8(profile='ci-test', library=None)
        linked = self.target.parent / 'ci-test-build'
        shutil.move(str(self.target / 'ci-test/build'), str(linked))
        os.symlink(linked, self.target / 'ci-test/build', target_is_directory=True)
        cache.guard_v8(self.target)
        self.assertEqual(len(list(linked.glob('v8-*'))), 2)

    def test_a_profile_without_a_v8_build_script_output_is_left_alone(self):
        self.write('release/deps/libbevy_ecs-0123456789abcdef.rlib')
        self.write('release/.fingerprint/bevy_ecs-0123456789abcdef/lib-bevy_ecs')
        self.write('release/build/v8.fslock')
        self.write(f'release/build/v8-{self.SCRIPT}/build-script-build')
        self.assertEqual(cache.guard_v8(self.target), [])
        self.assertTrue((self.target / 'release/build/v8.fslock').exists())
        self.assertTrue((self.target / f'release/build/v8-{self.SCRIPT}').exists())


if __name__ == '__main__':
    unittest.main()
