"""Selftest for hooks/worker-records-guard.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "worker-records-guard.py"


class WorkerRecordsGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "project.toml").write_text(
            '[tiers]\nworker_agents = ["worker"]\nworker_refused_commands = ["bin/gate-stamp"]\n'
            '[records]\nprotected_dirs = [".gates", "docs/design/owner"]\n'
        )
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)
        self.env.pop("WORKER_RECORDS_OK", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, tool, tool_input, *, agent_type=""):
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": tool_input,
            "cwd": str(self.root),
            "session_id": "s-wrg",
        }
        if agent_type:
            payload["agent_type"] = agent_type
        return subprocess.run(
            [sys.executable, str(HOOK), "--harness", "claude"],
            input=json.dumps(payload), capture_output=True, text=True, env=self.env, timeout=30,
        )

    def test_worker_nudged_once_on_protected_dirs(self):
        for rel in (".gates/check.json", "docs/design/owner/spec.md"):
            ti = {"file_path": str(self.root / rel), "content": "x"}
            r1 = self.run_hook("Write", ti, agent_type="worker")
            self.assertEqual(r1.returncode, 2, r1.stderr)
            r2 = self.run_hook("Write", ti, agent_type="worker")
            self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_main_session_allowed(self):
        ti = {"file_path": str(self.root / ".gates" / "check.json"), "content": "x"}
        r = self.run_hook("Write", ti, agent_type="")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_worker_refused_command_nudged(self):
        r = self.run_hook("Bash", {"command": "bin/gate-stamp record"}, agent_type="worker")
        self.assertEqual(r.returncode, 2, r.stderr)


if __name__ == "__main__":
    unittest.main()
