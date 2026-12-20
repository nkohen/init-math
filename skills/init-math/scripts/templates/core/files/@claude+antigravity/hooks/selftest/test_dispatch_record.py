"""Selftest for hooks/dispatch-record.py through its real entry point, and for the reading
side in hooks/_dispatch_state.py (open dispatches, unnamed briefs, peer sessions, bin/status).

Branches: trigger (each event writes its row), allow (a subagent's own dispatch writes
nothing), bypass (none: it only records), failure (malformed input fails open, loudly).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
HOOK = HOOKS / "dispatch-record.py"
sys.path.insert(0, str(HOOKS))
import _dispatch_state as ds  # noqa: E402


def run(root, payload=None, raw=None, harness="claude"):
    env = {k: v for k, v in os.environ.items() if k != "HOOKS_QUIET"}
    env["CLAUDE_PROJECT_DIR"] = root
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


def spawn(event, tid, desc, bg=False, session="s1", prompt="Do it.", **extra):
    p = {"hook_event_name": event, "tool_name": "Agent", "tool_use_id": tid,
         "session_id": session,
         "tool_input": {"description": desc, "prompt": prompt, "run_in_background": bg,
                        "subagent_type": "worker"}}
    p.update(extra)
    return p


class DispatchRecord(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self.tmp.name).resolve())

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        p = Path(self.root) / "logs/state" / ds.LIVE
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def test_foreground_sent_then_returned(self):
        (Path(self.root) / "work/a/scratch").mkdir(parents=True)
        (Path(self.root) / "work/a/scratch/brief-lemma.md").write_text("Prove it.\n")
        self.assertEqual(run(self.root, spawn("PreToolUse", "t1", "Prove lemma 2",
                                              prompt="brief: work/a/scratch/brief-lemma.md")).returncode, 0)
        r = self.rows()
        self.assertEqual([x["ev"] for x in r], ["sent"])
        self.assertEqual(r[0]["briefs"], ["work/a/scratch/brief-lemma.md"])
        self.assertFalse(r[0]["bg"])
        run(self.root, spawn("PostToolUse", "t1", "Prove lemma 2"))
        self.assertEqual(self.rows()[-1], {**self.rows()[-1], "ev": "returned", "id": "t1"})
        self.assertEqual(ds.dispatches(self.root, "s1"), [])
        self.assertEqual(ds.dispatches(self.root, "s2"), [])

    def test_background_recorded_once_started_and_closed_when_it_stops(self):
        run(self.root, spawn("PreToolUse", "t2", "Scout sources", bg=True))
        self.assertEqual(self.rows(), [], "a background call another hook may refuse is not written yet")
        run(self.root, spawn("PostToolUse", "t2", "Scout sources", bg=True,
                             tool_response={"status": "async_launched", "agentId": "a1b2c3d4e5"}))
        r = self.rows()
        self.assertEqual((r[0]["ev"], r[0]["agent"], r[0]["bg"]), ("sent", "a1b2c3d4e5", True))
        # An earlier session's open background dispatch is lost.
        lost = ds.dispatches(self.root, "s9")
        self.assertEqual([(d["desc"], d["state"]) for d in lost], [("Scout sources", "lost")])
        # This session, just sent: starting.
        self.assertEqual(ds.dispatches(self.root, "s1")[0]["state"], "starting")
        run(self.root, {"hook_event_name": "SubagentStop", "agent_id": "a1b2c3d4e5",
                        "agent_type": "worker", "session_id": "s1"})
        self.assertEqual(ds.dispatches(self.root, "s9"), [])

    def test_running_agent_from_the_transcript(self):
        tr = Path(self.root) / "t.jsonl"
        tr.write_text("{}\n")
        sub = Path(self.root) / "t" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-zz11.meta.json").write_text(json.dumps({"description": "Sweep n<=50"}))
        (sub / "agent-zz11.jsonl").write_text("{}\n")
        (sub / "agent-old1.meta.json").write_text(json.dumps({"description": "Done", "finished": True}))
        (sub / "agent-old1.jsonl").write_text("{}\n")
        self.assertEqual(ds.running_subagents(str(tr)), [("zz11", "Sweep n<=50")])
        ds.record(self.root, {"ev": "sent", "id": "t3", "session": "s1", "desc": "Sweep n<=50",
                              "bg": True, "agent": "", "epoch": time.time() - 3000})
        ds.record(self.root, {"ev": "sent", "id": "t4", "session": "s1", "desc": "Done",
                              "bg": True, "agent": "", "epoch": time.time() - 3000})
        got = {d["desc"]: d["state"] for d in ds.dispatches(self.root, "s1", str(tr))}
        self.assertEqual(got, {"Sweep n<=50": "running"}, "matched by description; finished dropped")

    def test_running_antigravity_agent_from_sibling_transcript(self):
        brain = Path(self.root) / "brain"
        ag_tr = brain / "ag-main/.system_generated/logs/transcript_full.jsonl"
        ag_tr.parent.mkdir(parents=True)
        ag_tr.write_text("{}\n")
        c_live = brain / "ag-live/.system_generated/logs/transcript_full.jsonl"
        c_live.parent.mkdir(parents=True)
        c_live.write_text("{}\n")
        c_done = brain / "ag-done/.system_generated/logs/transcript_full.jsonl"
        c_done.parent.mkdir(parents=True)
        c_done.write_text("{}\n")
        old = time.time() - 3000
        ds.record(self.root, {"ev": "sent", "id": "t3a", "session": "ag-main", "desc": "Active AG",
                              "bg": True, "agent": "ag-live", "epoch": old})
        ds.record(self.root, {"ev": "sent", "id": "t3b", "session": "ag-main", "desc": "Done AG",
                              "bg": True, "agent": "ag-done", "epoch": old})
        ds.record(self.root, {"ev": "finished", "agent": "ag-done", "session": "ag-done"})
        self.assertEqual(ds.running_subagents(str(ag_tr), root=self.root), [("ag-live", "Active AG")])
        got = {d["desc"]: d["state"] for d in ds.dispatches(self.root, "ag-main", str(ag_tr))}
        self.assertEqual(got, {"Active AG": "running"})

    def test_refused_foreground_call_is_not_open(self):
        run(self.root, spawn("PreToolUse", "t5", "Check C001"))     # refused by another hook
        run(self.root, spawn("PreToolUse", "t6", "Check C001"))     # re-issued
        run(self.root, spawn("PostToolUse", "t6", "Check C001"))
        self.assertEqual(ds.dispatches(self.root, "s1"), [])
        self.assertEqual(ds.dispatches(self.root, "s2"), [])
        run(self.root, spawn("PreToolUse", "t7", "Cut off", session="s0"))
        self.assertEqual([d["desc"] for d in ds.dispatches(self.root, "s2")], ["Cut off"])

    def test_subagent_dispatch_ignored(self):
        run(self.root, spawn("PreToolUse", "t8", "Nested", agent_id="sub1"))
        self.assertEqual(self.rows(), [])

    def test_unnamed_briefs_and_peers(self):
        d = Path(self.root) / "work/a/scratch"
        d.mkdir(parents=True)
        (d / "brief-one.md").write_text("x")
        (d / "brief-two.md").write_text("x")
        (d / "notes.md").write_text("x")
        run(self.root, spawn("PreToolUse", "t9", "One", prompt="Read work/a/scratch/brief-one.md and act."))
        self.assertEqual(ds.undispatched_briefs(self.root), ["work/a/scratch/brief-two.md"])
        ds.note_session(self.root, "s1")
        ds.note_session(self.root, "s2")
        self.assertEqual([p[0] for p in ds.peers(self.root, "s1")], ["s2"])

    def test_status_shows_mandate_and_open_dispatches(self):
        status = HOOKS.parent / "bin" / "status"
        if not status.is_file():
            self.skipTest("bin/status not emitted")
        (Path(self.root) / "hooks").symlink_to(HOOKS)
        (Path(self.root) / "logs/state").mkdir(parents=True, exist_ok=True)
        (Path(self.root) / "logs/state" / ds.MANDATE).write_text(json.dumps(
            {"ts": "2026-01-01T09:00:00", "words": "keep every line running"}))
        ds.record(self.root, {"ev": "sent", "id": "t10", "session": "s0", "desc": "Long sweep",
                              "bg": True, "agent": "q1"})
        r = subprocess.run([sys.executable, str(status), "--root", self.root], capture_output=True,
                           text=True, timeout=60)
        self.assertIn("keep every line running", r.stdout)
        self.assertIn("dispatched, not seen to finish", r.stdout)
        self.assertIn("Long sweep", r.stdout)

    def test_antigravity_swarm_add_background_recorded_and_closed(self):
        pre = {
            "hookEventName": "PreToolUse", "conversationId": "ag-main", "rootConversationId": "ag-main",
            "cwd": self.root,
            "toolCall": {"id": "call_sw1", "name": "swarm", "args": {
                "action": "add", "name": "proof-referee-1", "brief": "Check work/p.md",
            }},
        }
        self.assertEqual(run(self.root, pre, harness="antigravity").returncode, 0)
        self.assertEqual(self.rows(), [], "swarm(add) is background so PreToolUse must not write sent yet")
        post = {**pre, "hookEventName": "PostToolUse",
                "result": json.dumps({"conversationId": "ag-child-999"})}
        self.assertEqual(run(self.root, post, harness="antigravity").returncode, 0)
        r = self.rows()
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0]["ev"], r[0]["bg"], r[0]["agent"], r[0]["type"], r[0]["desc"]),
                         ("sent", True, "ag-child-999", "proof-referee", "proof-referee-1"))
        # Non-add swarm action is ignored.
        status_ev = {
            "hookEventName": "PostToolUse", "conversationId": "ag-main", "rootConversationId": "ag-main",
            "cwd": self.root, "toolCall": {"id": "call_sw2", "name": "swarm", "args": {"action": "status"}},
        }
        self.assertEqual(run(self.root, status_ev, harness="antigravity").returncode, 0)
        self.assertEqual(len(self.rows()), 1)
        # Child Stop closes it via SubagentStop.
        stop = {"hookEventName": "Stop", "conversationId": "ag-child-999", "rootConversationId": "ag-main",
                "cwd": self.root, "last_assistant_message": "CLEAN"}
        self.assertEqual(run(self.root, stop, harness="antigravity").returncode, 0)
        self.assertEqual(ds.dispatches(self.root, "ag-main"), [])

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="[1, 2")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
