"""Selftest for hooks/idle-dispatcher-nudge.py through its real entry point.

Branches: allow (no mandate; enough lines running, counting background tasks and tracked
runs; a subagent; a continuing stop), trigger (a mandate with fewer than two lines, once per
hour), bypass (HOOKS_QUIET=1, IDLE_DISPATCHER_NUDGE_OFF=1), failure (malformed input).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "idle-dispatcher-nudge.py"

FAKE_BG_RUN = """#!/usr/bin/env python3
import sys
print("running runs/x pid=1")
print("running runs/y pid=2")
print("2 running")
"""


def run(root, payload=None, raw=None, **env_extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("HOOKS_QUIET", "IDLE_DISPATCHER_NUDGE_OFF")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=data,
                          capture_output=True, text=True, env=env, timeout=60)


def stop(**extra):
    return {"hook_event_name": "Stop", "stop_hook_active": False, "session_id": "s1", **extra}


class IdleDispatcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self.tmp.name).resolve())

    def tearDown(self):
        self.tmp.cleanup()

    def mandate(self):
        d = Path(self.root) / "logs/state"
        d.mkdir(parents=True, exist_ok=True)
        (d / "standing-mandate.json").write_text(json.dumps(
            {"ts": "2026-01-01T09:00:00", "words": "I am away until tonight; keep it all running"}))

    def test_no_mandate_is_silent(self):
        self.assertEqual(run(self.root, stop()).returncode, 0)

    def test_mandate_and_idle_fires_once(self):
        self.mandate()
        r = run(self.root, stop(background_tasks=[]))
        self.assertEqual(r.returncode, 2)
        self.assertIn("keep it all running", r.stderr)
        self.assertIn("0 subagent(s), 0 tracked run(s)", r.stderr)
        self.assertEqual(run(self.root, stop()).returncode, 0, "once per mandate per hour")

    def test_enough_lines_running(self):
        self.mandate()
        self.assertEqual(run(self.root, stop(background_tasks=[{"id": "a"}, {"id": "b"}])).returncode, 0)

    def test_tracked_runs_counted(self):
        self.mandate()
        b = Path(self.root) / "bin"
        b.mkdir()
        (b / "bg-run").write_text(FAKE_BG_RUN)
        (Path(self.root) / "runs").mkdir()
        self.assertEqual(run(self.root, stop()).returncode, 0, "two tracked runs are two lines")

    def test_antigravity_open_dispatches_counted(self):
        self.mandate()
        d = Path(self.root) / "logs/state"
        d.mkdir(parents=True, exist_ok=True)
        brain = Path(self.root) / "brain"
        ag_tr = brain / "ag-main/.system_generated/logs/transcript_full.jsonl"
        ag_tr.parent.mkdir(parents=True)
        ag_tr.write_text("{}\n")
        c1 = brain / "child-1/.system_generated/logs/transcript_full.jsonl"
        c1.parent.mkdir(parents=True)
        c1.write_text("{}\n")
        import time as _t
        now = _t.time()
        rows = [
            {"ev": "sent", "id": "call_1", "session": "ag-main", "desc": "Line 1",
             "bg": True, "agent": "child-1", "epoch": now - 1200},
            {"ev": "sent", "id": "call_2", "session": "ag-main", "desc": "Line 2",
             "bg": True, "agent": "child-2", "epoch": now},
        ]
        (d / "dispatches-live.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "IDLE_DISPATCHER_NUDGE_OFF")}
        env["CLAUDE_PROJECT_DIR"] = self.root
        ag_stop = {"hookEventName": "Stop", "conversationId": "ag-main",
                   "rootConversationId": "ag-main", "cwd": self.root, "transcriptPath": str(ag_tr)}
        r1 = subprocess.run([sys.executable, str(HOOK), "--harness", "antigravity"],
                            input=json.dumps(ag_stop), capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual((r1.returncode, json.loads(r1.stdout)), (0, {}), "two active AG lines -> silent")
        # Once both finish, Stop nudges with decision=continue
        fin = [
            {"ev": "finished", "agent": "child-1", "session": "child-1"},
            {"ev": "finished", "agent": "child-2", "session": "child-2"},
        ]
        with open(d / "dispatches-live.jsonl", "a") as f:
            for r in fin:
                f.write(json.dumps(r) + "\n")
        r2 = subprocess.run([sys.executable, str(HOOK), "--harness", "antigravity"],
                            input=json.dumps(ag_stop), capture_output=True, text=True, env=env, timeout=60)
        out2 = json.loads(r2.stdout)
        self.assertEqual(out2.get("decision"), "continue", out2)
        self.assertIn("0 subagent(s), 0 tracked run(s)", out2.get("reason", ""))

    def test_quiet_for_subagent_continuing_or_bypassed(self):
        self.mandate()
        self.assertEqual(run(self.root, stop(agent_type="worker")).returncode, 0)
        self.assertEqual(run(self.root, stop(stop_hook_active=True)).returncode, 0)
        self.assertEqual(run(self.root, stop(), IDLE_DISPATCHER_NUDGE_OFF="1").returncode, 0)
        self.assertEqual(run(self.root, stop(), HOOKS_QUIET="1").returncode, 0)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="[1, 2")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
