"""Selftest for hooks/large-doc-gate-nudge.py through its real entry point.

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "large-doc-gate-nudge.py"


def spawn(agent, prompt):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent", "cwd": "/tmp",
                       "tool_input": {"subagent_type": agent, "prompt": prompt}})


class LargeDocGateNudge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "notes").mkdir()
        (self.root / "notes" / "big.md").write_text("line\n" * 500)
        (self.root / "notes" / "small.md").write_text("line\n" * 20)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        for k in ("HOOKS_QUIET", "LARGE_DOC_GATE_OK"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin, env=None):
        return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    # 1. allow: small doc, non-reviewer agent, scoped brief, reference-only path
    def test_allow(self):
        for payload in (spawn("claim-auditor", "Audit notes/small.md please."),
                        spawn("worker", "Edit notes/big.md."),
                        spawn("proof-referee", "Review the section 3 extract of notes/big.md."),
                        spawn("expositor", "Review notes/small.md; style model: notes/big.md")):
            r = self.run_hook(payload)
            self.assertEqual((r.returncode, r.stderr), (0, ""), payload)

    # 2. trigger: a reviewer on a large doc with no scoping refuses once, then proceeds
    def test_trigger(self):
        p = spawn("claim-auditor", "Audit notes/big.md for over-claims.")
        r = self.run_hook(p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("notes/big.md", r.stderr)
        self.assertEqual(self.run_hook(p).returncode, 0)
        self.assertTrue((self.root / "logs" / "nudges.jsonl").exists())

    # 2b. a reworded re-issue in the same session proceeds: the key is reviewer + document
    def test_reworded_reissue(self):
        def sess(prompt):
            return spawn("cold-reader", prompt).replace('"cwd"', '"session_id": "s9", "cwd"')
        self.assertEqual(self.run_hook(sess("Read notes/big.md as a newcomer.")).returncode, 2)
        r = self.run_hook(sess("Read all of notes/big.md as a newcomer would: the whole text."))
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    # 2a. a brief kept in a file is read; its Reviewed: line names the target; a path in a
    # "do not open" clause is not one
    def test_brief_file(self):
        (self.root / "scratch").mkdir()
        brief = self.root / "scratch" / "brief-audit.md"
        brief.write_text("Reviewed: notes/small.md\nCompare against notes/big.md for the definitions.\n")
        self.assertEqual(self.run_hook(spawn("claim-auditor", "Read and follow scratch/brief-audit.md")).returncode, 0)
        r = self.run_hook(spawn("claim-auditor", "Audit notes/small.md; do not open notes/big.md."))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        brief.write_text("Audit the whole of notes/big.md for over-claims.\n")
        r = self.run_hook(spawn("proof-referee", "Read and follow scratch/brief-audit.md"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("notes/big.md", r.stderr)
        brief.write_text("Audit the section 3 extract of notes/big.md.\n")
        self.assertEqual(self.run_hook(spawn("red-team", "Read and follow scratch/brief-audit.md")).returncode, 0)

    # 2b. the expositor's whole-document notation pass is exempt; nothing else is
    def test_notation_pass(self):
        ok = spawn("expositor", "Whole-document notation pass on notes/big.md; the register is "
                                "in notes/register.txt.")
        r = self.run_hook(ok)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        for agent, prompt in (("claim-auditor", "Whole-document notation pass on notes/big.md."),
                              ("expositor", "Review notes/big.md for a reader in the field.")):
            r = self.run_hook(spawn(agent, prompt))
            self.assertEqual(r.returncode, 2, (agent, prompt))

    # 2c. the provenance reviewer's manuscript-audit novelty pass is exempt; nothing else is
    def test_novelty_pass(self):
        ok = spawn("provenance", "Manuscript audit: whole-paper novelty pass on notes/big.md; "
                                 "the result list is in notes/results.txt.")
        r = self.run_hook(ok)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        for agent, prompt in (("claim-auditor", "Manuscript audit: whole-paper novelty pass on notes/big.md."),
                              ("expositor", "Manuscript audit: whole-paper novelty pass on notes/big.md."),
                              ("provenance", "Check what is new in notes/big.md.")):
            r = self.run_hook(spawn(agent, prompt))
            self.assertEqual(r.returncode, 2, (agent, prompt))

    # 3. bypass: env switches
    def test_bypass(self):
        p = spawn("red-team", "Attack notes/big.md.")
        for extra in ({"LARGE_DOC_GATE_OK": "1"}, {"HOOKS_QUIET": "1"}):
            r = self.run_hook(p, env={**self.env, **extra})
            self.assertEqual(r.returncode, 0)

    # 4. failure: malformed input fails open, loudly
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.root / "logs" / "state" / "hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
