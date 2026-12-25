"""tests/parallel.py, the runner `bin/test` uses: it covers every discovered test exactly once
and fails when a test fails."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("parallel_runner", HERE / "parallel.py")
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

PASSING = ("import unittest\n\nclass A(unittest.TestCase):\n"
           "    def test_one(self):\n        pass\n\n"
           "    def test_two(self):\n        self.skipTest('x')\n")
FAILING = ("import unittest\n\nclass B(unittest.TestCase):\n"
           "    def test_bad(self):\n        self.assertEqual(1, 2)\n")


class ParallelRunnerTests(unittest.TestCase):
    def test_plan_covers_every_test_once(self):
        ids = ["m1.A.test_a", "m1.A.test_b", "m2.B.test_c", next(iter(P.SLOW))]
        got = [t for _, tids, _ in P.plan(ids) for t in tids]
        self.assertEqual(sorted(got), sorted(ids))
        self.assertEqual(P.plan(ids)[0][0], next(iter(P.SLOW)))  # slow units first

    def _run(self, files: dict[str, str]) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as t:
            tests = Path(t) / "tests"
            tests.mkdir()
            for name, text in files.items():
                (tests / name).write_text(text, encoding="utf-8")
            err = io.StringIO()
            saved = list(sys.path)
            try:
                with contextlib.redirect_stderr(err):
                    rc = P.main([], tests)
            finally:
                sys.path[:] = saved
                for m in [m for m in sys.modules if m.startswith("test_par_")]:
                    del sys.modules[m]
            return rc, err.getvalue()

    def test_passes_and_counts(self):
        rc, out = self._run({"test_par_a.py": PASSING})
        self.assertEqual(rc, 0, out)
        self.assertIn("Ran 2 tests", out)
        self.assertIn("OK (skipped=1)", out)

    def test_a_failing_test_fails_the_run(self):
        rc, out = self._run({"test_par_a.py": PASSING, "test_par_b.py": FAILING})
        self.assertEqual(rc, 1, out)
        self.assertIn("FAILED (failures=1", out)
        self.assertIn("test_bad", out)


if __name__ == "__main__":
    unittest.main()
