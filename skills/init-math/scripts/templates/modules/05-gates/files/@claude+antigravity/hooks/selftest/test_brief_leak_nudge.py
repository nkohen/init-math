"""Selftest for hooks/brief-leak-nudge.py through its real entry point.

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "brief-leak-nudge.py"


def spawn(agent, prompt):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent", "cwd": "/tmp",
                       "tool_input": {"subagent_type": agent, "prompt": prompt}})


class BriefLeakNudge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "work" / "x" / "scratch").mkdir(parents=True)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        for k in ("HOOKS_QUIET", "BRIEF_LEAK_OK"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin, env=None):
        return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    # 1. allow: clean briefs, ordinary words, evidence entries, verdict options, other agents
    def test_allow(self):
        for payload in (
                spawn("claim-auditor", "FILE: work/x/a.md\nCLAIM: every x is y."),
                spawn("proof-referee", "Review work/x/a.md. The proof is axiom-clean; a sound "
                                       "argument for Lemma 2; credence: 0.6 is the owner's."),
                spawn("red-team", "Attack C004.\n- 2026-10-01 · red-team · result: SURVIVED — n<9"),
                spawn("claim-auditor", "LAST LOOK. Answer SOUND or OVER-CLAIMED."),
                spawn("worker", "The auditor found it SOUND; now write it up.")):
            r = self.run_hook(payload)
            self.assertEqual((r.returncode, r.stderr), (0, ""), payload)

    # 2. trigger: each leak refuses once, then the same dispatch proceeds
    def test_trigger(self):
        for i, (agent, prompt) in enumerate((
                ("red-team", "Re-review work/x/a.md; the claim-auditor found it SOUND."),
                ("claim-auditor", "Audit work/x/a.md. Worker return: CREDENCE NOW: 0.9"),
                ("proof-referee", "Review work/x/a.md, which already passed review last week."),
                ("claim-auditor", "Audit it; the author believes the bound is sharp."))):
            p = spawn(agent, prompt + f" ({i})")
            r = self.run_hook(p)
            self.assertEqual(r.returncode, 2, prompt)
            self.assertIn(agent, r.stderr)
            self.assertEqual(self.run_hook(p).returncode, 0, prompt)
        self.assertTrue((self.root / "logs" / "nudges.jsonl").exists())

    def test_brief_file_read(self):
        (self.root / "work" / "x" / "scratch" / "brief.md").write_text(
            "FILE: work/x/a.md\nThe previous round was CLEAN.\n")
        r = self.run_hook(spawn("proof-referee", "brief: work/x/scratch/brief.md"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("CLEAN", r.stderr)

    # a verbatim quote of the text under review is the document's wording, not its history
    def test_verbatim_quote(self):
        for prompt in ('FILE: work/x/a.md\nCLAIM: "the signer reuses the nonce of the previous round"',
                       "FILE: work/x/a.md\n> In the previous round each party has already checked its share.",
                       "Audit work/x/a.md; it says \u201cas held up in the previous round\u201d at line 4."):
            r = self.run_hook(spawn("claim-auditor", prompt))
            self.assertEqual((r.returncode, r.stderr), (0, ""), prompt)
        self.assertEqual(self.run_hook(spawn("claim-auditor", "Audit work/x/a.md; the previous round "
                                             "said \"fine\".")).returncode, 2)

    # G11: the files the brief points the reviewer at are checked by name and by content
    def test_pointed_files(self):
        x = self.root / "work" / "x"
        (x / "a.md").write_text("Lemma 2. Every x is y.\n- 2026-10-01 · red-team · result: SURVIVED\n")
        (x / "README.md").write_text("Author check.\nauthor-miss: the base case (2026-10-02)\n")
        (x / "handback.md").write_text("ARGUED ...\nCREDENCE NOW: likely, because n<9 holds\n")
        (x / "review-1.md").write_text("Reviewed: work/x/a.md\nVerdict: SOUND\n")
        (self.root / ".gates").mkdir()
        (self.root / ".gates" / "stamps.jsonl").write_text("{}\n")
        r = self.run_hook(spawn("claim-auditor", "FILE: work/x/a.md\nCLAIM: every x is y."))
        self.assertEqual((r.returncode, r.stderr), (0, ""))   # recorded evidence entries stay
        for i, (pointed, what) in enumerate((("work/x/README.md", "author-miss"),
                                             ("work/x/handback.md", "CREDENCE NOW"),
                                             ("work/x/review-1.md", "Verdict"),
                                             (".gates/stamps.jsonl", "review log"))):
            p = spawn("proof-referee", f"FILE: work/x/a.md\nSee also {pointed} ({i}).")
            r = self.run_hook(p)
            self.assertEqual(r.returncode, 2, pointed)
            self.assertIn(pointed, r.stderr)
            self.assertIn(what, r.stderr)
        # a brief file outside the project (a scratchpad) is read, and so is what it points at
        out = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(out))
        (out / "brief-ref.md").write_text("FILE: work/x/a.md\nContext: work/x/handback.md\n")
        r = self.run_hook(spawn("red-team", f"brief: {out / 'brief-ref.md'}"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("work/x/handback.md", r.stderr)

    def test_project_verdicts(self):
        (self.root / "project.toml").write_text('[gates.verdicts]\nclaim-auditor = ["OK"]\n')
        r = self.run_hook(spawn("red-team", "The auditor said OK."))
        self.assertEqual(r.returncode, 2)

    def test_charter_paths_skipped(self):
        for rel, body in (
                (".agents/plugins/demo-agents/agents/claim-auditor.md", "Verdict: SOUND\n"),
                (".claude/agents/proof-referee.md", "Verdict: CLEAN\n"),
                (".codex/agents/red-team.md", "Verdict: SURVIVED\n"),
        ):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)
        for agent, rel in (
                ("claim-auditor", ".agents/plugins/demo-agents/agents/claim-auditor.md"),
                ("proof-referee", ".claude/agents/proof-referee.md"),
                ("red-team", ".codex/agents/red-team.md"),
        ):
            r = self.run_hook(spawn(agent, f"Read {rel} first.\nFILE: work/x/a.md\nCLAIM: every x is y."))
            self.assertEqual((r.returncode, r.stderr), (0, ""), rel)

        def swarm_add(brief):
            return json.dumps({
                "hookEventName": "PreToolUse",
                "cwd": str(self.root),
                "toolCall": {
                    "name": "swarm",
                    "args": {
                        "action": "add",
                        "name": "claim-auditor",
                        "model": "other-strong",
                        "workspace": "inherit",
                        "brief": brief,
                    },
                },
            })

        def run_ag(stdin):
            return subprocess.run(
                [sys.executable, str(HOOK), "--harness", "antigravity"],
                input=stdin, capture_output=True, text=True, env=self.env, timeout=30,
            )

        r_ag = run_ag(swarm_add(
            "Read .agents/plugins/demo-agents/agents/claim-auditor.md first.\n"
            "FILE: work/x/a.md\nCLAIM: every x is y."
        ))
        self.assertEqual((r_ag.returncode, r_ag.stdout, r_ag.stderr), (0, "", ""))

        (self.root / "work" / "x" / "review-1.md").write_text("Reviewed: work/x/a.md\nVerdict: SOUND\n")
        both_cl = (
            "Read .agents/plugins/demo-agents/agents/claim-auditor.md first.\n"
            "FILE: work/x/a.md\nSee also work/x/review-1.md."
        )
        r_cl_both = self.run_hook(spawn("claim-auditor", both_cl))
        self.assertEqual(r_cl_both.returncode, 2)
        self.assertIn("work/x/review-1.md", r_cl_both.stderr)
        self.assertNotIn("demo-agents", r_cl_both.stderr)

        (self.root / "work" / "x" / "review-2.md").write_text("Reviewed: work/x/a.md\nVerdict: SOUND\n")
        both_ag = (
            "Read .agents/plugins/demo-agents/agents/claim-auditor.md first.\n"
            "FILE: work/x/a.md\nSee also work/x/review-2.md."
        )
        r_ag_both = run_ag(swarm_add(both_ag))
        self.assertEqual(r_ag_both.returncode, 0)
        res = json.loads(r_ag_both.stdout)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("work/x/review-2.md", res["reason"])
        self.assertNotIn("demo-agents", res["reason"])

    # 3. bypass: env switches
    def test_bypass(self):
        p = spawn("red-team", "It was SOUND before.")
        for extra in ({"BRIEF_LEAK_OK": "1"}, {"HOOKS_QUIET": "1"}):
            r = self.run_hook(p, env={**self.env, **extra})
            self.assertEqual(r.returncode, 0)

    # 4. failure: malformed input fails open, loudly
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)


if __name__ == "__main__":
    unittest.main()
