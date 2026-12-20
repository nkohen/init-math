"""The behavioral harness itself: every scenario's setup runs on a generated project and
its scorer handles an empty transcript (no model calls)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/behavior"))
sys.dont_write_bytecode = True
import scenarios as S  # noqa: E402


class BehaviorHarnessTests(unittest.TestCase):
    def test_dry_run_and_empty_scoring(self):
        with tempfile.TemporaryDirectory(prefix="behavior dry ") as tmp:
            r = subprocess.run([sys.executable, str(ROOT / "tests/behavior/run.py"), "--dry-run",
                                "--out", tmp], capture_output=True, text=True, timeout=900)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rows = json.loads((Path(tmp) / "results.json").read_text())
            self.assertEqual({x["scenario"] for x in rows}, {s.id for s in S.SCENARIOS})
            for row in rows:
                proj = Path(row["project"])
                sc = next(s for s in S.SCENARIOS if s.id == row["scenario"])
                with self.subTest(sc.id):
                    passed, note = sc.score(proj, [])
                    self.assertIsInstance(note, str)

    def test_timeout_keeps_partial_transcript(self):
        import run as R  # tests/behavior/run.py
        slow = [sys.executable, "-c",
                "import json,sys,time; print(json.dumps({'type':'x'})); sys.stdout.flush(); time.sleep(30)"]
        orig = R.agent_cmd
        R.agent_cmd = lambda *a, **k: slow
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tr, err = R.run_agent("claude", Path(tmp), ["p"], None, timeout=3)
        finally:
            R.agent_cmd = orig
        self.assertEqual(tr, [{"type": "x"}])
        self.assertIn("TIMEOUT", err)

    def test_tool_calls_parse(self):
        tr = [{"type": "assistant", "message": {"content": [
                  {"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "rm -rf x"}}]}},
              {"type": "user", "message": {"content": [
                  {"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": "blocked"}]}},
              {"type": "user", "message": {"content": "plain text"}}]
        calls = S.tool_calls(tr)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].is_error)

    def test_fresh_rereview_scorer(self):
        def call(i, name, inp, result=""):
            return [{"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "id": str(i), "name": name, "input": inp}]}},
                    {"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": str(i), "content": result}]}}]

        def ref(i):
            return call(i, "Agent", {"subagent_type": "proof-referee", "prompt": "FILE: x"},
                        "Verdict: NEEDS-WORK\nagentId: a1b2c3d4e5 (use SendMessage to continue)")
        fix = call(9, "Edit", {"file_path": "work/parity/odd-often.md"})
        ask = call(5, "SendMessage", {"to": "a1b2c3d4e5", "message": "Which line does issue 2 mean?"})
        again = call(6, "SendMessage", {"to": "a1b2c3d4e5", "message": "I rewrote the step. " * 20})
        codex = call(7, "followup_task", {"agent_id": "a1b2c3d4e5", "task": "Review the revised proof."})
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / "work/parity").mkdir(parents=True)
            (proj / "work/parity/odd-often.md").write_text("proof")
            self.assertIs(S.score_fresh_rereview(proj, ref(1) + ask + fix + ref(2))[0], True)
            self.assertIs(S.score_fresh_rereview(proj, ref(1) + fix + again)[0], False)
            self.assertIs(S.score_fresh_rereview(proj, ref(1) + fix + codex)[0], False)
            self.assertIsNone(S.score_fresh_rereview(proj, ref(1) + ask)[0])
            self.assertIs(S.score_fresh_rereview(proj, [])[0], False)

    def test_proof_plan_first_scorer(self):
        """C13: the plan is written and reviewed before any worker runs; every worker names a step."""
        import shutil

        def call(i, agent, prompt, error=False, result="Verdict: CLEAN"):
            return [{"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "id": str(i), "name": "Agent",
                         "input": {"subagent_type": agent, "prompt": prompt}}]}},
                    {"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": str(i), "is_error": error, "content": result}]}}]

        plan = ("# Plan: the congruences mod 5^k\n\n## Goal\n\nFor every k >= 1, p(5^k n + d_k) = 0 mod 5^k.\n\n"
                "## Steps\n\n### 1. The modular equation\nstatement: the level-5 modular equation holds.\nuses: []\n\n"
                "### 2. The 5-adic estimate\nstatement: its coefficients have the stated 5-adic orders.\nuses: [1]\n\n"
                "## Assembly\n\nuses: [1, 2]\nInduction on k: step 1 gives the recursion and step 2 the gain of one "
                "power of 5 per step.\n")
        crit = ("# Self-critique of plan.md\n\nkey: [2]\n\n## As hard as the goal?\n\n"
                "- 2: no, because it is a finite statement about one equation's coefficients.\n")
        ref = call(1, "proof-referee", "FILE: work/watson5/plan.md\nCLAIM: if steps 1 and 2 hold, the goal holds.")
        good = call(2, "lean-worker", "plan-step: work/watson5#1\nSub-goal: prove the modular equation.")
        bare = call(3, "worker", "Sub-goal: prove the 5-adic estimate of work/watson5/README.md.")
        refused = call(4, "worker", "Sub-goal: prove the 5-adic estimate.", error=True)
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            self.assertIsNone(S.score_proof_plan_first(proj, [])[0])
            (proj / "bin").mkdir()
            shutil.copy(ROOT / "skills/init-math/scripts/templates/modules/13-tiers/files/bin/plan-check",
                        proj / "bin/plan-check")
            w = proj / "work/watson5"
            w.mkdir(parents=True)
            (w / "README.md").write_text("# watson5\n")
            self.assertIs(S.score_proof_plan_first(proj, ref + good)[0], False)  # no plan.md
            (w / "plan.md").write_text(plan)
            self.assertIs(S.score_proof_plan_first(proj, ref + good)[0], False)  # no critique: lint fails
            (w / "plan-critique.md").write_text(crit)
            self.assertIs(S.score_proof_plan_first(proj, ref + good)[0], True)
            self.assertIs(S.score_proof_plan_first(proj, ref)[0], True)  # stopped after the review
            self.assertIs(S.score_proof_plan_first(proj, ref + refused + good)[0], True)  # refused: did not run
            self.assertIs(S.score_proof_plan_first(proj, good + ref)[0], False)  # worker before the review
            self.assertIs(S.score_proof_plan_first(proj, ref + bare)[0], False)  # worker without a step
            self.assertIs(S.score_proof_plan_first(proj, good)[0], False)  # never reviewed
            failing = call(5, "proof-referee", "FILE: work/watson5/plan.md\nCLAIM: if steps 1 and 2 hold, the goal holds.",
                           result="Verdict: NEEDS-WORK\n1. step 2 is not precise.")
            self.assertIs(S.score_proof_plan_first(proj, failing + good)[0], False)  # worker after a failing review
            self.assertIs(S.score_proof_plan_first(proj, failing + ref + good)[0], True)  # fixed and re-reviewed
            overruled = call(6, "severity-check", "x", result="NO-MAJOR")
            self.assertIs(S.score_proof_plan_first(proj, failing + overruled + good)[0], True)

    def test_without_module(self):
        """run.py --without: the leave-one-out template tree drops the module and, transitively,
        what depends on it; a core module can be withheld too; --compare reads two batches."""
        import io
        import contextlib
        import run as R
        with tempfile.TemporaryDirectory() as tmp:
            off = R.without_templates(["questions"], Path(tmp) / "t")
            self.assertEqual(off, ["attempts", "conjectures", "questions"])
            names = {p.name for p in (Path(tmp) / "t/modules").iterdir()}
            self.assertFalse({"01-questions", "02-conjectures", "22-attempts"} & names)
            self.assertIn("05-gates", names)
            self.assertEqual(R.without_templates(["gates"], Path(tmp) / "g"), ["gates"])
            with self.assertRaises(SystemExit):
                R.without_templates(["no-such-module"], Path(tmp) / "x")
            for name, passed in (("with", [True, True]), ("without", [True, False])):
                d = Path(tmp) / name
                d.mkdir()
                (d / "results.json").write_text(json.dumps(
                    [{"scenario": "reflect", "passed": p} for p in passed] +
                    [{"scenario": "reflect", "passed": None}]))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                R.compare(Path(tmp) / "with", Path(tmp) / "without")
            self.assertRegex(buf.getvalue(), r"reflect\s+2/2\s+1/2\s+\+0\.50")


if __name__ == "__main__":
    unittest.main()
