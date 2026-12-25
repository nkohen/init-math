#!/usr/bin/env python3
"""Run the whole unittest suite in a few worker processes (what `bin/test` runs).

    python3 -B tests/parallel.py            discover tests/ and run every test, in parallel
    python3 -B tests/parallel.py --plan     print the units and their order; run nothing

Not a test module (no test_ prefix). It discovers exactly what `python3 -m unittest discover
-s tests` discovers, splits it into units (each known-slow test alone, the rest one unit per
module), and runs the units in WORKERS child processes, slowest first. Every child runs its
tests with unittest's own runner and reports its counts. The parent fails unless every unit
passed **and** the children ran exactly as many tests as discovery found, so a unit that
loses tests cannot pass silently. A discovery error (a module that does not import) falls back
to the serial run, which shows it. INIT_MATH_SERIAL_TESTS=1 forces the serial run;
INIT_MATH_TEST_WORKERS=N sets the number of workers (default: a quarter of the CPUs, 2 to 4).

The slow tests run project selftests that size their own thread pools from the CPU count as
if they had the machine alone, so children get SELFTEST_TIMEOUT_SCALE=4 (unless it is set):
a check's time limit stretches under the shared load instead of flaking.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
WORKERS = max(2, min(4, (os.cpu_count() or 4) // 4))
if os.environ.get("INIT_MATH_TEST_WORKERS", "").isdigit() and int(os.environ["INIT_MATH_TEST_WORKERS"]) >= 1:
    WORKERS = int(os.environ["INIT_MATH_TEST_WORKERS"])
# Tests that take tens of seconds each (bin/test --durations, 2026-12-19): each is a unit of
# its own, started first. The seconds only order the queue; a missing id is ignored.
SLOW = {
    "test_render.LinkTests.test_leave_one_out": 42,
    "test_interview.InitProjectTests.test_create_commits_and_selftests": 35,
    "test_render.AntigravityTests.test_antigravity_fixtures_render_deterministic_under_budget_and_selftest": 31,
    "test_render.GoldenTests.test_selftest_passes": 29,
    "test_cross_audit.CrossAuditTests.test_selftests_pass": 7,
    "test_behavior_setup.BehaviorHarnessTests.test_dry_run_and_empty_scoring": 6,
}
PER_TEST = 0.15  # seconds assumed for any other test, to order the module units


def _ids(suite) -> list[str]:
    out = []
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            out += _ids(t)
        else:
            out.append(t.id())
    return out


def _paths(tests: Path = TESTS) -> None:
    """sys.path as `python3 -m unittest discover -s tests` run from the repository has it: the
    tests folder first, then the repository root (some tests import `tests.backtest`)."""
    for p in (str(tests.parent), str(tests)):
        while p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)


def discover(tests: Path = TESTS) -> list[str]:
    _paths(tests)
    return _ids(unittest.TestLoader().discover(str(tests), top_level_dir=str(tests)))


def plan(ids: list[str]) -> list[tuple[str, list[str], float]]:
    """(label, test ids, estimated seconds) per unit, slowest first; every id exactly once."""
    units: dict[str, list[str]] = {}
    for tid in ids:
        label = tid if tid in SLOW else tid.split(".", 1)[0]
        units.setdefault(label, []).append(tid)
    est = {k: SLOW.get(k, PER_TEST * len(v)) for k, v in units.items()}
    return sorted(((k, v, est[k]) for k, v in units.items()), key=lambda u: (-u[2], u[0]))


def child(ids_file: str, tests: str) -> int:
    _paths(Path(tests))
    names = Path(ids_file).read_text(encoding="utf-8").split()
    suite = unittest.TestLoader().loadTestsFromNames(names)
    r = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    print(json.dumps({"run": r.testsRun, "failures": len(r.failures), "errors": len(r.errors),
                      "skipped": len(r.skipped), "unexpected": len(r.unexpectedSuccesses)}))
    return 0 if r.wasSuccessful() else 1


def serial(tests: Path = TESTS) -> int:
    return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", tests.name],
                          cwd=tests.parent).returncode


def main(argv: list[str], tests: Path = TESTS) -> int:
    if argv[:1] == ["--child"]:
        return child(argv[1], argv[2])
    if os.environ.get("INIT_MATH_SERIAL_TESTS") == "1":
        return serial(tests)
    ids = discover(tests)
    if not ids or any(t.startswith("unittest.loader.") for t in ids):
        print("tests/parallel.py: discovery reported an error; running the serial suite to show it",
              file=sys.stderr)
        return serial(tests)
    units = plan(ids)
    if argv[:1] == ["--plan"]:
        for label, tids, est in units:
            print(f"{est:6.1f}s  {len(tids):4d}  {label}")
        print(f"{len(ids)} tests in {len(units)} units, {WORKERS} workers")
        return 0
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.setdefault("SELFTEST_TIMEOUT_SCALE", "4")
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="init-math-tests-") as tmp:
        def run(item):
            n, (label, tids, _) = item
            f = Path(tmp) / f"unit-{n:03d}.ids"
            f.write_text("\n".join(tids) + "\n", encoding="utf-8")
            s = time.time()
            r = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--child", str(f),
                                str(tests)],
                               cwd=tests.parent, capture_output=True, text=True, env=env)
            return label, tids, r, time.time() - s

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            done = list(pool.map(run, enumerate(units)))
    total = {"run": 0, "failures": 0, "errors": 0, "skipped": 0, "unexpected": 0}
    bad = []
    for label, tids, r, secs in done:
        try:
            counts = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            counts = None
        if counts is None or r.returncode != 0 or counts["run"] != len(tids):
            bad.append((label, tids, r, counts))
        for k in total:
            total[k] += (counts or {}).get(k, 0)
    for label, tids, r, counts in bad:
        print(f"\n===== {label}: {'no report' if counts is None else counts} "
              f"(expected {len(tids)} tests) =====", file=sys.stderr)
        print(r.stderr[-20000:], file=sys.stderr)
    wall = time.time() - t0
    slow = sorted(done, key=lambda d: -d[3])[:6]
    print("slowest units: " + ", ".join(f"{d[0].split('.')[-1]} {d[3]:.0f}s" for d in slow), file=sys.stderr)
    print("-" * 70, file=sys.stderr)
    print(f"Ran {total['run']} tests in {wall:.3f}s ({len(units)} units, {WORKERS} workers; "
          f"discovered {len(ids)})", file=sys.stderr)
    ok = not bad and total["run"] == len(ids)
    if ok:
        print(f"\nOK (skipped={total['skipped']})" if total["skipped"] else "\nOK", file=sys.stderr)
        return 0
    print(f"\nFAILED (failures={total['failures']}, errors={total['errors']}, "
          f"skipped={total['skipped']}; units failing or short: {len(bad)})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
