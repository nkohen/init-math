"""Selftest for hooks/file-home-nudge.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "file-home-nudge.py"


class FileHomeNudgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "notes").mkdir()
        (self.root / "notes" / "standing.md").write_text("ok\n")
        (self.root / "work" / "task-1").mkdir(parents=True)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, tool, path):
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": {"file_path": str(path), "content": "hi"},
            "cwd": str(self.root),
            "session_id": "s-fh",
        }
        return subprocess.run(
            [sys.executable, str(HOOK), "--harness", "claude"],
            input=json.dumps(payload), capture_output=True, text=True, env=self.env, timeout=30,
        )

    def test_new_file_under_notes_nudges_once(self):
        target = self.root / "notes" / "draft.md"
        r1 = self.run_hook("Write", target)
        self.assertEqual(r1.returncode, 2, r1.stderr)
        self.assertIn("work/<slug>/", r1.stderr)
        r2 = self.run_hook("Write", target)
        self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_existing_file_in_notes_and_work_allowed(self):
        self.assertEqual(self.run_hook("Edit", self.root / "notes" / "standing.md").returncode, 0)
        self.assertEqual(self.run_hook("Write", self.root / "work" / "task-1" / "plan.md").returncode, 0)


if __name__ == "__main__":
    unittest.main()
