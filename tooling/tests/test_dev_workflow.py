"""Development CI keeps platform coverage and reusable, isolated build snapshots."""
from pathlib import Path
import fnmatch
import json
import os
import re
import runpy
import subprocess
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tooling.tests.cache_cleanup_fixture import cache_cleanup_api


WORKFLOW = Path(__file__).parents[2] / '.github/workflows/development.yml'
CLEANUP = WORKFLOW.with_name('closed-pr-cache.yml')
CREATOR_HUB = WORKFLOW.with_name('creator-hub-ci.yml')


def jobs():
    source = WORKFLOW.read_text().split('jobs:\n', 1)[1]
    return dict(re.findall(r'(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)', source))


def runner_jobs(path):
    """Each job of a workflow: its text, the variables its runner reads, whether it is privileged."""
    text = path.read_text()
    shared = re.search(r"(?ms)^permissions:(.*?)(?=^[\w']|\Z)", text)
    body = re.search(r"(?ms)^jobs:\n(.*?)(?=^[\w']|\Z)", text)[1]
    found = {}
    for job in re.split(r'(?m)^(?=  [\w-]+:\s*(?:#.*)?\n)', body):
        runners = re.findall(r'(?ms)^    runs-on:(.*?)(?=^    \S|\Z)', job)
        if any('matrix.' in runner for runner in runners):
            runners += re.findall(r'(?ms)^    strategy:(.*?)(?=^    \S|\Z)', job)
        own = re.search(r'(?ms)^    permissions:(.*?)(?=^    \S|\Z)', job) or shared
        privileged = (own is None or re.search(r':\s*write\b|write-all', own[1])
                      or re.search(r'(?m)^    environment:', job)
                      or re.search(r'secrets\.(?!GITHUB_TOKEN\b)\w', job))
        names = [name for runner in runners for name in re.findall(r'\bvars\W*(\w*)', runner)]
        found[job.split(':', 1)[0].strip()] = (job, names, bool(privileged))
    return found


