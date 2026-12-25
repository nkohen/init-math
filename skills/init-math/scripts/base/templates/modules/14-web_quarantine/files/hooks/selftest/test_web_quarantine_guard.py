"""Selftest for hooks/web-quarantine-guard.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "web-quarantine-guard.py"


def _run(root: Path, tool: str, tool_input: dict, *, agent_type: str = "") -> subprocess.CompletedProcess:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "cwd": str(root),
        "session_id": "s-wq",
    }
    if agent_type:
        payload["agent_type"] = agent_type
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root)}
    env.pop("HOOKS_QUIET", None)
    env.pop("WEB_QUARANTINE_OK", None)
    return subprocess.run(
        [sys.executable, str(HOOK), "--harness", "claude"],
        input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30,
    )


class WebQuarantineGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "proposed").mkdir()
        (self.root / "wiki" / "raw").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_web_blocked_outside_web_reader(self):
        r_main = _run(self.root, "WebSearch", {"query": "test"})
        self.assertEqual(r_main.returncode, 2, r_main.stderr)
        r_other = _run(self.root, "WebFetch", {"url": "https://example.com"}, agent_type="worker")
        self.assertEqual(r_other.returncode, 2, r_other.stderr)

    def test_web_allowed_for_web_reader(self):
        r = _run(self.root, "WebFetch", {"url": "https://example.com"}, agent_type="web-reader")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_web_reader_write_confined_to_proposed(self):
        r_ok = _run(self.root, "Write", {"file_path": str(self.root / "proposed" / "note.md"), "content": "x"},
                    agent_type="web-reader")
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        for bad in ("wiki/raw/fake.md", "AGENTS.md", "docs/goals.md"):
            r_bad = _run(self.root, "Write", {"file_path": str(self.root / bad), "content": "x"},
                         agent_type="web-reader")
            self.assertEqual(r_bad.returncode, 2, f"expected block on {bad}: {r_bad.stderr}")


if __name__ == "__main__":
    unittest.main()
