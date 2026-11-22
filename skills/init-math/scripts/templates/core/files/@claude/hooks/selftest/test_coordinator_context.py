"""Selftest for hooks/coordinator-context.py through its real entry point.

Branches (docs/discipline/hook-authoring.md): trigger (the main session gets each part, and
with --procedures the owner's standing procedures), allow (a subagent, a part past the end,
or a procedures file with no procedure lines gets nothing), bypass (none: HOOKS_QUIET=1 does
not silence it), failure (a missing file is reported, not skipped).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "coordinator-context.py"
spec = importlib.util.spec_from_file_location("coordinator_context", HOOK)
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)


def doc(n_sections, size):
    return "# Coordinator rules\n\nIntro.\n\n" + "".join(
        f"## Section {i}\n\n" + ("- a rule about something.\n" * (size // 26)) + "\n"
        for i in range(n_sections))


class CoordinatorContext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root), "HOOKS_QUIET": "1"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, part, payload=None):
        payload = payload or {"hook_event_name": "SessionStart", "source": "compact",
                              "cwd": str(self.root), "session_id": "s1"}
        args = ["--procedures"] if part == "procedures" else ["--part", str(part)]
        r = subprocess.run([sys.executable, str(HOOK), "--harness", "claude", *args],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else None

    def test_parts_rejoin_and_fit(self):
        for text in (doc(3, 500), doc(12, 2000), doc(1, 30000)):
            ps = cc.parts(text, 8800)
            self.assertEqual("".join(ps), text)
            self.assertTrue(all(len(p) <= 8800 for p in ps))

    def test_main_session_gets_every_part_even_when_quiet(self):
        text = doc(10, 1500)
        (self.root / "COORDINATOR.md").write_text(text)
        got = [self.run_hook(k) for k in (1, 2, 3)]
        n = len(cc.parts(text, cc.LIMIT - 200))
        self.assertEqual(n, 2)
        self.assertIn("part 1 of 2", got[0])
        self.assertIsNone(got[2])
        self.assertTrue(all(len(g) <= cc.LIMIT for g in got if g))
        self.assertIn("## Section 9", got[1])

    def test_too_long_points_to_the_rest(self):
        (self.root / "COORDINATOR.md").write_text(doc(30, 1500))
        last = self.run_hook(cc.PARTS)
        self.assertIn("continues past what a hook can show", last)

    def test_subagent_gets_nothing(self):
        (self.root / "COORDINATOR.md").write_text(doc(2, 100))
        self.assertIsNone(self.run_hook(1, {"hook_event_name": "SessionStart", "agent_type": "worker",
                                            "cwd": str(self.root), "session_id": "s2"}))

    def test_procedures_printed_when_there_are_some(self):
        notes = self.root / "notes"
        notes.mkdir()
        empty = ("# Standing procedures\n\nIntro.\n\n    - <when>: <what> (added YYYY-MM-DD)\n\n"
                 "## Computation\n\n## Proofs and write-ups\n\n## Reporting\n")
        (notes / "procedures.md").write_text(empty)
        self.assertIsNone(self.run_hook("procedures"))  # the fresh template: nothing to show
        (notes / "procedures.md").write_text(empty.replace(
            "## Proofs and write-ups\n", "## Proofs and write-ups\n\n- every proof: state the "
            "strategy in one line first (added 2026-01-02)\n"))
        got = self.run_hook("procedures")
        self.assertIn("standing procedures", got)
        self.assertIn("## Proofs and write-ups", got)
        self.assertIn("state the strategy", got)
        self.assertNotIn("## Computation", got)  # empty sections are left out
        self.assertNotIn("Intro.", got)
        self.assertIsNone(self.run_hook("procedures", {"hook_event_name": "SessionStart",
                                                       "agent_type": "worker",
                                                       "cwd": str(self.root), "session_id": "s3"}))
        long = empty.replace("## Reporting\n", "## Reporting\n" + "- a long procedure line.\n" * 900)
        (notes / "procedures.md").write_text(long)
        got = self.run_hook("procedures")
        self.assertLessEqual(len(got), cc.LIMIT)
        self.assertIn("continues: read the rest", got)

    def test_procedures_missing_is_silent(self):
        self.assertIsNone(self.run_hook("procedures"))  # bin/selftest reports a missing file

    def test_missing_file_is_reported(self):
        self.assertIn("is missing", self.run_hook(1))
        self.assertIsNone(self.run_hook(2))


if __name__ == "__main__":
    unittest.main()
