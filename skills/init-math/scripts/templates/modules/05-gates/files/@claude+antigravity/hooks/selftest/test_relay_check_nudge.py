"""Selftest for hooks/relay-check-nudge.py through its real entry point.

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "relay-check-nudge.py"
ISSUE = ("work/x/a.md L14 — 'for all n' is used where n >= 2 is needed — the base case fails — "
         "replace by 'for all n >= 2' — major")


def spawn(agent, prompt):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent", "cwd": "/tmp",
                       "tool_input": {"subagent_type": agent, "prompt": prompt}})


class RelayCheckNudge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "work" / "x" / "scratch").mkdir(parents=True)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        for k in ("HOOKS_QUIET", "RELAY_CHECK_OK"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin, env=None):
        return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    # 1. allow: no relayed fix, a checked line, a reviewer's own brief, lit-search
    def test_allow(self):
        for payload in (
                spawn("worker", "Prove Lemma 3 of work/x/a.md; a major gap is the base case."),
                spawn("worker", f"Apply this fix.\n{ISSUE}\n"
                                "checked: work/x/a.md:14 — the line says 'for all n'; n=1 fails"),
                spawn("general-purpose", "Apply the referee's proposed wording.\n"
                                         "- checked: `wiki/raw/smith-2020.md:88` — Thm 2 needs n >= 2"),
                spawn("severity-check", f"FILE: work/x/a.md\nOBJECTIONS:\n1. {ISSUE}"),
                spawn("claim-auditor", f"FILE: work/x/a.md\nper the review\n{ISSUE}"),
                spawn("lit-search", "The auditor suggests citing Smith 2020; find its Theorem 2.")):
            r = self.run_hook(payload)
            self.assertEqual((r.returncode, r.stderr), (0, ""), payload)

    # 2. trigger: each relay refuses once, then the same dispatch proceeds
    def test_trigger(self):
        for i, prompt in enumerate((
                f"Apply the referee's issue:\n{ISSUE}",
                "Rewrite section 2 using the auditor's suggested wording.",
                "The proof-referee proposed replacing the induction by a direct count; do that.",
                "Apply the red-team's fixes to work/x/a.md.",
                "Per the review, change line 14 to 'for all n >= 2'.",
                "Make the minimal fix the claim-auditor gave.")):
            p = spawn("worker", f"({i}) " + prompt)
            r = self.run_hook(p)
            self.assertEqual(r.returncode, 2, prompt)
            self.assertIn("checked:", r.stderr)
            self.assertEqual(self.run_hook(p).returncode, 0, prompt)
        self.assertTrue((self.root / "logs" / "nudges.jsonl").exists())

    def test_checked_needs_a_line(self):
        r = self.run_hook(spawn("worker", f"{ISSUE}\nchecked: yes, looks right"))
        self.assertEqual(r.returncode, 2)

    def test_brief_file_read(self):
        (self.root / "work" / "x" / "scratch" / "brief.md").write_text(f"Apply:\n{ISSUE}\n")
        r = self.run_hook(spawn("worker", "brief: work/x/scratch/brief.md"))
        self.assertEqual(r.returncode, 2)
        (self.root / "work" / "x" / "scratch" / "brief-2.md").write_text(
            f"Apply:\n{ISSUE}\nchecked: work/x/a.md:14 — matches\n")
        r = self.run_hook(spawn("worker", "brief: work/x/scratch/brief-2.md"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_project_reviewers(self):
        (self.root / "project.toml").write_text('[gates.verdicts]\nnotation-check = ["OK"]\n')
        self.assertEqual(self.run_hook(spawn("notation-check", f"{ISSUE}")).returncode, 0)
        r = self.run_hook(spawn("worker", "Use the notation-check's proposed fix."))
        self.assertEqual(r.returncode, 2)

    # 3. bypass: env switches
    def test_bypass(self):
        p = spawn("worker", f"Apply:\n{ISSUE}")
        for extra in ({"RELAY_CHECK_OK": "1"}, {"HOOKS_QUIET": "1"}):
            r = self.run_hook(p, env={**self.env, **extra})
            self.assertEqual(r.returncode, 0)

    # 4. failure: malformed input fails open, loudly
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)


if __name__ == "__main__":
    unittest.main()
