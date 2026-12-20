"""Selftest for hooks/agent-brief-lint.py, through its real entry point."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "agent-brief-lint.py"
PLAN_CHECK = Path(__file__).resolve().parents[2] / "bin" / "plan-check"
PLAN = """# Plan: every widget is round

## Goal

Every widget of rank at least 2 is round.

## Steps

### 1. Base case
statement: every widget of rank 2 is round.
uses: []

### 2. Lifting
statement: a widget whose quotient of rank one less is round is round.
uses: [1]

## Assembly

uses: [1, 2]
Induction on the rank: step 1 is the base case and step 2 is the inductive step.
"""
CRIT = """# Self-critique of plan.md

key: [2]

## As hard as the goal?

- 2: no, because it is about one quotient map and not about every rank.
"""


def run(root, payload=None, raw=None, **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "AGENT_BRIEF_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


def spawn(prompt, agent="worker"):
    return {"hook_event_name": "PreToolUse", "tool_name": "Agent",
            "tool_input": {"subagent_type": agent, "prompt": prompt}}


PROOF = "Sub-goal: prove that every 3-regular graph on 8 vertices has a perfect matching.\n"
RECORD = "wiki/known-results/family-regular-graphs.md"


class AgentBriefLint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_allow_clean_brief(self):
        r = run(self.root, spawn("Prove lemma 3 in notes/lemmas.md; validate on n = 5 and return."))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_allow_compliant_brief(self):
        r = run(self.root, spawn("Validate on n = 5 and return the command; I will run the full "
                                 "sweep. Do not run it in the background."))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_allow_other_tool(self):
        r = run(self.root, {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                            "tool_input": {"command": "echo run the full sweep yourself"}})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_trigger_then_reissue_proceeds(self):
        p = spawn("Build the driver, then run the full sweep yourself and report the table.")
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("agent-brief-lint", r.stderr)
        self.assertIn("RETURN the exact run command", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_trigger_timing_probe(self):
        r = run(self.root, spawn("First, time a few representative cases to project the cost."))
        self.assertEqual(r.returncode, 2)

    def test_allow_noun_phrase_and_reviewers(self):
        # "time parameters" is a noun phrase; a review agent runs no job at all
        r = run(self.root, spawn("Check that the time parameters of Lemma 4 match Theorem 2.",
                                 agent="general-purpose"))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run(self.root, spawn("Read the reduction; time the cases it lists against Table 1.",
                                 agent="cold-reader"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(run(self.root, spawn("Time representative runs first.")).returncode, 2)

    def test_brief_file_and_reworded_reissue(self):
        d = Path(self.root) / "scratch"
        d.mkdir()
        (d / "brief-sweep.md").write_text("Build the driver, then run the full sweep yourself.\n")
        p = spawn("Read and follow scratch/brief-sweep.md")
        p["session_id"] = "s1"
        self.assertEqual(run(self.root, p).returncode, 2)
        p["tool_input"]["prompt"] = "Please read and follow scratch/brief-sweep.md, then report."
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_bypass(self):
        r = run(self.root, spawn("Run the full sweep yourself."), AGENT_BRIEF_OK="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    # The known-results field: checked only when the project has wiki/known-results/.
    def known_results(self):
        (Path(self.root) / "wiki/known-results").mkdir(parents=True)

    def test_known_results_missing_triggers_then_reissue_proceeds(self):
        self.known_results()
        p = spawn(PROOF)
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Known-results checked:", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_known_results_none_relevant_allows(self):
        self.known_results()
        r = run(self.root, spawn("Known-results checked: none relevant\n" + PROOF))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_known_results_record_cited_allows(self):
        self.known_results()
        for line in (f"Known-results checked: {RECORD} R2 covers it: cite, don't re-prove.",
                     f"- **Known-results checked:** {RECORD} R2\n  (re-prove it: the reason is "
                     "that the owner wants a constructive proof)"):
            with self.subTest(line):
                r = run(self.root, spawn(line + "\n" + PROOF))
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_known_results_record_without_disposition_triggers(self):
        self.known_results()
        r = run(self.root, spawn(f"Known-results checked: {RECORD} R2\n" + PROOF))
        self.assertEqual(r.returncode, 2)
        self.assertIn("cite, don't", r.stderr)

    def test_known_results_unfilled_placeholder_triggers(self):
        self.known_results()
        r = run(self.root, spawn('Known-results checked: <records consulted, or "none relevant">\n'
                                 + PROOF))
        self.assertEqual(r.returncode, 2)

    def test_known_results_scope(self):
        """Not checked without the catalog, for reviewers and searches, or for a general
        agent's brief that asks for no proof or brick."""
        r = run(self.root, spawn(PROOF))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.known_results()
        for agent, prompt in (("lit-search", PROOF), ("claim-auditor", PROOF),
                              ("general-purpose", "Summarize the notes in work/x/ in five lines.")):
            with self.subTest(agent):
                r = run(self.root, spawn(prompt, agent))
                self.assertEqual(r.returncode, 0, r.stderr)
        r = run(self.root, spawn(PROOF, "general-purpose"))
        self.assertEqual(r.returncode, 2)

    def test_known_results_bypass(self):
        self.known_results()
        r = run(self.root, spawn(PROOF), AGENT_BRIEF_OK="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    # CITED: each relied-on result's statement is pasted into a reviewer brief
    REVIEW = ("Begin your reply with the line `Reviewed: wiki/degrees.md`.\n"
              "FILE: wiki/degrees.md (lines 1-40, whole file)\n"
              "CLAIM: every finite graph has an even degree sum\n")

    def test_cited_without_statements_triggers_then_reissue_proceeds(self):
        brief = (self.REVIEW + "CITED:\n- Hall 1935, Theorem 1\n"
                 "- [[handshake]]: <its statement, pasted from the source>\n"
                 "- Lemma 2.1: Every edge has two ends, so it adds two to the degree sum.\n"
                 "CHANGED: none\n")
        p = spawn(brief, "proof-referee")
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("CITED: block names results without their statements", r.stderr)
        self.assertIn("Hall 1935, Theorem 1", r.stderr)
        self.assertIn("[[handshake]]", r.stderr)
        self.assertNotIn("Lemma 2.1", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_cited_with_statements_or_none_allows(self):
        for block in ("CITED: none\n",
                      "CITED:\n- thm:hall: A bipartite graph has a perfect matching iff Hall's "
                      "condition holds.\n  (Hall 1935, Theorem 1)\n",
                      "CITED: Hall 1935, Thm 1, quoted: \"a bipartite graph with Hall's condition has "
                      "a matching\"\n",
                      "CITED:\n1. Lemma 2 of notes.md — every edge contributes exactly two to the sum\n"):
            with self.subTest(block):
                r = run(self.root, spawn(self.REVIEW + block + "VERDICT: CLEAN or NEEDS-WORK\n",
                                         "proof-referee"))
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_cited_is_checked_only_for_reviewers(self):
        r = run(self.root, spawn("Prove the lemma.\nCITED:\n- Hall 1935, Theorem 1\n", "worker"))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run(self.root, spawn(self.REVIEW + "CITED:\n- Hall 1935, Theorem 1\n", "claim-auditor"),
                AGENT_BRIEF_OK="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    # Plan steps: checked only for a work folder with a proof plan (work/<slug>/plan.md).
    def _plan(self, reviewed=False, struck=False):
        root = Path(self.root)
        (root / "bin").mkdir(exist_ok=True)
        shutil.copy(PLAN_CHECK, root / "bin" / "plan-check")
        w = root / "work" / "widgets"
        w.mkdir(parents=True, exist_ok=True)
        plan = PLAN.replace("uses: []\n\n### 2", "uses: []\nstatus: struck 2026-01-02 false\n\n### 2") if struck else PLAN
        if struck:
            plan = plan.replace("uses: [1]", "uses: []").replace("uses: [1, 2]", "uses: [2]")
        (w / "plan.md").write_text(plan)
        (w / "plan-critique.md").write_text(CRIT)
        if reviewed:
            r = subprocess.run([sys.executable, str(root / "bin" / "plan-check"), "--root", self.root,
                                "--reviewed", "work/widgets", "--by", "proof-referee", "--verdict", "CLEAN"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_plan_no_plan_file_is_never_checked(self):
        (Path(self.root) / "work" / "widgets").mkdir(parents=True)
        r = run(self.root, spawn("Prove lemma 2 of work/widgets/README.md; validate on rank 2 and return."))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_plan_missing_step_line_triggers_then_reissue_proceeds(self):
        self._plan(reviewed=True)
        p = spawn("Prove the lifting lemma in work/widgets/; validate on rank 2 and return.")
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("plan-step: work/<slug>#<n>", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_plan_step_on_unreviewed_plan_triggers(self):
        self._plan(reviewed=False)
        r = run(self.root, spawn("plan-step: work/widgets#2\nSub-goal: a quotient of a round widget is round.\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("not been reviewed", r.stderr)

    def test_plan_step_on_reviewed_plan_allows(self):
        self._plan(reviewed=True)
        r = run(self.root, spawn("plan-step: work/widgets#2\nSub-goal: a quotient of a round widget is round.\n"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_plan_step_edited_after_review_or_struck_triggers(self):
        self._plan(reviewed=True)
        plan = Path(self.root) / "work/widgets/plan.md"
        plan.write_text(plan.read_text().replace("is round.", "is round and flat.", 1))
        r = run(self.root, spawn("plan-step: work/widgets#2\nSub-goal: a quotient is round.\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("changed after its review", r.stderr)
        self._plan(reviewed=True, struck=True)
        r = run(self.root, spawn("plan-step: work/widgets#1\nSub-goal: rank 2.\n", agent="lean-worker"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("step 1 is struck", r.stderr)

    def test_plan_step_not_checked_for_reviewers(self):
        self._plan(reviewed=False)
        r = run(self.root, spawn("FILE: work/widgets/plan.md\nCLAIM: if steps 1 and 2 hold, every widget is round.",
                                 agent="proof-referee"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
