"""Selftest for hooks/coordinator-context.py through its real entry point.

Branches (docs/discipline/hook-authoring.md): trigger (the main session gets each part, and
with --procedures the owner's standing procedures), allow (a subagent, a part past the end,
or a procedures file with no procedure lines gets nothing), bypass (none: HOOKS_QUIET=1 does
not silence it), failure (a missing file is reported, not skipped).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "coordinator-context.py"
spec = importlib.util.spec_from_file_location("coordinator_context", HOOK)
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)


def doc(n_sections, size):
    return "# Coordinator rules\n\nIntro.\n\n" + "".join(
        f"## Section {i}\n\n" + ("- a rule about something.\n" * (size // 26)) + "\n"
        for i in range(n_sections))


class CoordinatorContext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root), "HOOKS_QUIET": "1"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, part, payload=None):
        payload = payload or {"hook_event_name": "SessionStart", "source": "compact",
                              "cwd": str(self.root), "session_id": "s1"}
        args = {"procedures": ["--procedures"], "dispatch": ["--dispatch"],
                "prompt": ["--prompt"]}.get(part, ["--part", str(part)])
        r = subprocess.run([sys.executable, str(HOOK), "--harness", "claude", *args],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else None

    def start(self, source, session="s1"):
        return {"hook_event_name": "SessionStart", "source": source, "cwd": str(self.root),
                "session_id": session}

    def mandate(self):
        d = self.root / "logs/state"
        d.mkdir(parents=True, exist_ok=True)
        (d / "standing-mandate.json").write_text(json.dumps(
            {"ts": "2026-01-01T09:00:00", "words": "away all day; keep it running"}))

    def lost_dispatch(self):
        d = self.root / "logs/state"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "dispatches-live.jsonl", "a") as f:
            f.write(json.dumps({"ev": "sent", "id": "t1", "session": "s0", "desc": "Sweep n<=50",
                                "bg": True, "agent": "a1", "epoch": __import__("time").time() - 60,
                                "ts": "2026-01-01T10:00:00"}) + "\n")

    def test_parts_rejoin_and_fit(self):
        for text in (doc(3, 500), doc(12, 2000), doc(1, 30000)):
            ps = cc.parts(text, 8800)
            self.assertEqual("".join(ps), text)
            self.assertTrue(all(len(p) <= 8800 for p in ps))

    def test_main_session_gets_every_part_even_when_quiet(self):
        text = doc(10, 1500)
        (self.root / "COORDINATOR.md").write_text(text)
        got = [self.run_hook(k) for k in (1, 2, 3)]
        n = len(cc.parts(text, cc.LIMIT - 200))
        self.assertEqual(n, 2)
        self.assertIn("part 1 of 2", got[0])
        self.assertIsNone(got[2])
        self.assertTrue(all(len(g) <= cc.LIMIT for g in got if g))
        self.assertIn("## Section 9", got[1])

    def test_too_long_points_to_the_rest(self):
        (self.root / "COORDINATOR.md").write_text(doc(30, 1500))
        last = self.run_hook(cc.PARTS)
        self.assertIn("continues past what a hook can show", last)

    def test_subagent_gets_nothing(self):
        (self.root / "COORDINATOR.md").write_text(doc(2, 100))
        self.assertIsNone(self.run_hook(1, {"hook_event_name": "SessionStart", "agent_type": "worker",
                                            "cwd": str(self.root), "session_id": "s2"}))

    def test_procedures_printed_when_there_are_some(self):
        notes = self.root / "notes"
        notes.mkdir()
        empty = ("# Standing procedures\n\nIntro.\n\n    - <when>: <what> (added YYYY-MM-DD)\n\n"
                 "## Computation\n\n## Proofs and write-ups\n\n## Reporting\n")
        (notes / "procedures.md").write_text(empty)
        self.assertIsNone(self.run_hook("procedures"))  # the fresh template: nothing to show
        (notes / "procedures.md").write_text(empty.replace(
            "## Proofs and write-ups\n", "## Proofs and write-ups\n\n- every proof: state the "
            "strategy in one line first (added 2026-01-02)\n"))
        got = self.run_hook("procedures")
        self.assertIn("standing procedures", got)
        self.assertIn("## Proofs and write-ups", got)
        self.assertIn("state the strategy", got)
        self.assertNotIn("## Computation", got)  # empty sections are left out
        self.assertNotIn("Intro.", got)
        self.assertIsNone(self.run_hook("procedures", {"hook_event_name": "SessionStart",
                                                       "agent_type": "worker",
                                                       "cwd": str(self.root), "session_id": "s3"}))
        long = empty.replace("## Reporting\n", "## Reporting\n" + "- a long procedure line.\n" * 900)
        (notes / "procedures.md").write_text(long)
        got = self.run_hook("procedures")
        self.assertLessEqual(len(got), cc.LIMIT)
        self.assertIn("continues: read the rest", got)

    def test_standing_views_printed_with_the_procedures(self):
        notes = self.root / "notes"
        notes.mkdir()
        (notes / "standing-views.md").write_text(
            "# Standing views\n\nIntro.\n\n    - YYYY-MM-DD, <topic>: \"<their words>\"\n\n## Views\n")
        self.assertIsNone(self.run_hook("procedures"))  # the fresh template: nothing to show
        with open(notes / "standing-views.md", "a") as f:
            f.write('- 2026-01-03, fetching sources: "never pay for a paper; ask me"\n')
        got = self.run_hook("procedures")
        self.assertIn("standing views", got)
        self.assertIn("never pay for a paper", got)
        self.assertNotIn("<topic>", got)

    def test_procedures_missing_is_silent(self):
        self.assertIsNone(self.run_hook("procedures"))  # bin/selftest reports a missing file

    def test_dispatch_quiet_on_a_fresh_start(self):
        self.assertIsNone(self.run_hook("dispatch", self.start("startup")))

    def test_dispatch_lists_mandate_and_lost_dispatches(self):
        self.mandate()
        self.lost_dispatch()
        got = self.run_hook("dispatch", self.start("startup"))
        self.assertIn("away all day; keep it running", got)
        self.assertIn("Dispatches not seen to finish (1", got)
        self.assertIn("Sweep n<=50", got)
        self.assertNotIn("summary is not the record", got)

    def test_after_a_summary_reread_and_status(self):
        (self.root / "bin").mkdir()
        (self.root / "bin/status").write_text("import sys\nprint('Waiting for you:\\n  N1 pick a route')\n")
        (self.root / "work").mkdir()
        (self.root / "work/_index.md").write_text("# Work\n")
        got = self.run_hook("dispatch", self.start("compact"))
        self.assertIn("A summary is not the record", got)
        self.assertIn("work/_index.md", got)
        self.assertIn("N1 pick a route", got)

    def test_after_a_summary_names_active_work_readmes(self):
        (self.root / "work/ledger").mkdir(parents=True)
        (self.root / "work/ledger/README.md").write_text("---\nstatus: active\n---\n# ledger\n")
        (self.root / "work/old").mkdir()
        (self.root / "work/old/README.md").write_text("---\nstatus: done\n---\n# old\n")
        got = self.run_hook("dispatch", self.start("compact"))
        self.assertIn("work/ledger/README.md (the plan and RESUME HERE", got)
        self.assertNotIn("work/old/README.md", got)

    def test_peer_session_noticed(self):
        self.run_hook("dispatch", self.start("startup", "s0"))
        self.mandate()
        got = self.run_hook("dispatch", self.start("startup", "s1"))
        self.assertIn("Another main session worked in this checkout", got)

    def test_prompt_mandate_reminder_and_lost_once(self):
        p = {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": str(self.root),
             "prompt": "I'm away for the evening, act as a dispatcher."}
        self.assertIn("bin/mandate on", self.run_hook("prompt", p))
        self.mandate()
        self.assertIsNone(self.run_hook("prompt", p), "recorded already: no reminder")
        self.lost_dispatch()
        got = self.run_hook("prompt", dict(p, prompt="continue"))
        self.assertIn("Sweep n<=50", got)
        self.assertIsNone(self.run_hook("prompt", dict(p, prompt="continue")), "once per set")

    def test_dispatch_and_prompt_skip_subagents(self):
        self.mandate()
        self.assertIsNone(self.run_hook("dispatch", dict(self.start("startup"), agent_type="worker")))

    def test_missing_file_is_reported(self):
        self.assertIn("is missing", self.run_hook(1))
        self.assertIsNone(self.run_hook(2))

    def test_antigravity_inject_steps_and_compaction(self):
        (self.root / "COORDINATOR.md").write_text(doc(3, 400))
        def run_ag(payload, *args):
            r = subprocess.run([sys.executable, str(HOOK), "--harness", "antigravity", *args],
                               input=json.dumps(payload), capture_output=True, text=True,
                               env=self.env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout) if r.stdout.strip() else None

        res = run_ag({"hookEventName": "SessionStart", "conversationId": "c1", "cwd": str(self.root)},
                     "--part", "1")
        self.assertIn("injectSteps", res)
        self.assertIn("part 1 of 1", res["injectSteps"][0]["systemMessage"]["systemMessage"])

        # PreInvocation: record initialNumSteps=10 on invocationNum=0, skip mandate check on invocationNum>0
        p0 = {"hookEventName": "PreInvocation", "conversationId": "c1", "cwd": str(self.root),
              "initialNumSteps": 10, "invocationNum": 0,
              "lastUserInput": "I'm away for the evening, act as a dispatcher."}
        res0 = run_ag(p0, "--prompt")
        self.assertIn("bin/mandate on", res0["injectSteps"][0]["systemMessage"]["systemMessage"])

        # invocationNum > 0 with initialNumSteps >= prev emits nothing (empty allow `{}`)
        p1 = {"hookEventName": "PreInvocation", "conversationId": "c1", "cwd": str(self.root),
              "initialNumSteps": 12, "invocationNum": 1,
              "lastUserInput": "I'm away for the evening, act as a dispatcher."}
        self.assertEqual(run_ag(p1, "--prompt"), {})

        # initialNumSteps dropping triggers compaction re-injection even when invocationNum > 0
        p2 = {"hookEventName": "PreInvocation", "conversationId": "c1", "cwd": str(self.root),
              "initialNumSteps": 3, "invocationNum": 1, "lastUserInput": "continue"}
        res2 = run_ag(p2, "--prompt")
        self.assertIsNotNone(res2)
        joined = "\n".join(s["systemMessage"]["systemMessage"] for s in res2["injectSteps"])
        self.assertIn("The coordinator's rules", joined)
        self.assertIn("summarized or resumed", joined)


if __name__ == "__main__":
    unittest.main()
