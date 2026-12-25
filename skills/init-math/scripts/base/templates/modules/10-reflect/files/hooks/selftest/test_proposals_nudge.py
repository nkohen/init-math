"""Selftest for hooks/proposals-nudge.py through its real entry point.

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure; plus
the chat cases: two chats at once, a turn that did no work, a chat with only other chats'
proposals pending.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "proposals-nudge.py"


def stop(session="s1", active=False):
    return json.dumps({"hook_event_name": "Stop", "session_id": session, "cwd": "/tmp",
                       "stop_hook_active": active})


def proposal(pid, text, session="s1", **extra):
    rec = {"ts": "2026-10-21T10:00:00", "kind": "proposal", "id": pid, "source": "retro",
           "text": text, **extra}
    if session:
        rec["session"] = session
    return json.dumps(rec) + "\n"


class ProposalsNudge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "project.toml").write_text('[project]\nowner = "Ada"\n')
        (self.root / "logs" / "state").mkdir(parents=True)
        self.log = self.root / "logs" / "proposals.jsonl"
        self.log.touch()
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)

    def tearDown(self):
        self.tmp.cleanup()

    def queue(self, *lines):
        with open(self.log, "a") as f:
            f.write("".join(lines))

    def run_hook(self, stdin, env=None, harness="claude"):
        return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    def assertQuiet(self, r):
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    # 1. allow: nothing queued, everything decided, or already put to the owner
    def test_allow(self):
        self.assertQuiet(self.run_hook(stop()))
        self.queue(proposal("P1a2b", "public-only references"),
                   json.dumps({"kind": "decision", "of": "P1a2b", "decision": "no"}) + "\n")
        self.assertQuiet(self.run_hook(stop()))
        # the reply put it to the owner and ran `bin/journal --shown`: nothing to add
        self.queue(proposal("P3c4d", "a shorter brief template"))
        (self.root / "logs" / "state" / "proposals.shown").write_text("P3c4d\n")
        self.assertQuiet(self.run_hook(stop()))

    # 2. trigger: once, on the turn that queued it, naming only this chat's proposals
    def test_trigger_once_on_the_queuing_turn(self):
        self.queue(proposal("Pf0f0", "a proposal from another chat", session="s9"),
                   proposal("P1a2b", "public-only references in final papers"))
        r = self.run_hook(stop())
        self.assertEqual(r.returncode, 2)
        self.assertIn("This turn queued 1 workflow proposal(s) for Ada's decision", r.stderr)
        self.assertIn("P1a2b (retro): public-only references", r.stderr)
        self.assertIn("Your reply above stands as the answer", r.stderr)
        self.assertIn("bin/journal --shown P1a2b", r.stderr)
        self.assertNotIn("Pf0f0", r.stderr)
        # the continuation it caused, then later turns that did no work: quiet
        self.assertQuiet(self.run_hook(stop(active=True)))
        self.assertQuiet(self.run_hook(stop()))
        self.assertQuiet(self.run_hook(stop()))
        # a later turn queues another: only that one is named; Codex gets the JSON form
        self.queue(proposal("P9f9f", "lower the compaction limit"))
        r = self.run_hook(stop(), harness="codex")
        self.assertEqual(r.returncode, 0)
        reason = json.loads(r.stdout)["reason"]
        self.assertEqual(json.loads(r.stdout)["decision"], "block")
        self.assertIn("P9f9f", reason)
        self.assertNotIn("P1a2b", reason)

    # 2b. a no-work turn: a chat with pending, already-raised proposals and nothing new
    def test_no_work_turn(self):
        self.queue(proposal("P1a2b", "x"))
        self.assertEqual(self.run_hook(stop()).returncode, 2)
        for _ in range(3):  # e.g. a stray keystroke, a question answered, a proposal decided
            self.assertQuiet(self.run_hook(stop()))
        self.queue(json.dumps({"kind": "decision", "of": "P1a2b", "decision": "yes"}) + "\n")
        self.assertQuiet(self.run_hook(stop()))

    # 2c. a chat with only other chats' proposals pending: never reminded
    def test_only_other_chats_pending(self):
        self.queue(proposal("P1111", "from chat A", session="sA"),
                   proposal("P2222", "from a worker of chat A", session="sW", root_session="sA"),
                   proposal("P3333", "from before chats were recorded", session=None))
        for _ in range(2):
            self.assertQuiet(self.run_hook(stop(session="sB")))

    # 2d. two chats at once: each is told of its own proposal only, once
    def test_two_concurrent_chats(self):
        self.queue(proposal("P1111", "chat A's change", session="sA"))
        self.queue(proposal("P2222", "chat B's change", session="sB"))
        # a proposal queued by chat A's worker, tagged with A as its root
        self.queue(proposal("P3333", "A's worker's change", session="sW", root_session="sA"))
        # both chats stop at the same moment
        procs = [subprocess.Popen([sys.executable, str(HOOK), "--harness", h], text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=self.env)
                 for h in ("claude", "codex")]
        (oa, ea), (ob, eb) = (p.communicate(stop(session=s), timeout=30)
                              for p, s in zip(procs, ("sA", "sB")))
        ra = subprocess.CompletedProcess([], procs[0].returncode, oa, ea)
        rb = subprocess.CompletedProcess([], procs[1].returncode, ob, eb)
        self.assertEqual(ra.returncode, 2)
        self.assertIn("P1111", ra.stderr)
        self.assertIn("P3333", ra.stderr)
        self.assertNotIn("P2222", ra.stderr)
        reason = json.loads(rb.stdout)["reason"]
        self.assertIn("P2222", reason)
        self.assertNotIn("P1111", reason)
        self.assertNotIn("P3333", reason)
        # later stops in either chat: nothing new, nothing said
        self.assertQuiet(self.run_hook(stop(session="sA")))
        self.assertQuiet(self.run_hook(stop(session="sB")))
        # the hooks' state survived both chats writing it
        known = (self.root / "logs" / "state" / "proposals-nudge.known").read_text().split("\n")
        self.assertEqual(sorted(l for l in known if l),
                         ["sA P1111", "sA P3333", "sB P2222"])

    # 3. bypass: continuation turn (records, never fires later), HOOKS_QUIET, no session id
    def test_bypass(self):
        self.queue(proposal("P1a2b", "x"))
        self.assertQuiet(self.run_hook(stop(active=True)))
        self.assertQuiet(self.run_hook(stop()))  # queued in a continuation: not raised later
        self.queue(proposal("P5e5e", "y"))
        self.assertQuiet(self.run_hook(stop(), env={**self.env, "HOOKS_QUIET": "1"}))
        self.queue(proposal("P6f6f", "z", session=""))
        self.assertQuiet(self.run_hook(json.dumps({"hook_event_name": "Stop", "cwd": "/tmp"})))

    # 4. failure: fail open, loudly; a corrupt row is skipped, not fatal
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.log.write_text("not json\n" + proposal("P1a2b", "x"))
        self.assertEqual(self.run_hook(stop()).returncode, 2)
        self.queue(proposal("P7a7a", "y", session="s3"))
        (self.root / "project.toml").write_text("[project\n")
        r = self.run_hook(stop(session="s3"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        # the crash recorded nothing: once the file is fixed, the proposal is still raised
        (self.root / "project.toml").write_text('[project]\nowner = "Ada"\n')
        self.assertEqual(self.run_hook(stop(session="s3")).returncode, 2)


if __name__ == "__main__":
    unittest.main()