class DevelopmentWorkflowTest(unittest.TestCase):
    def test_no_privileged_job_takes_its_runner_from_a_variable(self):
        # The RUNNER_* variables can name a fork's own runners. A job with a write permission, an
        # environment or a secret names its hosted label instead, so its token and its secrets
        # stay off those runners. A job with no permissions block counts as privileged: its
        # token is the repository default or its caller's. The GPU scenarios job is the one
        # exception, on its own switch. The jobs on the variables still supply what privileged
        # jobs publish: docs/development.md, "CI runners", states what their runners must be.
        found, unset = set(), set()
        for path in sorted(WORKFLOW.parent.glob('*.y*ml')):
            # A called workflow names each secret it reads, so the secret check finds it.
            self.assertNotIn('secrets: inherit', path.read_text())
            for name, (job, names, privileged) in runner_jobs(path).items():
                if names and privileged:
                    found.add(f'{path.name}:{name}')
                # A job on a variable names the hosted label as the fallback of each variable.
                for runner in re.findall(r'(?ms)^    runs-on:(.*?)(?=^    \S|\Z)', job):
                    if len(re.findall(r'\bvars\.RUNNER_\w+', runner)) != len(re.findall(r"\bvars\.RUNNER_\w+ \|\| '[\w.-]+'", runner)):
                        unset.add(f'{path.name}:{name}')
        self.assertEqual(found, {'bevy-explorer-e2e.yml:scenarios'})
        self.assertEqual(unset, set())

    def test_smoke_snapshot_preserves_all_active_library_variants(self):
        prune = runpy.run_path(str(WORKFLOW.parents[2] / "tooling/catalyst-smoke-cache.py"))["prune"]
        with tempfile.TemporaryDirectory() as temporary:
            deps = Path(temporary)
            stems = ["libcrate-" + str(index) * 16 for index in range(3)]
            for stem in stems:
                for suffix in (".rlib", ".rmeta"):
                    (deps / (stem + suffix)).write_bytes(b"data")
            other = deps / ("libother-" + "3" * 16 + ".rlib")
            other.touch()
            def message(stem):
                return json.dumps({"reason": "compiler-artifact", "filenames": [str(deps / (stem + ".rlib"))]})
            receipts = "\n".join(message(stem) for stem in stems[:2])
            self.assertEqual(prune(deps, receipts), 8)
            self.assertEqual(prune(deps, receipts), 0)
            self.assertEqual({path.name for path in deps.iterdir()},
                             {stem + suffix for stem in stems[:2] for suffix in (".rlib", ".rmeta")} | {other.name})
            with self.assertRaises(ValueError):
                prune(deps, "")

    def test_smoke_prunes_verified_binary_and_dynamic_library_variants(self):
        prune = runpy.run_path(str(WORKFLOW.parents[2] / "tooling/catalyst-smoke-cache.py"))["prune"]
        with tempfile.TemporaryDirectory() as temporary:
            deps = Path(temporary) / 'deps'
            deps.mkdir()
            app = deps.parent / 'catalyst'
            app.write_bytes(b'current')
            current = deps / ('catalyst-' + 'a' * 16)
            old = deps / ('catalyst-' + 'b' * 16)
            old.write_bytes(b'old')
            other = deps / ('other-' + 'b' * 16)
            other.touch()
            libraries = []
            for suffix in ('.so', '.dylib'):
                active = deps / ('libmacro-' + 'a' * 16 + suffix)
                stale = deps / ('libmacro-' + 'b' * 16 + suffix)
                active.touch()
                libraries.append(str(active))
                stale.write_bytes(b'old')
            library_receipts = json.dumps({'reason': 'compiler-artifact', 'filenames': libraries})
            os.link(app, current)
            # The smoke profile disables debug info, so this receipt lists only the executable.
            bin_receipt = json.dumps({'reason': 'compiler-artifact', 'target': {'kind': ['bin']},
                                      'filenames': [str(app)], 'executable': str(app)})
            receipts = library_receipts + '\n' + bin_receipt
            self.assertEqual(prune(deps, receipts), 9)
            self.assertTrue(all(Path(lib).exists() for lib in libraries))
            self.assertFalse(old.exists())
            self.assertTrue(current.samefile(app))
            self.assertTrue(other.exists())
            self.assertEqual(prune(deps, receipts), 0)

    def test_smoke_reports_when_hashed_binaries_are_kept(self):
        prune = runpy.run_path(str(WORKFLOW.parents[2] / "tooling/catalyst-smoke-cache.py"))["prune"]
        for reported in (False, True):
            with self.subTest(app_reported=reported), tempfile.TemporaryDirectory() as temporary:
                deps = Path(temporary) / 'deps'
                deps.mkdir()
                app = deps.parent / 'catalyst'
                app.write_bytes(b'current')
                candidate = deps / ('catalyst-' + 'a' * 16)
                lib = deps / ('libcrate-' + 'a' * 16 + '.rlib')
                lib.touch()
                stale = deps / ('libcrate-' + 'b' * 16 + '.rlib')
                stale.write_bytes(b'old')
                filenames = [str(lib)]
                if reported:
                    filenames.append(str(app))
                    candidate.write_bytes(b'unmatched')
                else:
                    os.link(app, candidate)
                receipt = json.dumps({'reason': 'compiler-artifact', 'filenames': filenames})
                # Keeping the binaries does not stop the superseded library from being pruned.
                with patch('builtins.print') as diagnostic:
                    self.assertEqual(prune(deps, receipt), 3)
                    diagnostic.assert_called_once()
                    self.assertIn('Kept all 1 hashed Catalyst', diagnostic.call_args.args[0])
                self.assertTrue(candidate.exists())
                self.assertTrue(lib.exists())
                self.assertFalse(stale.exists())

    def test_smoke_prunes_a_dangling_library_symlink(self):
        prune = runpy.run_path(str(WORKFLOW.parents[2] / "tooling/catalyst-smoke-cache.py"))["prune"]
        with tempfile.TemporaryDirectory() as temporary:
            deps = Path(temporary)
            active = deps / ('libcrate-' + 'a' * 16 + '.so')
            active.touch()
            obsolete = deps / ('libcrate-' + 'b' * 16 + '.so')
            obsolete.symlink_to('missing-library')
            link_size = obsolete.lstat().st_size
            receipt = json.dumps({'reason': 'compiler-artifact', 'filenames': [str(active)]})
            self.assertEqual(prune(deps, receipt), link_size)
            self.assertFalse(obsolete.is_symlink())
            self.assertTrue(active.exists())

    def test_smoke_counts_only_the_last_unlinked_name(self):
        prune = runpy.run_path(str(WORKFLOW.parents[2] / "tooling/catalyst-smoke-cache.py"))["prune"]
        with tempfile.TemporaryDirectory() as temporary:
            deps = Path(temporary) / 'deps'
            deps.mkdir()
            active, obsolete, linked = [deps / ('libcrate-' + c * 16 + '.rlib') for c in 'abc']
            active.touch()
            obsolete.write_bytes(b'old')
            os.link(obsolete, obsolete.with_suffix('.rmeta'))
            linked.write_bytes(b'shared')
            survivor = deps.parent / 'retained'
            os.link(linked, survivor)
            receipt = json.dumps({'reason': 'compiler-artifact', 'filenames': [str(active)]})
            self.assertEqual(prune(deps, receipt), 3)
            self.assertEqual(set(deps.iterdir()), {active})
            self.assertEqual(survivor.read_bytes(), b'shared')

    def test_smoke_recognizes_copied_binaries_by_contents(self):
        prune = runpy.run_path(str(WORKFLOW.parents[2] / "tooling/catalyst-smoke-cache.py"))["prune"]
        with tempfile.TemporaryDirectory() as temporary:
            deps = Path(temporary) / 'deps'
            deps.mkdir()
            app = deps.parent / 'catalyst'
            app.write_bytes(b'current')
            first, second, stale = [deps / ('catalyst-' + c * 16) for c in 'abc']
            for copy in (first, second):
                copy.write_bytes(app.read_bytes())
            stale.write_bytes(b'expired')
            stamp = app.stat().st_mtime_ns
            os.utime(stale, ns=(stamp, stamp))
            lib = deps / ('libcrate-' + 'a' * 16 + '.rlib')
            lib.touch()
            receipts = json.dumps({'reason': 'compiler-artifact', 'filenames': [str(lib), str(app)]})
            self.assertEqual(prune(deps, receipts), 7)
            self.assertEqual(set(deps.iterdir()), {first, second, lib})

    def test_smoke_snapshots_are_saved_only_from_passing_main_pushes(self):
        def allowed(event, ref, platform, passed=True, hit=False):
            save = re.search(r'(?ms)^      - name: Save successful[^\n]*\n(.*?)(?=^      - |\Z)',
                             jobs()['smoke']).group(1)
            expression = re.search(r'^        if: (.+)$', save, re.M).group(1)
            expression = expression.replace('&&', 'and').replace('||', 'or')
            expression = expression.replace('steps.rust-cache.outputs.cache-hit', 'cache_hit')
            github = SimpleNamespace(event_name=event, ref=ref, repository='decentraland/dcl-one')
            return eval(expression, {'__builtins__': {}}, {
                'github': github, 'runner': SimpleNamespace(os=platform),
                'success': lambda: passed, 'cache_hit': 'true' if hit else 'false',
            })

        for platform in ('Linux', 'macOS'):
            with self.subTest(platform=platform):
                self.assertTrue(allowed('push', 'refs/heads/main', platform))
                self.assertFalse(allowed('push', 'refs/heads/feature', platform))
                self.assertFalse(allowed('workflow_dispatch', 'refs/heads/main', platform))
                self.assertFalse(allowed('push', 'refs/heads/main', platform, passed=False))
                self.assertFalse(allowed('push', 'refs/heads/main', platform, hit=True))
                self.assertFalse(allowed('pull_request', 'refs/pull/150/merge', platform))

    def test_closed_pr_cleanup_deletes_only_exact_merge_ref_from_every_page(self):
        source = CLEANUP.read_text()
        self.assertIn('pull_request:\n    types: [closed]', source)
        self.assertIn('permissions: {}', source)
        self.assertNotIn('checkout', source.split('steps:', 1)[1].replace('checks out', ''))
        self.assertNotIn('uses:', source)
        script = textwrap.dedent(source.split("python3 - <<'PY'\n", 1)[1].rsplit('\n          PY', 1)[0])
        self.assertNotIn('${{', script)
        pages = [{'actions_caches': [
            {'id': 1, 'ref': 'refs/heads/main'},
            {'id': 2, 'ref': 'refs/pull/151/merge'},
            {'id': 3, 'ref': 'refs/pull/150/merge'},
        ]}, {'actions_caches': [
            {'id': 4, 'ref': 'refs/pull/150/head'},
            {'id': 5, 'ref': 'refs/pull/150/merge'},
            {'id': 'unsafe', 'ref': 'refs/pull/150/merge'},
        ]}]
        with patch.dict(os.environ, {'PR_NUMBER': '150', 'GITHUB_REPOSITORY': 'decentraland/dcl-one',
                                     'GITHUB_EVENT_NAME': 'pull_request'}), \
                patch('subprocess.run', side_effect=cache_cleanup_api(pages)) as cli, patch('builtins.print'):
            exec(compile(script, str(CLEANUP), 'exec'), {})
            request = next(call.args[0] for call in cli.call_args_list if '--paginate' in call.args[0])
            self.assertIn('ref=refs/pull/150/merge', request)
            self.assertIn('--paginate', request)
            self.assertEqual([call.args[0][-1] for call in cli.call_args_list if 'DELETE' in call.args[0]], [
                'repos/decentraland/dcl-one/actions/caches/3',
                'repos/decentraland/dcl-one/actions/caches/5',
            ])
            for number in ('', '0', '-1', '../main', '150; echo unsafe'):
                with self.subTest(number=number), patch.dict(os.environ, {'PR_NUMBER': number}):
                    cli.reset_mock()
                    with self.assertRaises(ValueError):
                        exec(compile(script, str(CLEANUP), 'exec'), {})
                    cli.assert_not_called()

    def test_scheduled_sweep_catches_late_uploads_and_bounds_dev_and_rust_caches(self):
        source = CLEANUP.read_text()
        self.assertIn("cron: '17 * * * *'", source)
        script = textwrap.dedent(source.split("python3 - <<'PY'\n", 1)[1].rsplit('\n          PY', 1)[0])
        prefix = 'foundation-dev-v2-smoke-decentraland/dcl-one-Linux-X64-'
        deps = 'v0-rust-dev-tests-'
        bevy = 'v0-rust-bevy-explorer-native-ci-test-test-Linux-x64-'

        def native(lane, generation):
            return f'bevy-native-v1-{lane}-Linux-X64-' + '-'.join(['0' * 16] * 3 + [generation * 16])
        caches = [
            {'id': 1, 'ref': 'refs/heads/main', 'key': prefix + 'old'},
            {'id': 2, 'ref': 'refs/heads/main', 'key': prefix + 'new'},
            {'id': 3, 'ref': 'refs/heads/main', 'key': 'images-v2-main-exact'},
            {'id': 4, 'ref': 'refs/pull/10/merge', 'key': prefix + 'late'},
            {'id': 5, 'ref': 'refs/pull/10/merge', 'key': 'images-v2-pr-10-late'},
            {'id': 6, 'ref': 'refs/pull/11/merge', 'key': prefix + 'old'},
            {'id': 7, 'ref': 'refs/pull/11/merge', 'key': prefix + 'new'},
            {'id': 8, 'ref': 'refs/pull/11/merge', 'key': 'images-v2-pr-11-exact'},
            {'id': 9, 'ref': 'refs/pull/10/head', 'key': prefix + 'ignored'},
            {'id': 10, 'ref': 'refs/heads/other', 'key': prefix + 'ignored'},
            {'id': 11, 'ref': 'refs/heads/main', 'key': 'bevy-cache'},
            {'id': 12, 'ref': 'refs/heads/main', 'key': deps + '0' * 64 + '-Linux-x64-previous-flake'},
            {'id': 13, 'ref': 'refs/heads/main', 'key': deps + 'f' * 64 + '-Linux-x64-new'},
            {'id': 14, 'ref': 'refs/heads/main', 'key': deps + 'f' * 64 + '-Darwin-arm64-only'},
            {'id': 15, 'ref': 'refs/heads/main', 'key': bevy + 'old'},
            {'id': 16, 'ref': 'refs/heads/main', 'key': bevy + 'new'},
            {'id': 17, 'ref': 'refs/pull/11/merge', 'key': bevy + 'old'},
            {'id': 18, 'ref': 'refs/pull/11/merge', 'key': bevy + 'new'},
            {'id': 19, 'ref': 'refs/heads/main', 'key': 'v0-rust-e2e-scene-cli-scene-cli-Windows_NT-x64-only'},
            {'id': 20, 'ref': 'refs/heads/main', 'key': 'bevy-web-unopt-v1-main-' + 'a' * 64 + '-' + '1' * 64},
            {'id': 21, 'ref': 'refs/heads/main', 'key': 'bevy-web-unopt-v1-main-' + 'b' * 64 + '-' + '2' * 64},
            {'id': 22, 'ref': 'refs/pull/11/merge', 'key': 'bevy-web-unopt-v1-pr-' + 'a' * 64},
            {'id': 23, 'ref': 'refs/pull/11/merge', 'key': 'bevy-web-unopt-v1-pr-' + 'c' * 64},
            {'id': 24, 'ref': 'refs/pull/10/merge', 'key': 'bevy-web-unopt-v1-pr-' + 'a' * 64},
            # A hyphenated lane is one family per ref, apart from the other lanes of the same platform.
            {'id': 25, 'ref': 'refs/heads/main', 'key': native('relay-wake', '1')},
            {'id': 26, 'ref': 'refs/heads/main', 'key': native('relay-wake', '2')},
            {'id': 27, 'ref': 'refs/heads/main', 'key': native('relay-wake', '3')},
            {'id': 28, 'ref': 'refs/heads/main', 'key': native('test', '1')},
            {'id': 29, 'ref': 'refs/heads/main', 'key': native('test', '2')},
            {'id': 30, 'ref': 'refs/pull/11/merge', 'key': native('relay-wake', '1')},
            {'id': 31, 'ref': 'refs/pull/11/merge', 'key': native('relay-wake', '2')},
            # The optimised web target keeps its newest generation per ref, by creation time and
            # not by id. The patch bases and the image bundles share its prefix without being
            # generations of it: only a key that is the prefix and a digest belongs to the family.
            {'id': 32, 'ref': 'refs/heads/main', 'key': 'bevy-explorer-web-' + 'a' * 64,
             'created_at': '2026-01-02T00:00:00Z'},
            {'id': 33, 'ref': 'refs/heads/main', 'key': 'bevy-explorer-web-' + 'b' * 64,
             'created_at': '2026-01-01T00:00:00Z'},
            {'id': 34, 'ref': 'refs/heads/main', 'key': 'bevy-explorer-patch-bases-' + 'a' * 64},
            {'id': 35, 'ref': 'refs/heads/main', 'key': 'bevy-explorer-web-image-linux-arm64-' + 'c' * 40,
             'created_at': '2026-01-03T00:00:00Z'},
            # The v2 key is a family of its own: its newest generation stays beside v1's newest.
            {'id': 36, 'ref': 'refs/heads/main', 'key': 'bevy-explorer-web-v2-' + 'd' * 64,
             'created_at': '2026-01-04T00:00:00Z'},
            {'id': 37, 'ref': 'refs/heads/main', 'key': 'bevy-explorer-web-v2-' + 'e' * 64,
             'created_at': '2026-01-03T00:00:00Z'},
        ]
        with patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'schedule', 'PR_NUMBER': '',
                                     'GITHUB_REPOSITORY': 'decentraland/dcl-one'}), \
                patch('subprocess.run', side_effect=cache_cleanup_api([{'actions_caches': caches}], {'10': 'MERGED'})) as cli, patch('builtins.print'):
            exec(compile(script, str(CLEANUP), 'exec'), {})
        self.assertEqual([call.args[0][-1] for call in cli.call_args_list if 'DELETE' in call.args[0]], [
            'repos/decentraland/dcl-one/actions/caches/1',
            'repos/decentraland/dcl-one/actions/caches/4',
            'repos/decentraland/dcl-one/actions/caches/5',
            'repos/decentraland/dcl-one/actions/caches/6',
            'repos/decentraland/dcl-one/actions/caches/12',
            'repos/decentraland/dcl-one/actions/caches/15',
            'repos/decentraland/dcl-one/actions/caches/17',
            'repos/decentraland/dcl-one/actions/caches/20',
            'repos/decentraland/dcl-one/actions/caches/22',
            'repos/decentraland/dcl-one/actions/caches/24',
            'repos/decentraland/dcl-one/actions/caches/25',
            'repos/decentraland/dcl-one/actions/caches/26',
            'repos/decentraland/dcl-one/actions/caches/28',
            'repos/decentraland/dcl-one/actions/caches/30',
            'repos/decentraland/dcl-one/actions/caches/33',
            'repos/decentraland/dcl-one/actions/caches/37',
        ])
        self.assertEqual(sum('graphql' in call.args[0] for call in cli.call_args_list), 1)

    def test_source_key_tracks_embedded_inputs_but_not_unrelated_commits(self):
        command = re.search(r'^          source=(.*)$', jobs()['smoke'], re.M).group(1)
        inputs = ('services/catalyst/worlds/src/storage/export.rs',
                  'library/protocol/proto/message.proto', 'schemas/20_worlds.sql',
                  'apps/dcl-scene-cli/src/vendor/node_modules.zip', '.cargo/config.toml')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)

            def commit():
                git('add', '.')
                git('-c', 'user.name=CI test', '-c', 'user.email=ci@example.invalid',
                    '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')

            def fingerprint():
                result = subprocess.run(['bash', '-eo', 'pipefail', '-c',
                                         'source=' + command + '\nprintf "%s" "$source"'],
                                        cwd=root, check=True, capture_output=True, text=True)
                return result.stdout

            git('init', '-q')
            for name in (*inputs, 'docs/unrelated.md'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('original')
            commit()
            previous = fingerprint()
            (root / 'docs/unrelated.md').write_text('changed')
            commit()
            self.assertEqual(previous, fingerprint())
            for name in inputs:
                with self.subTest(name=name):
                    (root / name).write_text('changed')
                    commit()
                    current = fingerprint()
                    self.assertNotEqual(previous, current)
                    previous = current

    def test_creator_hub_workflows_track_shared_ui_sources(self):
        ci = CREATOR_HUB.read_text()
        push_patterns = re.findall(r"^      - '([^']+)'$", ci, re.M)
        selection = json.loads((WORKFLOW.parents[2] / 'apps/creator-hub/e2e-selection.json').read_text())['creator-hub']

        def selected(path):
            return any(fnmatch.fnmatch(path, pattern) for pattern in selection)

        roots = ['assets', 'components', 'foundations', 'hooks', 'apps/shop', 'apps/sites']
        files = ['index.ts', 'css-modules.d.ts', 'text-styles.ts', 'content.helpers.ts', 'link.helpers.ts', 'package.json']
        shared_filter = {f'library/ui/{root}/**' for root in roots} | {f'library/ui/{file}' for file in files}

        def ui_paths(paths):
            return {path for path in paths if path.startswith('library/ui/')}

        renderer_filter = shared_filter | {'library/ui/apps/creatorHub.ts'}
        self.assertEqual(ui_paths(push_patterns), renderer_filter)
        for path in ['library/ui/apps/creatorHub.ts', 'library/ui/index.ts', 'library/ui/components/Button/Button.tsx',
                     'library/ui/components/Modal/ModalPortalContext.ts', 'library/ui/foundations/foundations.css',
                     'library/ui/apps/sites/assets/video_landing.webm', 'library/ui/package.json',
                     'library/ui/css-modules.d.ts']:
            with self.subTest(path=path):
                self.assertTrue(any(fnmatch.fnmatch(path, pattern) for pattern in push_patterns))
                self.assertTrue(selected(path))
        for unrelated in ['docs/ui-components.md', 'library/ui/gallery/README.md',
                          'library/ui/apps/creatorHub.test.ts', 'library/ui/pnpm-lock.yaml']:
            self.assertFalse(selected(unrelated), unrelated)

        for workflow in ['build', 'e2e']:
            source = CREATOR_HUB.with_name(f'creator-hub-{workflow}.yml').read_text()
            cached = re.findall(r"'(library/ui/[^',]+)'", source)
            self.assertEqual(set(cached), renderer_filter if workflow == 'build' else shared_filter, workflow)
            for shared_config in ['tsconfig.one-ui.json', 'pnpm-workspace.yaml']:
                self.assertIn(f"'apps/creator-hub/{shared_config}'", source)
        atoms = 'apps/creator-hub/packages/creator-hub/renderer/src/atoms'
        self.assertIn(f"'{atoms}/**'", CREATOR_HUB.with_name('creator-hub-e2e.yml').read_text())
        for workflow in ['inspector', 'desktop']:
            source = CREATOR_HUB.with_name(f'creator-hub-{workflow}.yml').read_text()
            version_paths = re.search(r'change_path: "([^"]+)"', source)[1].split()
            imported = {'library/ui/components/Tooltip', 'library/ui/package.json'}
            if workflow == 'inspector':
                imported |= {'library/ui/foundations'}
            if workflow == 'desktop':
                imported |= {'library/ui/apps/creatorHub.ts', 'library/ui/components/ParcelAtlas'}
            self.assertEqual(ui_paths(version_paths), imported, workflow)
            if workflow == 'inspector':
                self.assertIn(atoms, version_paths)
                note_paths = re.search(r"paths: '([^']+)'", source)[1].split(',')
                sections = re.search(r"section_names: '([^']+)'", source)[1].split(',')
                self.assertEqual(set(version_paths), set(note_paths))
                self.assertEqual(len(note_paths), len(sections))

    def test_creator_hub_desktop_builds_need_the_label_on_pull_requests(self):
        source = CREATOR_HUB.read_text().split('jobs:\n', 1)[1]
        found = dict(re.findall(r'(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)', source))
        label = "contains(github.event.pull_request.labels.*.name, 'ci:desktop')"
        linux = "contains(github.event.pull_request.labels.*.name, 'ci:linux')"
        # main always builds, in its own job; a skipped build is not a failure for the required check.
        self.assertIn("    if: github.event_name != 'pull_request'\n", found['creator-hub'])
        self.assertIn(f"    if: ${{{{ !cancelled() && needs.inspector-pr.result == 'success' "
                      f"&& github.event_name == 'pull_request' && ({label} || {linux}) }}}}\n",
                      found['creator-hub-pr'])
        # ci:desktop builds macOS, Windows and Linux, ci:linux builds Linux alone; main builds all three.
        self.assertIn('      macos-windows: true\n', found['creator-hub'])
        self.assertIn("      linux: ${{ github.ref == 'refs/heads/main' }}\n", found['creator-hub'])
        self.assertIn(f'      macos-windows: ${{{{ {label} }}}}\n', found['creator-hub-pr'])
        self.assertIn('      linux: true\n', found['creator-hub-pr'])
        # Each event has its own package jobs: main and manual runs publish after the checks and the
        # drop; a pull request builds after `changes` and the pending comment, without the checks.
        self.assertIn("    if: github.event_name != 'pull_request'\n", found['drop_pre_release'])
        self.assertIn("    if: github.event_name != 'pull_request'\n", found['asset-packs'])
        self.assertIn('    needs: [ drop_pre_release ]\n', found['asset-packs'])
        self.assertIn('    needs: [ changes, test_builds_pending ]\n', found['asset-packs-pr'])
        self.assertIn("    if: ${{ !cancelled() && github.event_name == 'pull_request' "
                      "&& needs.changes.outputs.creator-hub == 'true' }}\n", found['asset-packs-pr'])
        self.assertIn('    needs: [ asset-packs-pr ]\n', found['inspector-pr'])
        self.assertIn("    if: ${{ !cancelled() && needs.asset-packs-pr.result == 'success' }}\n",
                      found['inspector-pr'])
        self.assertIn('    needs: [ test_builds_pending, asset-packs-pr, inspector-pr, creator-hub-pr ]\n',
                      found['test_builds_ended'])
        self.assertIn("    if: ${{ always() && needs.test_builds_pending.result != 'skipped' }}\n",
                      found['test_builds_ended'])
        self.assertIn('    needs: [ changes, creator-hub ]\n', found['prune_pre_releases'])
        self.assertIn('creator-hub, asset-packs-pr, inspector-pr, creator-hub-pr, prune_pre_releases ]', found['result'])
        self.assertIn('any(.value.result == "failure" or .value.result == "cancelled")', found['result'])
        # No other job reads the label: the checks every pull request needs stay unconditional.
        conditions = {name: re.findall(r'(?m)^    if: (.*)$', job) for name, job in found.items()}
        self.assertEqual([name for name, lines in conditions.items() if any('ci:desktop' in line for line in lines)],
                         ['creator-hub-pr'])
        self.assertIn(f'          DESKTOP: ${{{{ {label} }}}}\n', found['changes'])
        self.assertIn('Add the ci:desktop label', found['changes'])

    def test_creator_hub_installers_release_only_when_asked(self):
        source = CREATOR_HUB.read_text().split('jobs:\n', 1)[1]
        found = dict(re.findall(r'(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)', source))
        # One decision, on main only: the merged pull request's label, or the manual run's input.
        self.assertIn('if [ "$GITHUB_REF" = refs/heads/main ]; then', found['changes'])
        self.assertIn('any(.labels[]; .name == "release:creator-hub")', found['changes'])
        self.assertIn('          MANUAL: ${{ inputs.release }}\n', found['changes'])
        # Every job that publishes, or deletes a published pre-release, follows that decision.
        dry_run = "      dry-run: ${{ needs.changes.outputs.release != 'true' }}\n"
        self.assertEqual([name for name, job in found.items() if 'dry-run:' in job],
                         ['drop_pre_release', 'creator-hub', 'creator-hub-pr', 'prune_pre_releases'])
        for name in ('drop_pre_release', 'creator-hub', 'prune_pre_releases'):
            with self.subTest(name=name):
                self.assertIn(dry_run, found[name])
                self.assertRegex(found[name], r'(?m)^    needs: \[ changes, ')
        # The pull request's desktop build never publishes.
        self.assertIn('      dry-run: true\n', found['creator-hub-pr'])


class WindowsMetricsWorkflowTest(unittest.TestCase):
    FLOW = WORKFLOW.with_name('metrics-windows.yml')

    def test_runs_when_the_crate_or_the_workspace_build_inputs_change(self):
        inputs = ['.cargo/config.toml', 'library/dcl-metrics/**', 'services/catalyst/Cargo.lock', 'services/catalyst/Cargo.toml',
                  'services/catalyst/clippy.toml', 'services/catalyst/rust-toolchain.toml',
                  '.github/workflows/metrics-windows.yml']
        local = runpy.run_path(str(WORKFLOW.parents[2] / 'tooling/ci-local.py'))
        for event in ('push', 'pull_request'):
            self.assertEqual(local['workflow_paths']('metrics-windows.yml', event), inputs, event)

    def test_lints_the_crate_on_windows_with_the_workspace_toolchain_read_only(self):
        text = self.FLOW.read_text()
        channel = re.search(r'(?m)^channel = "([^"]+)"',
                            (WORKFLOW.parents[2] / 'services/catalyst/rust-toolchain.toml').read_text())[1]
        self.assertIn(f'          toolchain: {channel}\n', text)
        self.assertIn(f'cargo +{channel} clippy --manifest-path services/catalyst/Cargo.toml --locked '
                      '-p dcl-metrics --lib -- -D warnings', text)
        self.assertIn('    runs-on: windows-', text)
        self.assertIn('          components: clippy\n', text)
        self.assertIn('      AWS_LC_SYS_PREBUILT_NASM: 1\n', text)
        self.assertIn('\npermissions:\n  contents: read\nconcurrency:', text)
        self.assertNotRegex(text, r':\s*write\b|secrets\.')
        for action in re.findall(r'uses: (\S+)', text):
            self.assertRegex(action, r'@[0-9a-f]{40}$')


class RustDependencyWorkflowTest(unittest.TestCase):
    DEPS = WORKFLOW.with_name('rust-deps.yml')
    DENY = WORKFLOW.parents[2] / 'services/catalyst/deny.toml'

    def test_runs_on_dependency_changes_and_daily(self):
        text = self.DEPS.read_text()
        self.assertRegex(text, r"(?m)^  schedule:\n    - cron: '[\d ]+\* \* \*'\n")
        inputs = ['**/Cargo.lock', '**/Cargo.toml', 'services/catalyst/deny.toml',
                  'services/catalyst/rust-toolchain.toml', 'flake.*', '.github/workflows/rust-deps.yml']
        local = runpy.run_path(str(WORKFLOW.parents[2] / 'tooling/ci-local.py'))
        for event in ('push', 'pull_request'):
            self.assertEqual(local['workflow_paths']('rust-deps.yml', event), inputs, event)
        self.assertIn('  push:\n    branches: [main]\n', text)

    def test_checks_both_workspaces_with_the_shared_policy_read_only(self):
        text = self.DEPS.read_text()
        self.assertIn('\npermissions:\n  contents: read\n  packages: read\nconcurrency:', text)
        self.assertNotRegex(text, r':\s*write\b|secrets\.')
        for action in re.findall(r'uses: (?!\./)(\S+)', text):
            self.assertRegex(action, r'@[0-9a-f]{40}$')
        self.assertIn('checks: [advisories, bans licenses sources]', text)
        for manifest in ('services/catalyst/Cargo.toml', 'services/catalyst/cast-bot/Cargo.toml'):
            self.assertIn(f'cargo deny --manifest-path {manifest} \\\n'
                          '            --workspace --config services/catalyst/deny.toml --locked check $CHECKS', text)

    def test_only_pull_request_advisories_are_non_blocking(self):
        expression = re.search(r'(?m)^    continue-on-error: \$\{\{ (.+) \}\}$', self.DEPS.read_text()).group(1)
        expression = expression.replace('&&', 'and')
        for event, checks, expected in (('pull_request', 'advisories', True),
                                        ('pull_request', 'bans licenses sources', False),
                                        ('push', 'advisories', False), ('schedule', 'advisories', False)):
            with self.subTest(event=event, checks=checks):
                self.assertEqual(eval(expression, {'__builtins__': {}}, {
                    'github': SimpleNamespace(event_name=event), 'matrix': SimpleNamespace(checks=checks),
                }), expected)

    def test_policy_denies_unknown_sources_and_explains_every_ignored_advisory(self):
        import tomllib
        policy = tomllib.loads(self.DENY.read_text())
        self.assertEqual(policy['advisories']['yanked'], 'deny')
        for entry in policy['advisories']['ignore']:
            self.assertRegex(entry['id'], r'^RUSTSEC-\d{4}-\d{4}$')
            self.assertTrue(entry['reason'].strip(), entry['id'])
        self.assertEqual(policy['bans']['multiple-versions'], 'warn')
        self.assertEqual((policy['sources']['unknown-registry'], policy['sources']['unknown-git']), ('deny', 'deny'))
        self.assertEqual(policy['sources']['allow-git'], ['https://github.com/decentraland/dcl-one'])


if __name__ == '__main__':
    unittest.main()
