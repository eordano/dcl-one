#!/usr/bin/env python3
"""Run Python unittest test files in parallel across worker processes.

Schedules largest test files first (LPT heuristic) so slow suites start at t=0,
buffers each module's output so logs never interleave, and fails closed if any
pattern matches zero files, any module fails, or any module runs zero tests.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fnmatch
import os
from pathlib import Path
import re
import subprocess
import sys
import time

RAN_RE = re.compile(r'^Ran (\d+) tests? in ([0-9.]+)s$', re.M)


def discover_files(start_dir, patterns):
    directory = Path(start_dir).resolve()
    if not directory.is_dir():
        raise ValueError(f'Test directory not found: {directory}')
    entries = []
    for root, dirs, files in os.walk(directory):
        # Match unittest discover: skip cache/hidden dirs and only recurse into packages.
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith('.') and d != '__pycache__' and (Path(root) / d / '__init__.py').is_file()
        )
        for name in sorted(files):
            path = Path(root) / name
            if path.is_file():
                entries.append(path)
    selected = {}
    for pattern in patterns:
        matched = [p for p in entries if fnmatch.fnmatch(p.name, pattern)]
        if not matched:
            raise ValueError(f'Pattern {pattern!r} matched no files in {directory}')
        for path in matched:
            rel = path.relative_to(directory).as_posix()
            selected[rel] = path
    # Schedule larger test files first to minimize tail latency without a duration table.
    return sorted(selected.values(), key=lambda p: (-p.stat().st_size, p.relative_to(directory).as_posix()))


def run_one(start_dir, path, verbose, timeout):
    directory = Path(start_dir).resolve()
    rel = path.relative_to(directory).as_posix()
    started = time.monotonic()
    cmd = [
        sys.executable, '-m', 'unittest', 'discover',
        '-s', str(path.parent), '-t', str(directory), '-p', path.name,
    ]
    if verbose:
        cmd.append('-v')
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors='replace',
            timeout=timeout if timeout > 0 else None,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - started
        out = (exc.stdout or b'').decode('utf-8', errors='replace') if isinstance(exc.stdout, bytes) else (exc.stdout or '')
        err = (exc.stderr or b'').decode('utf-8', errors='replace') if isinstance(exc.stderr, bytes) else (exc.stderr or '')
        combined = f'{out}{err}\nrun-unittest-parallel.py: timed out after {timeout}s\n'
        return rel, False, 124, 0, elapsed, combined
    elapsed = time.monotonic() - started
    out = proc.stdout or ''
    err = proc.stderr or ''
    matches = RAN_RE.findall(err)
    count = int(matches[-1][0]) if matches else 0
    ok = proc.returncode == 0 and count > 0
    return rel, ok, proc.returncode, count, elapsed, out + err


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-s', '--start-directory', default='tooling/tests')
    parser.add_argument('-p', '--pattern', action='append', dest='patterns',
                        help='Filename glob pattern (repeatable; default test*.py)')
    parser.add_argument('-j', '--jobs', type=int, default=0,
                        help='Parallel worker count (default: os.cpu_count())')
    parser.add_argument('--timeout', type=int, default=600,
                        help='Per-module timeout in seconds (0 disables; default 600)')
    parser.add_argument('--shard', default='',
                        help='Optional shard selector i/n (1-based) over size-sorted test modules')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args(argv)

    patterns = args.patterns or ['test*.py']
    try:
        files = discover_files(args.start_directory, patterns)
    except ValueError as error:
        print(f'run-unittest-parallel.py: {error}', file=sys.stderr)
        return 1

    if args.shard:
        try:
            idx_s, total_s = args.shard.split('/', 1)
            idx, total = int(idx_s), int(total_s)
            if not (1 <= idx <= total):
                raise ValueError
        except ValueError:
            print(f'run-unittest-parallel.py: invalid --shard {args.shard!r} (expected i/n)', file=sys.stderr)
            return 2
        files = [f for pos, f in enumerate(files) if (pos % total) == (idx - 1)]
        if not files:
            print(f'Shard {args.shard}: 0 test modules assigned.', flush=True)
            return 0

    workers = max(1, min(len(files), args.jobs or os.cpu_count() or 1))
    started = time.monotonic()
    total_tests = 0
    failures = []
    print(f'Running {len(files)} test modules across {workers} workers...', flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run_one, args.start_directory, path, args.verbose, args.timeout) for path in files]
        for future in as_completed(futures):
            name, ok, rc, count, elapsed, output = future.result()
            total_tests += count
            status = 'OK  ' if ok else 'FAIL'
            print(f'{status} {elapsed:6.1f}s  {name} ({count} tests)', flush=True)
            if not ok:
                failures.append((name, rc, count, output))
    total_elapsed = time.monotonic() - started
    for name, rc, count, output in failures:
        print(f'\n===== FAILURE: {name} (exit={rc}, ran={count}) =====', file=sys.stderr)
        print(output, file=sys.stderr, end='' if output.endswith('\n') else '\n')
    print(f'Ran {total_tests} tests across {len(files)} modules in {total_elapsed:.1f}s ({len(failures)} failed)',
          flush=True)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
