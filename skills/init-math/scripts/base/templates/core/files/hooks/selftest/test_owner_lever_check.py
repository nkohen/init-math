"""Selftest for hooks/owner-lever-check.py including the _owner_levers_extra.py overlay seam."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "owner-lever-check.py"


class OwnerLeverCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "project.toml").write_text('[project]\nowner = "Alice"\n')
        (self.root / "notes").mkdir()
        (self.root / "notes" / "procedures.md").write_text("# Procedures\n- old rule\n")
        self.transcript = self.root / "transcript.jsonl"
        self.transcript.write_text(json.dumps({
            "type": "user",
            "message": {"content": "Please inspect the repository status."},
        }) + "\n")
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)
        self.env.pop("OWNER_LEVER_OK", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, tool_input, *, agent_type="", hook_path=None, transcript=True):
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Edit",
            "tool_input": tool_input,
            "cwd": str(self.root),
            "session_id": "s-olc",
        }
        if agent_type:
            payload["agent_type"] = agent_type
        if transcript:
            payload["transcript_path"] = str(self.transcript)
        return subprocess.run(
            [sys.executable, str(hook_path or HOOK), "--harness", "claude"],
            input=json.dumps(payload), capture_output=True, text=True, env=self.env, timeout=30,
        )

    def test_procedures_edit_nudges_once_when_unasked(self):
        ti = {
            "file_path": str(self.root / "notes" / "procedures.md"),
            "old_string": "- old rule",
            "new_string": "- new unasked rule",
        }
        r1 = self.run_hook(ti)
        self.assertEqual(r1.returncode, 2, r1.stderr)
        self.assertIn("standing procedures", r1.stderr)
        r2 = self.run_hook(ti)
        self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_owner_decision_words_checked(self):
        doc = self.root / "decision.md"
        doc.write_text("# Decisions\n")
        ti = {
            "file_path": str(doc),
            "old_string": "# Decisions",
            "new_string": '# Decisions\nowner-decision: "ship the entire rewrite immediately without tests"',
        }
        r = self.run_hook(ti)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("owner-decision", r.stderr)

    def test_dispatched_agent_blocked_from_procedures(self):
        ti = {
            "file_path": str(self.root / "notes" / "procedures.md"),
            "old_string": "- old rule",
            "new_string": "- agent rule",
        }
        r = self.run_hook(ti, agent_type="worker")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("dispatched agent", r.stderr)

    def test_overlay_extra_seam(self):
        hdir = self.root / "hooks"
        hdir.mkdir()
        shutil.copy2(HOOK, hdir / "owner-lever-check.py")
        shutil.copy2(HOOK.parent / "_payload.py", hdir / "_payload.py")
        (hdir / "_owner_levers_extra.py").write_text(
            'LEVER_WORD = {"freeze": r"\\bfreeze"}\n'
            'def levers(root, rel, added, after, removed=None):\n'
            '    if rel == "spec.md" and any("status: frozen" in ln for ln in added):\n'
            '        return [("freezes a spec", "freeze", ["spec.md"], "status: frozen")]\n'
            '    return []\n'
        )
        spec = self.root / "spec.md"
        spec.write_text("status: draft\n")
        ti = {
            "file_path": str(spec),
            "old_string": "status: draft",
            "new_string": "status: frozen",
        }
        r = self.run_hook(ti, hook_path=hdir / "owner-lever-check.py")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("freezes a spec", r.stderr)


if __name__ == "__main__":
    unittest.main()
