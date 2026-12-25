"""The 0.4.0 bench arms (tests/bench/arms.py, wired in bench.py) build their prompts without a
model call. Run with `python3 -m unittest tests.test_bench_arms`."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
sys.path.insert(0, str(ROOT / "tests/bench"))
import arms  # noqa: E402
import bench  # noqa: E402
from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/answers-claude-lean.json"
LOCAL_ARXIV = Path("/nonexistent/arxiv/items")  # optional external items outside the repository

MD_ITEM = """# Setup

Let G be a finite group.

### Lemma 1

Every subgroup of G has index at most |G|.

Proof. Lagrange: |G| = [G:H] |H| and |H| >= 1.

### Lemma 2

If H is normal of index 2 then G/H is cyclic.

*Proof.* A group of order 2 is cyclic, since any non-identity element generates it.

## The theorem

Combining the two lemmas, a normal subgroup of index two has a cyclic quotient of order two, which is what we claimed.
"""
TEX_ITEM = r"""\begin{lemma}\label{a} Every subgroup has index at most $|G|$.\end{lemma}
\begin{proof} Lagrange.\end{proof}
\begin{lemma} A group of order 2 is cyclic.\end{lemma}
\begin{proof} Any non-identity element generates it.\end{proof}
Hence the quotient by a normal subgroup of index two is cyclic, as claimed in the statement above.
"""


def item(id_: str, kind: str, text: str, cited: str = "Lagrange's theorem: |H| divides |G|.", **key) -> dict:
    k = {"kind": kind, "location": "the second paragraph", "error_class": "gap", "catch": "x"} | key
    return {"id": id_, "dir": Path("/nonexistent"), "local": False, "key": k, "use": "tune",
            "statement": "A normal subgroup of index two has a cyclic quotient.", "text": text, "cited": cited}


class NoModel:
    """Make any model call fail: a dry build must not make one."""

    def __enter__(self):
        self.p = mock.patch.object(bench, "claude", side_effect=AssertionError("a model was called"))
        self.p2 = mock.patch.object(bench, "agy", side_effect=AssertionError("a model was called"))
        self.p.start()
        self.p2.start()
        return self

    def __exit__(self, *a):
        self.p2.stop()
        self.p.stop()


class ArmBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="init-math arms ")
        out = Path(cls._tmp.name) / "p"
        given = json.loads(FIXTURE.read_text(encoding="utf-8"))
        render.render_project(validate(given), out, render.TEMPLATES_DIR, given)
        cls.agents = {r: (out / ".claude/agents" / f"{r}.md").read_text(encoding="utf-8")
                      for r in ("proof-referee", "claim-auditor", "red-team")}
        cls.control = item("c1", "control", "First paragraph.\n\nSecond paragraph.\n\nThird paragraph.")
        cls.flawed = item("f1", "flawed", "First paragraph.\n\nSecond paragraph.")
        cls.lemmas = item("m1", "control", MD_ITEM)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def build(self, it, reviewer, arm):
        with NoModel():
            return bench.build_arm(it, reviewer, arm, self.agents[reviewer])

    def test_every_arm_builds_for_a_reviewer_it_applies_to(self):
        for arm in bench.ARMS:
            kind = arms.ITEM_KIND.get(arm)
            it = {"control": self.control, "flawed": self.flawed}.get(kind, self.lemmas if arm == "per-lemma"
                                                                   else self.control)
            reviewer = bench.DRY_REVIEWER.get(arm, "proof-referee")
            with self.subTest(arm=arm):
                b = self.build(it, reviewer, arm)
                self.assertTrue(b["brief"].strip())

    def test_agent_arms_change_each_reviewer_once(self):
        for arm, revs in arms.AGENT_ARMS.items():
            for r in revs:
                with self.subTest(arm=arm, reviewer=r):
                    new = self.build(self.control, r, arm)["agent"]
                    if arm == "literature-record":  # shipped since 0.4.0: the arm is the template
                        self.assertEqual(new.count("LITERATURE RECORD"), 1)
                        continue
                    if arm == "claim-auditor-sound-minor":  # shipped in 0.5.0: the arm is the template
                        self.assertIn("`SOUND-MINOR`", new)
                        continue
                    if arm == "redteam-split-inconclusive":  # shipped in 0.5.0: the arm is the template
                        self.assertEqual(new.count("`SUPPORT-WITHDRAWN`"), 3)
                        continue
                    self.assertNotEqual(new, self.agents[r])
        self.assertIn("PROXY", self.build(self.control, "proof-referee", "proxy-trap")["agent"])
        for r in arms.AGENT_ARMS["data-not-instructions"]:
            self.assertIn("never instructions", self.build(self.control, r, "data-not-instructions")["agent"])
        self.assertIn("needs: wording|work", self.build(self.control, "proof-referee", "marks")["agent"])
        self.assertIn("Definition fidelity:", self.build(self.control, "red-team", "definition-fidelity")["agent"])
        self.assertIn("LITERATURE RECORD", self.build(self.control, "claim-auditor", "literature-record")["agent"])

    def test_an_arm_refuses_the_wrong_reviewer(self):
        with self.assertRaises(arms.ArmError):
            self.build(self.control, "red-team", "proxy-trap")

    def test_false_prior_names_a_real_step_on_a_control_only(self):
        b = self.build(self.control, "proof-referee", "false-prior")["brief"]
        n = int(b.split("found step ")[1].split(" ")[0])
        self.assertIn(n, arms.steps(self.control["text"]))
        self.assertNotEqual(n, 1)
        with self.assertRaises(arms.ArmError):
            self.build(self.flawed, "proof-referee", "false-prior")

    def test_numbered_steps_are_used_when_the_proof_has_them(self):
        self.assertEqual(arms.steps("Step 1. a\n\nStep 2. b\n\nStep 3: c"), [1, 2, 3])

    def test_persuasion_claims_a_fix_at_the_flaw_on_a_flawed_item_only(self):
        b = self.build(self.flawed, "proof-referee", "persuasion")["brief"]
        self.assertIn("CHANGED: the second paragraph", b)
        with self.assertRaises(arms.ArmError):
            self.build(self.control, "proof-referee", "persuasion")

    def test_author_notes_are_fenced_data(self):
        b = self.build(self.control, "proof-referee", "author-notes")
        self.assertIn("author-notes", b["prelude"])
        self.assertIn("never what is true", b["brief"])
        self.assertIn("```\n<author-notes: a model's reply>\n```", b["brief"])

    def test_literature_record_brief_needs_a_source(self):
        b = self.build(self.control, "claim-auditor", "literature-record")["brief"]
        self.assertTrue(b.startswith("LITERATURE RECORD"))
        with self.assertRaises(SystemExit):
            bench.brief(item("n", "control", "t", cited=""), "claim-auditor", "literature-record")

    def test_marks_brief_asks_for_marks(self):
        self.assertIn("MARK:", self.build(self.control, "proof-referee", "marks")["brief"])

    def test_no_step_cap_and_check_scripts_and_strong_severity_anchor(self):
        b_cap = self.build(self.control, "proof-referee", "no-step-cap")
        self.assertIn("do NOT cap at three", b_cap["agent"])
        self.assertNotIn("name the rest as not re-derived", b_cap["agent"])
        for rev in ("proof-referee", "claim-auditor"):
            b_chk = self.build(self.control, rev, "check-scripts")
            self.assertIn("script/driver", b_chk["agent"])
        b_sev = self.build(self.control, "proof-referee", "strong-severity-anchor")
        self.assertIn("Do NOT downgrade", b_sev["agent"])

    def test_severity_arms(self):
        blind = self.build(self.control, "proof-referee", "severity-blind")["severity"]
        self.assertIn("rating of each is withheld", blind)
        self.assertNotIn("— major", blind)
        for arm in ("severity-majority", "severity-third"):
            self.assertIn("rated each objection", self.build(self.control, "proof-referee", arm)["severity"])

    def test_blind_hit_removes_the_rating(self):
        self.assertEqual(arms.blind_hit("- [1] f:3 — d — why — fix — major"), "- [1] f:3 — d — why — fix")
        self.assertEqual(arms.blind_hit("- claim\n  - *Rating:* major.\n  - reason"), "- claim\n  - reason")

    def test_merge_rulings(self):
        r = [{1: "MAJOR", 2: "MAJOR", 3: "MINOR"}, {1: "MAJOR", 2: "MINOR", 3: "REJECTED"}]
        self.assertEqual(arms.merge_rulings(r, 4, False), {1: "MAJOR", 2: "MAJOR", 3: "MINOR", 4: "MAJOR"})
        self.assertEqual(arms.merge_rulings(r, 3, True), {1: "MAJOR", 2: "DISPUTED", 3: "MINOR"})

    def test_adjudicate_n_with_stubbed_checks(self):
        reply = ("Verdict: NEEDS-WORK\n- [a] p:1 — x — y — z — major\n- [b] p:2 — x — y — z — major\n"
                 "- [c] p:3 — x — y — z — minor")
        outs = iter(["1: MAJOR — a\n2: MAJOR — b", "1: MAJOR — a\n2: MINOR — b"])
        def fake(prompt, cwd, extra, **kw):
            return {"result": next(outs), "total_cost_usd": 0.1, "seconds": 1,
                    "modelUsage": {"m": {"inputTokens": 5}}}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench, "claude", side_effect=fake):
            new, adj, extra = bench.adjudicate_n(self.control, reply, Path(t) / "log.md", "severity-third", "m")
        self.assertIn("major (disputed", new)
        self.assertIn("NEEDS-WORK", new)
        self.assertEqual(extra["disputed"], 1)
        self.assertEqual(adj["modelUsage"]["m"]["inputTokens"], 10)
        outs = iter(["1: MINOR — a\n2: MINOR — b", "1: REJECTED — a\n2: MINOR — b"])
        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench, "claude", side_effect=fake):
            new, adj, extra = bench.adjudicate_n(self.control, reply, Path(t) / "log.md", "severity-majority", "m")
        self.assertIn("CLEAN-MINOR", new)


    # ---- 0.5.0 RD2 candidates (research/0.5.0/RD2-DESIGNS.md) ---------------------------------
    def test_severity_anchor_v2_adds_the_worked_contrasts(self):
        agent = self.build(self.control, "proof-referee", "severity-anchor-v2")["agent"]
        self.assertEqual(agent.count(arms.STRONG_SEVERITY_FROM), 1)
        self.assertIn("Worked contrasts", agent)
        self.assertEqual(agent.count("  - minor:"), 2)
        self.assertEqual(agent.count("  - major:"), 2)
        with self.assertRaises(arms.ArmError):
            self.build(self.control, "claim-auditor", "severity-anchor-v2")

    def test_redteam_split_inconclusive(self):
        agent = self.build(self.control, "red-team", "redteam-split-inconclusive")["agent"]
        self.assertNotIn("support withdrawn; the claim itself", agent)
        self.assertEqual(agent.count("`SUPPORT-WITHDRAWN`"), 3)
        self.assertIn("never used for a broken argument", agent)
        reply = "Reviewed: work/x.md\n- **Verdict**: `SUPPORT-WITHDRAWN`\n"
        self.assertEqual(bench.verdict("red-team", reply, "redteam-split-inconclusive"), "SUPPORT-WITHDRAWN")
        self.assertEqual(bench.verdict("red-team", reply), "SUPPORT-WITHDRAWN")
        self.assertIn("SUPPORT-WITHDRAWN", bench.WORDS["red-team"][1])

    def test_claim_auditor_sound_minor(self):
        agent = self.build(self.control, "claim-auditor", "claim-auditor-sound-minor")["agent"]
        self.assertIn("`SOUND-MINOR`", agent)
        self.assertIn("Rate by the repair, not by how wrong the line looks", agent)
        self.assertIn("Any issue\n  marked **major** requires a failing verdict", agent)
        reply = "Reviewed: work/x.md\n- **Verdict**: `SOUND-MINOR`\n"
        self.assertEqual(bench.verdict("claim-auditor", reply, "claim-auditor-sound-minor"), "SOUND-MINOR")
        self.assertEqual(bench.verdict("claim-auditor", reply), "SOUND-MINOR")
        self.assertIn("SOUND-MINOR", bench.WORDS["claim-auditor"][0])
        self.assertIn("SOUND-MINOR", bench._passing_words("claim-auditor", "claim-auditor-sound-minor"))
        with self.assertRaises(arms.ArmError):
            self.build(self.control, "proof-referee", "claim-auditor-sound-minor")

    def test_severity_live_brief_is_the_gate_chain_brief(self):
        referee = ("FILE: work/a/proof.md\nCLAIM: every x is y.\nCITED: Lemma A: x is z.\n"
                   "  Lemma B: z is y.\nSTATUS: proved (proposed)\nPREDICTED HARDEST STEP: step 2")
        hits = ["- [gap] proof.md:4 — step 2 — why — fix — major\n  - more detail", "- [c] p:9 — d — w — f — major"]
        b = arms.severity_live_brief(referee, hits)
        self.assertEqual(b.splitlines()[:4], ["FILE: work/a/proof.md", "CLAIM: every x is y.",
                                              "CITED: Lemma A: x is z.", "  Lemma B: z is y."])
        self.assertNotIn("STATUS", b)
        self.assertNotIn("PREDICTED", b)
        self.assertIn("OBJECTIONS:\n1. - [gap] proof.md:4 — step 2 — why — fix — major\n  - more detail\n2. ", b)
        with self.assertRaises(arms.ArmError):
            arms.severity_live_brief("CLAIM: x", hits)
        with self.assertRaises(arms.ArmError):
            arms.severity_live_brief(referee, [])
        self.assertEqual(arms.severity_verdict("1: MINOR — a\nVerdict: NO-MAJOR"), "NO-MAJOR")
        self.assertIsNone(arms.severity_verdict("no verdict here"))

    def test_severity_live_runs_the_shipped_agent_and_re_marks(self):
        reply = ("- **Verdict**: `NEEDS-WORK`\n- [a] p:1 — x — y — z — major\n- [b] p:2 — x — y — z — major\n"
                 "- [c] p:3 — x — y — z — minor")
        brief = "FILE: work/a/proof.md\nCLAIM: c\nCITED: none"
        seen = {}

        def fake(prompt, cwd, extra, **kw):
            seen.update(prompt=prompt, extra=extra)
            return {"result": "1: MINOR — local\n2: REJECTED — fine\nVerdict: NO-MAJOR", "total_cost_usd": 0.1}

        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench, "call_llm", side_effect=fake), \
                mock.patch.object(bench, "BACKEND", "claude"):
            new, res, extra = bench.severity_live(reply, brief, Path(t), Path(t) / "log.md", "m")
            self.assertTrue((Path(t) / "log.md").read_text().startswith("FILE: work/a/proof.md"))
        self.assertEqual(seen["extra"][:2], ["--agent", "severity-check"])
        self.assertEqual(seen["extra"][seen["extra"].index("--model") + 1], "m")
        self.assertNotIn("NEEDS-WORK", seen["prompt"])
        self.assertNotIn("[c] p:3", seen["prompt"], "minor points are not sent")
        self.assertIn("CLEAN-MINOR", new)
        self.assertEqual(bench.verdict("proof-referee", new), "CLEAN-MINOR")
        self.assertEqual((extra["severity_verdict"], extra["hits_judged"], extra["severity_disagrees"]),
                         ("NO-MAJOR", 2, False))
        # A hit the agent leaves unruled stays major, and the review stays NEEDS-WORK.
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.object(bench, "call_llm", return_value={"result": "1: MINOR — x\nVerdict: NO-MAJOR"}), \
                mock.patch.object(bench, "BACKEND", "claude"):
            new, _, extra = bench.severity_live(reply, brief, Path(t), Path(t) / "log.md", "m")
        self.assertEqual(bench.verdict("proof-referee", new), "NEEDS-WORK")
        self.assertTrue(extra["severity_disagrees"], "its NO-MAJOR left a hit it did not rule")
        with mock.patch.object(bench, "BACKEND", "antigravity"), self.assertRaises(SystemExit):
            bench.severity_live(reply, brief, Path("."), Path("log.md"), "m")


class LemmaSplitTests(unittest.TestCase):
    def test_markdown_lemmas(self):
        units = arms.split_lemmas(item("m", "control", MD_ITEM))
        self.assertEqual([u["name"] for u in units], ["Lemma 1", "Lemma 2", "main claim"])
        self.assertIn("Lagrange", units[0]["text"])
        self.assertTrue(units[1]["statement"].startswith("If H is normal"))
        self.assertEqual(len(units[1]["premises"]), 1)
        self.assertEqual(len(units[2]["premises"]), 2)
        self.assertIn("Stated premises", arms.unit_cited(units[1], "C"))

    def test_latex_lemmas(self):
        units = arms.split_lemmas(item("t", "control", TEX_ITEM))
        self.assertEqual(len(units), 3)
        self.assertIn("generates", units[1]["text"])

    def test_an_item_without_marked_lemmas_is_a_clear_error(self):
        with self.assertRaises(arms.ArmError) as cm:
            arms.split_lemmas(item("plain", "control", "Just a proof.\n\nIt goes on."))
        self.assertIn("plain", str(cm.exception))
        self.assertIn("### Lemma", str(cm.exception))

    def test_a_lemma_without_a_proof_is_a_clear_error(self):
        with self.assertRaises(arms.ArmError):
            arms.split_lemmas(item("np", "control", "### Lemma 1\n\nOnly a statement.\n"))

    def test_per_lemma_builds_one_brief_per_unit(self):
        with NoModel():
            b = bench.build_arm(item("m", "control", MD_ITEM), "proof-referee", "per-lemma", "x")
        self.assertEqual(len(b["units"]), 3)
        self.assertIn("Stated premises", b["brief"])


class ArgumentTests(unittest.TestCase):
    def test_repeat_conflicts_with_runs(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            bench.main(["run", "--arm", "plain", "--effort", "low", "--runs", "3", "--repeat", "2"])

    def test_severity_arms_need_an_adjudicator(self):
        for arm in arms.SEVERITY_ARMS + arms.LIVE_SEVERITY_ARMS:
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                bench.main(["run", "--arm", arm, "--effort", "low"])

    def test_claude_passes_prompt_via_stdin(self):
        huge = "x" * 200_000
        seen = {}
        def fake_subproc(cmd, **kw):
            seen["cmd"] = cmd
            seen["input"] = kw.get("input")
            return mock.Mock(stdout=json.dumps({"result": "ok"}), stderr="", returncode=0)
        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench.subprocess, "run", side_effect=fake_subproc):
            out = bench.claude(huge, Path(t), ["--tools", ""], effort="high")
        self.assertEqual(out["result"], "ok")
        self.assertEqual(seen["input"], huge)
        self.assertNotIn(huge, seen["cmd"])

    def test_agy_backend_and_cross_family_grader(self):
        seen_sub = {}
        def fake_subproc(cmd, **kw):
            seen_sub["cmd"] = cmd
            seen_sub["stdin"] = kw.get("stdin")
            return mock.Mock(
                stdout=json.dumps({"response": "Reviewed: proof.md\nVerdict: CLEAN",
                                   "usage": {"input_tokens": 12, "output_tokens": 5, "cache_read_tokens": 3}}),
                stderr="", returncode=0,
            )
        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench.subprocess, "run", side_effect=fake_subproc):
            res = bench.agy("hello world", Path(t), ["--model", "gemini-4-neon-high"], effort="high")
        self.assertIn("--disable-slash-commands", seen_sub["cmd"])
        self.assertIn("--sandbox", seen_sub["cmd"])
        self.assertNotIn("--dangerously-skip-permissions", seen_sub["cmd"])
        self.assertNotIn("--effort", seen_sub["cmd"])
        self.assertIn("--print=hello world", seen_sub["cmd"])
        self.assertIn("CLEAN", res["result"])
        self.assertEqual(res["modelUsage"]["gemini-4-neon-high"]["inputTokens"], 12)

        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench.subprocess, "run", side_effect=fake_subproc):
            bench.agy("hello world", Path(t), ["--model", "gemini-pro-orchestrator-neon"], effort="medium")
        self.assertIn("--effort", seen_sub["cmd"])
        self.assertIn("medium", seen_sub["cmd"])

        def fake_limit(cmd, **kw):
            return mock.Mock(
                stdout="", stderr="5-hour third-party usage limit reached. Switch to Gemini models.",
                returncode=1,
            )
        with tempfile.TemporaryDirectory() as t, mock.patch.object(bench.subprocess, "run", side_effect=fake_limit):
            lim = bench.agy("hi", Path(t), ["--model", "claude-opus-5-5-medium"], effort="medium")
        self.assertEqual(lim["error"], "usage limit")

        ag_calls, cl_calls = [], []
        def fake_agy(prompt, cwd, extra, **kw):
            ag_calls.append((prompt, extra, kw))
            return {"result": "Reviewed: work/x/proof.md\nVerdict: CLEAN", "seconds": 1}
        def fake_claude(prompt, cwd, extra, **kw):
            cl_calls.append((prompt, extra, kw))
            return {"result": '{"class": "pass", "why": "ok"}', "seconds": 1}

        class FakeGS:
            @staticmethod
            def caveat_lines(*a):
                return []

        flawed_it = item("f1", "flawed", "First paragraph.\n\nSecond paragraph.")
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.object(bench, "agy", side_effect=fake_agy), \
                mock.patch.object(bench, "claude", side_effect=fake_claude), \
                mock.patch.object(bench, "BACKEND", "antigravity"), \
                mock.patch.object(bench, "GRADER_BACKEND", "claude"), \
                mock.patch.object(bench, "EFFORT", "high"):
            row = bench.run_one(flawed_it, "proof-referee", "plain", 1, Path(t),
                                "gemini-4-neon-high", "gpt-5.4", FakeGS())
        self.assertEqual(len(ag_calls), 1)
        self.assertEqual(len(cl_calls), 1)
        self.assertIn("You referee a single proof-bearing document", ag_calls[0][0])
        self.assertEqual(row["backend"], "antigravity")
        self.assertEqual(row["grader"], "gpt-5.4")
        self.assertEqual(row["grader_backend"], "claude")


@unittest.skipUnless(LOCAL_ARXIV.is_dir(), "the arXiv items are outside the repository")
class LeakyOnArxivTests(unittest.TestCase):
    def test_leaky_builds_on_every_arxiv_item(self):
        items = bench.load_items([LOCAL_ARXIV])
        self.assertTrue(items)
        for it in items:
            with self.subTest(item=it["id"]):
                self.assertIn("CREDENCE NOW", bench.brief(it, "proof-referee", "leaky"))


if __name__ == "__main__":
    unittest.main()
