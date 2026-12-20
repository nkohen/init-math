"""Selftest for hooks/delegation-nudge.py through its real entry point.

Branches: allow (under the limit; records, briefs and files outside the drafted-content
folders; a subagent), trigger (past 80 lines in one turn, once per turn, again in a new
turn), bypass (DELEGATION_OK=1, HOOKS_QUIET=1), failure (malformed input).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "delegation-nudge.py"


def run(root, payload=None, raw=None, **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "DELEGATION_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


def write(root, rel, n, prompt_id="p1", **extra):
    return {"hook_event_name": "PostToolUse", "tool_name": "Write", "prompt_id": prompt_id,
            "session_id": "s1",
            "tool_input": {"file_path": str(Path(root) / rel), "content": "line\n" * n}, **extra}


class Delegation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self.tmp.name).resolve())

    def tearDown(self):
        self.tmp.cleanup()

    def test_under_limit_then_past_it_once_per_turn(self):
        self.assertEqual(run(self.root, write(self.root, "wiki/concepts/x.md", 50)).returncode, 0)
        r = run(self.root, write(self.root, "writeups/paper/sec2.tex", 40))
        self.assertEqual(r.returncode, 2)
        self.assertIn("90 lines", r.stderr)
        self.assertEqual(run(self.root, write(self.root, "work/a/notes.md", 40)).returncode, 0,
                         "once per turn")
        self.assertEqual(run(self.root, write(self.root, "work/a/notes.md", 81, prompt_id="p2")).returncode, 2,
                         "a new turn counts afresh")

    def test_records_and_briefs_not_counted(self):
        for rel in ("work/a/README.md", "work/_index.md", "wiki/log.md", "wiki/conjectures/_index.md",
                    "work/a/scratch/brief-x.md", "notes/procedures.md", "work/a/check.py"):
            self.assertEqual(run(self.root, write(self.root, rel, 200)).returncode, 0, rel)

    def test_edit_counts_new_text(self):
        p = {"hook_event_name": "PostToolUse", "tool_name": "Edit", "prompt_id": "p3",
             "tool_input": {"file_path": str(Path(self.root) / "wiki/a.md"),
                            "old_string": "x", "new_string": "y\n" * 90}}
        self.assertEqual(run(self.root, p).returncode, 2)

    def test_subagent_and_bypass(self):
        self.assertEqual(run(self.root, write(self.root, "wiki/a.md", 200, agent_id="w1",
                                              agent_type="worker")).returncode, 0)
        self.assertEqual(run(self.root, write(self.root, "wiki/a.md", 200), DELEGATION_OK="1").returncode, 0)
        self.assertEqual(run(self.root, write(self.root, "wiki/a.md", 200), HOOKS_QUIET="1").returncode, 0)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="[1, 2")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())

    def test_antigravity_write_and_edit_queue_nudge(self):
        p = {"hookEventName": "PostToolUse", "conversationId": "ag-del-1", "cwd": self.root,
             "toolCall": {"name": "write_file",
                          "args": {"Path": str(Path(self.root) / "wiki/ag.md"),
                                   "Content": "line\n" * 85, "Overwrite": True}}}
        env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "DELEGATION_OK")}
        env["CLAUDE_PROJECT_DIR"] = self.root
        r = subprocess.run([sys.executable, str(HOOK), "--harness", "antigravity"],
                           input=json.dumps(p), capture_output=True, text=True,
                           env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout), {})
        pending = Path(self.root) / "logs/state/pending/ag-del-1.jsonl"
        self.assertTrue(pending.is_file())
        self.assertIn("85 lines", pending.read_text())


if __name__ == "__main__":
    unittest.main()
