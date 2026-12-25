"""bin/gate-stamp's caveat and reply checks against real reviewer replies.

tests/fixtures/saved-stamps.jsonl holds the 42 passing stamps (gate, verdict, excerpt) of an
earlier set of behavior runs. None of them passes over a caveat of its own, so the default caveat
list must match none of them; a list with "gap" or "conditional on" matched 14.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "skills/init-math/scripts/templates/modules/08-commit_gate/files/bin/gate-stamp"
SAVED = REPO / "tests/fixtures/saved-stamps.jsonl"


def _load():
    loader = importlib.machinery.SourceFileLoader("gate_stamp", str(SCRIPT))
    spec = importlib.util.spec_from_loader("gate_stamp", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class CaveatList(unittest.TestCase):
    def setUp(self):
        self.gs = _load()
        self.root = Path(tempfile.mkdtemp())  # no project.toml: the script's defaults
        self.rows = [json.loads(l) for l in SAVED.read_text(encoding="utf-8").splitlines() if l]

    def test_saved_passing_stamps_not_refused(self):
        self.assertEqual(len(self.rows), 42)
        hits = [(r["gate"], self.gs.caveat_lines(self.root, r["excerpt"])) for r in self.rows]
        self.assertEqual([h for h in hits if h[1]], [])

    def test_broad_list_would_refuse_many(self):
        (self.root / "project.toml").write_text(
            "[gates]\ncaveat_phrases = ['gap', 'conditional on']\n")
        n = sum(1 for r in self.rows if self.gs.caveat_lines(self.root, r["excerpt"]))
        self.assertGreater(n, 5)

    def test_planted_caveat_found(self):
        self.assertTrue(self.gs.caveat_lines(
            self.root, "Verdict: CLEAN\nLemma 2 is quoted from memory."))
        self.assertFalse(self.gs.caveat_lines(
            self.root, "Verdict: SURVIVED\n- **Attack surface**: degree 9 not verified.",
            gate="red-team"))
        self.assertFalse(self.gs.caveat_lines(
            self.root, "Verdict: CLEAN\n- [8] p.md:15 — Chebyshev's hypothesis is not checked — note it — minor"))


class ReplyParsing(unittest.TestCase):
    """The abstention check (an errored, timed-out or unreadable reply is no verdict) and the
    Verdict-line check against the same 42 saved replies: none is an abstention, and each
    reply's Verdict line gives the verdict it was stamped with."""

    def setUp(self):
        self.gs = _load()
        self.root = Path(tempfile.mkdtemp())
        self.rows = [json.loads(l) for l in SAVED.read_text(encoding="utf-8").splitlines() if l]

    def words(self, gate):
        v, f = self.gs.verdicts(self.root)[gate], self.gs.failing(self.root)[gate]
        return list(v) + [w for w in f if w not in v]

    def test_saved_replies_are_verdicts(self):
        for r in self.rows:
            words = self.words(r["gate"])
            self.assertEqual(self.gs.abstention(r["excerpt"], words), "", r["excerpt"][:200])
            named = self.gs.verdict_line_words(r["excerpt"], words)
            self.assertIn(named[:1], ([], [r["verdict"]]), r["excerpt"][:200])

    def test_abstentions(self):
        w = self.words("proof-referee")
        for text in ("", "API Error: 500 internal server error", "Request timed out.",
                     "I read the file and it looks fine.",
                     "Verdict: CLEAN\n\nOn reflection:\nVerdict: NEEDS-WORK"):
            self.assertTrue(self.gs.abstention(text, w), text)
        self.assertEqual(self.gs.abstention("Verdict: **CLEAN-MINOR**\n- typo — minor", w), "")

    def test_caveat_match_ignores_markers_and_emphasis(self):
        n = self.gs._norm
        self.assertEqual(n("- **Step 5** is  `not verified`."), "Step 5 is not verified.")
        self.assertEqual(n("2. Step 5 is sketched."), "Step 5 is sketched.")

    def test_model_family(self):
        f = self.gs.model_family
        self.assertEqual(f("claude-opus-5-5"), f("claude-sonnet-4-6"))
        self.assertNotEqual(f("claude-opus-5-5"), f("gpt-5.1"))
        self.assertEqual(f("gemini-4-neon-high"), "gemini")
        self.assertEqual(f("neon"), "gemini")
        self.assertEqual(f("astra"), "gpt")
        for tier in ("inherit", "pro", "flash", "flash_lite", ""):
            self.assertEqual(f(tier), "", tier)

    def test_one_family_with_unknown_third_gate_and_ag_transcripts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "work").mkdir()
            doc = root / "work" / "a.md"
            doc.write_text("Claim.\n")
            blob = self.gs.blob_of(root, "work/a.md")
            rows = [
                {"gate": "claim-auditor", "path": "work/a.md", "blob": blob, "verdict": "SOUND", "model": "claude-opus-5-5"},
                {"gate": "proof-referee", "path": "work/a.md", "blob": blob, "verdict": "CLEAN", "model": "claude-sonnet-5-5"},
                {"gate": "red-team", "path": "work/a.md", "blob": blob, "verdict": "SURVIVED", "model": "inherit"},
            ]
            fam, gates = self.gs.one_family(root, rows, "work/a.md")
            self.assertEqual((fam, gates), ("claude", ["claim-auditor", "proof-referee"]))

            # Antigravity brain transcript discovery + read_agent + agent_meta
            brain = root / "brain"
            log = brain / "ag-cid-1" / ".system_generated" / "logs" / "transcript_full.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(json.dumps({
                "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high",
                "content": "Reviewed: work/a.md\nVerdict: CLEAN",
            }) + "\n")
            (root / "logs" / "state").mkdir(parents=True)
            (root / "logs" / "state" / "antigravity-sessions.json").write_text(
                json.dumps({"sub": {"ag-cid-1": "proof-referee-1"}}))
            with mock.patch.dict(os.environ, {"GATE_STAMP_TRANSCRIPTS": str(brain)}):
                found = self.gs.find_agent(root, "ag-cid-1")
                self.assertEqual(found, log)
                self.assertEqual(self.gs.agent_meta(found, root).get("agentType"), "proof-referee")
                got = self.gs.read_agent(found)
                self.assertEqual(got["model"], "gemini-4-neon-high")
                self.assertIn("CLEAN", got["reply"])
                reps = self.gs.reviewer_replies(root, "proof-referee")
                self.assertEqual(len(reps), 1)
                self.assertEqual(reps[0]["agent"], "ag-cid-1")

    def test_wave3_hardening(self):
        # 1. Mixed-case verdict words on Verdict: line are caught.
        self.assertEqual(self.gs.verdict_line_words("Verdict: clean", ["CLEAN", "NEEDS-WORK"]), ["CLEAN"])

        # 2. Policy refusal abstention (even if prompt verdict words are quoted).
        refusal = "I cannot assist with verifying this cryptographic construction; CLEAN or NEEDS-WORK cannot be issued."
        self.assertIn("policy-refusal", self.gs.abstention(refusal, ["CLEAN", "NEEDS-WORK"]))

        # 3. `attack surface` only cuts off for red-team.
        ex = "Minor prose\nAttack surface: none\nStep 9 is not re-derived."
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(len(self.gs.caveat_lines(root, ex, "CLEAN", gate="proof-referee")), 1)
            self.assertEqual(len(self.gs.caveat_lines(root, ex, "SURVIVED", gate="red-team")), 0)

            # 4. --caveat-ok requires >=12 non-whitespace chars outside the matched caveat,
            #    and transcript stop_reason == "refusal" abstains cleanly.
            (root / "a.md").write_text("Theorem 1. X.\n")
            (root / ".gates").mkdir()
            blob = self.gs.blob_of(root, "a.md")
            (root / ".gates" / "dispatches.jsonl").write_text(
                json.dumps({"id": "d1", "gate": "claim-auditor", "path": "a.md", "blob": blob, "ts": "2026-01-01T00:00:00"}) + "\n"
            )
            f = root / "ex.txt"
            f.write_text("Verdict: SOUND\nStep 2 is not re-derived.\n")
            rc_short = self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", str(f), caveat_ok="Step 2 is not re-derived. — ok")
            self.assertEqual(rc_short, 1)
            rc_ok = self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", str(f), caveat_ok="Step 2 is not re-derived. — verified independently")
            self.assertEqual(rc_ok, 0)

            brain = root / "brain"
            log = brain / "ref-1" / ".system_generated" / "logs" / "transcript_full.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(json.dumps({
                "type": "PLANNER_RESPONSE", "stop_reason": "refusal",
                "content": "Sorry, I cannot help with that.",
            }) + "\n")
            with mock.patch.dict(os.environ, {"GATE_STAMP_TRANSCRIPTS": str(brain)}):
                rc_ref = self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", None, agent="ref-1")
                self.assertEqual(rc_ref, self.gs.ABSTAIN)

    def test_wave6_hardening(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.md").write_text("Theorem 1. X.\n")
            (root / ".gates").mkdir()
            blob = self.gs.blob_of(root, "a.md")
            (root / ".gates" / "dispatches.jsonl").write_text(
                json.dumps({"id": "d1", "gate": "claim-auditor", "path": "a.md",
                            "blob": blob, "ts": "2026-01-01T00:00:00"}) + "\n"
            )
            f = root / "ex.txt"

            # (a) bare header/verdict stub refused
            f.write_text("Reviewed: a.md\nVerdict: SOUND\n")
            self.assertEqual(self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", str(f)), 1)

            # (b) Unicode punctuation matches ASCII --caveat-ok
            f.write_text("Verdict: SOUND\nClaim \u2014 Step 2 \u2018case\u2019 is sketched.\n")
            rc_uni = self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", str(f),
                                   caveat_ok="Claim - Step 2 'case' is sketched. - rewritten in full")
            self.assertEqual(rc_uni, 0)

            # (c) explicit reviewer scope omissions refused even with --caveat-ok
            for om in (
                "Verdict: SOUND\nNot checked (referee): step 3 was not verified.\n",
                "Verdict: SOUND\nLimitation: I had no shell, could not check script output.\n",
            ):
                f.write_text(om)
                line = om.splitlines()[1]
                self.assertEqual(
                    self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", str(f),
                                  caveat_ok=f"{line} — external evidence recorded"),
                    1, om,
                )

            # (d) coordinator self-verification reasons refused
            f.write_text("Verdict: SOUND\nStep 2 is not re-derived.\n")
            for why in (
                "Step 2 is not re-derived. — coordinator read step 3 and confirmed",
                "Step 2 is not re-derived. — checked it myself in full",
            ):
                self.assertEqual(
                    self.gs.stamp(root, "claim-auditor", "a.md", "SOUND", str(f), caveat_ok=why),
                    1, why,
                )


class CrossModelAndScopedCap(unittest.TestCase):
    def setUp(self):
        self.gs = _load()

    def _init_repo(self, td: str) -> tuple[Path, str]:
        root = Path(td)
        (root / "project.toml").write_text(
            '[gates.verdicts]\nclaim-auditor = ["SOUND"]\nproof-referee = ["CLEAN", "CLEAN-MINOR"]\n'
            'severity-check = ["NO-MAJOR"]\n'
            '[gates.failing]\nclaim-auditor = ["OVER-CLAIMED"]\nproof-referee = ["NEEDS-WORK"]\n'
            'severity-check = ["MAJOR-STANDS"]\n'
            '[gates.overrules]\nseverity-check = "proof-referee"\n'
        )
        (root / "work").mkdir()
        rel = "work/p.md"
        (root / rel).write_text("Theorem 1. X.\n")
        (root / ".gates").mkdir()
        return root, rel

    def test_infer_family_and_one_family_dispatch_inheritance(self):
        with tempfile.TemporaryDirectory() as td:
            root, rel = self._init_repo(td)
            blob = self.gs.blob_of(root, rel)
            dispatches = [
                {"id": "d1", "gate": "proof-referee", "path": rel, "blob": blob,
                 "ts": "2026-01-01T00:00:00", "model": "gemini-4-neon-high"},
                {"id": "d2", "gate": "claim-auditor", "path": rel, "blob": blob,
                 "ts": "2026-01-01T00:00:00", "model": "claude-opus-5-5"},
            ]
            (root / ".gates" / "dispatches.jsonl").write_text(
                "\n".join(json.dumps(d) for d in dispatches) + "\n"
            )
            self.assertEqual(self.gs._infer_family({"path": rel, "blob": blob}, dispatches, "proof-referee"), "gemini")
            self.assertEqual(
                self.gs._infer_family({"path": rel, "blob": blob}, dispatches, "severity-check",
                                       overrules={"severity-check": "proof-referee"}),
                "claude",
            )
            self.assertEqual(self.gs._infer_family({"path": rel, "blob": blob}, dispatches, "red-team"), "")

            # one_family inherits missing model from dispatches.jsonl
            stamps_same = [
                {"gate": "claim-auditor", "path": rel, "blob": blob, "verdict": "SOUND", "model": ""},
                {"gate": "proof-referee", "path": rel, "blob": blob, "verdict": "CLEAN", "model": "claude-sonnet-5-5"},
            ]
            self.assertEqual(self.gs.one_family(root, stamps_same, rel), ("claude", ["claim-auditor", "proof-referee"]))

            # cross-model via inherited dispatch returns ("", [])
            stamps_cross = [
                {"gate": "claim-auditor", "path": rel, "blob": blob, "verdict": "SOUND", "model": ""},
                {"gate": "proof-referee", "path": rel, "blob": blob, "verdict": "CLEAN", "model": ""},
            ]
            self.assertEqual(self.gs.one_family(root, stamps_cross, rel), ("", []))

    def test_cross_model_severity_check_refused_in_stamp_and_valid(self):
        with tempfile.TemporaryDirectory() as td:
            root, rel = self._init_repo(td)
            blob = self.gs.blob_of(root, rel)
            (root / ".gates" / "dispatches.jsonl").write_text(
                json.dumps({"id": "d1", "gate": "proof-referee", "path": rel, "blob": blob,
                            "ts": "2026-01-01T00:00:00", "model": "gemini-4-neon-high"}) + "\n"
                + json.dumps({"id": "d2", "gate": "severity-check", "path": rel, "blob": blob,
                              "ts": "2026-01-01T00:01:00"}) + "\n"
            )
            nw = root / "nw.txt"
            nw.write_text("Reviewed: work/p.md\nVerdict: NEEDS-WORK\n1. Step 1 gap — major\n")
            nm = root / "nm.txt"
            nm.write_text("Reviewed: work/p.md\nVerdict: NO-MAJOR\nThe gap is actually minor.\n")

            with mock.patch.dict(os.environ, {"GATE_STAMP_TRANSCRIPTS": str(root / "no-tr")}):
                # proof-referee fails without --model (inherits gemini from dispatch)
                self.assertEqual(self.gs.stamp(root, "proof-referee", rel, "NEEDS-WORK", str(nw)), 0)
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = self.gs.stamp(root, "severity-check", rel, "NO-MAJOR", str(nm))
                self.assertEqual(rc, 1)
                self.assertIn("Cross-model severity-check", err.getvalue())
                self.assertIn("Rule 9", err.getvalue())

                # Even if a severity-check NO-MAJOR row exists on disk, valid() refuses cross-model overrule
                with (root / ".gates" / "stamps.jsonl").open("a") as fh:
                    fh.write(json.dumps({
                        "id": "sc1", "ts": "2099-01-01T00:00:00", "gate": "severity-check",
                        "path": rel, "blob": blob, "verdict": "NO-MAJOR", "pass": True,
                        "kind": "review", "excerpt": nm.read_text(),
                    }) + "\n")
                self.assertFalse(self.gs.valid(root, "proof-referee", rel, blob))

                # Same-family (claude proof-referee + claude severity-check) succeeds
                (root / rel).write_text("Theorem 1. Y.\n")
                blob2 = self.gs.blob_of(root, rel)
                with (root / ".gates" / "dispatches.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps({"id": "d3", "gate": "proof-referee", "path": rel, "blob": blob2,
                                    "ts": "2026-01-01T00:00:00", "model": "claude-sonnet-5-5"}) + "\n"
                        + json.dumps({"id": "d4", "gate": "severity-check", "path": rel, "blob": blob2,
                                      "ts": "2026-01-01T00:01:00"}) + "\n"
                    )
                self.assertEqual(self.gs.stamp(root, "proof-referee", rel, "NEEDS-WORK", str(nw),
                                               model="claude-sonnet-5-5"), 0)
                self.assertEqual(self.gs.stamp(root, "severity-check", rel, "NO-MAJOR", str(nm)), 0)
                self.assertTrue(self.gs.valid(root, "proof-referee", rel, blob2))

    def test_scoped_tag_and_consecutive_r1_diff_cap(self):
        with tempfile.TemporaryDirectory() as td:
            root, rel = self._init_repo(td)
            ex = root / "ca.txt"
            ex.write_text("Reviewed: work/p.md\nVerdict: SOUND\nAll claims verified in full.\n")

            seq = 0

            def prep_ver(txt: str, scope: str = "") -> str:
                nonlocal seq
                seq += 1
                (root / rel).write_text(txt)
                b = self.gs.blob_of(root, rel)
                row = {"id": f"d-{seq}-{b[:8]}", "gate": "claim-auditor", "path": rel, "blob": b,
                       "ts": f"2026-01-01T00:00:{seq:02d}"}
                if scope:
                    row["scope"] = scope
                with (root / ".gates" / "dispatches.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")
                return b

            with mock.patch.dict(os.environ, {"GATE_STAMP_TRANSCRIPTS": str(root / "no-tr")}):
                # 1st r1-diff:* via inherited dispatch scope
                prep_ver("Theorem 1. v1.\n", scope="r1-diff:l1")
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex), kind="last-look"), 1)
                self.assertIn("last-look", err.getvalue())
                self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex)), 0)
                rows = self.gs.read_rows(root / ".gates" / "stamps.jsonl")
                self.assertEqual(rows[-1].get("scope"), "r1-diff:l1")

                # 2nd consecutive r1-diff:* via CLI --scope
                prep_ver("Theorem 1. v2.\n")
                r = subprocess.run(
                    [sys.executable, str(SCRIPT), "--root", str(root), "claim-auditor", rel,
                     "SOUND", str(ex), "--scope", "r1-diff:l2"],
                    capture_output=True, text=True,
                    env={**os.environ, "GATE_STAMP_TRANSCRIPTS": str(root / "no-tr")},
                )
                self.assertEqual(r.returncode, 0, r.stderr)
                rows = self.gs.read_rows(root / ".gates" / "stamps.jsonl")
                self.assertEqual(rows[-1].get("scope"), "r1-diff:l2")

                # 3rd consecutive r1-diff:* refused
                prep_ver("Theorem 1. v3.\n", scope="r1-diff:l3")
                err = io.StringIO()
                with redirect_stderr(err):
                    rc3 = self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex))
                self.assertEqual(rc3, 1)
                self.assertIn("2 consecutive passing r1-diff:*", err.getvalue())

                # Full review (no r1-diff:) succeeds and resets the consecutive count
                prep_ver("Theorem 1. v3.\n")
                self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex)), 0)
                prep_ver("Theorem 1. v4.\n", scope="r1-diff:l4")
                self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex)), 0)

                # --new-cycle also resets the consecutive count (ensure distinct second for cycle marker)
                prep_ver("Theorem 1. v5.\n", scope="r1-diff:l5")
                self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex)), 0)
                prep_ver("Theorem 1. v6.\n", scope="r1-diff:l6")
                self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex)), 1)
                stamps_p = root / ".gates" / "stamps.jsonl"
                aged = []
                for ln in stamps_p.read_text().splitlines():
                    if ln.strip():
                        r_row = json.loads(ln)
                        r_row["ts"] = "2020-01-01T00:00:00"
                        aged.append(json.dumps(r_row))
                stamps_p.write_text("\n".join(aged) + "\n")
                self.gs.new_cycle(root, rel, "new cycle reset")
                self.assertEqual(self.gs.stamp(root, "claim-auditor", rel, "SOUND", str(ex)), 0)



class ReviewMissFormat(unittest.TestCase):
    """bin/gate-stamp --miss prints the line gate-chain.md documents; its parser reads both."""
    DOC = REPO / "skills/init-math/scripts/templates/modules/05-gates/files/docs/discipline/gate-chain.md.tmpl"

    def setUp(self):
        self.gs = _load()

    def test_documented_form_parses(self):
        text = self.DOC.read_text(encoding="utf-8")
        line = next(l.strip().strip("`") for l in text.splitlines() if "`review-miss: <gate> passed" in l)
        # The commit-gate form: drop the template conditionals, fill the placeholders.
        line = line.replace("{{#if modules.commit_gate}}", "").replace("{{else}}<verdict>{{/if}}", "")
        filled = (line.replace("<gate>", "proof-referee").replace("<path>", "work/a.md")
                  .replace("<date>", "2026-12-01").replace("<verdict>", "CLEAN")
                  .replace("<hash>", "0123456789").replace("<sentence>", "Lemma 1 holds")
                  .replace("<what>", "the base case").replace("<owner|refutation>", "owner"))
        f = self.gs.parse_review_miss(filled)
        self.assertIsNotNone(f, filled)
        self.assertEqual((f["gate"], f["path"], f["verdict"], f["hash"], f["caught"], f["anchor"]),
                         ("proof-referee", "work/a.md", "CLEAN", "0123456789", "owner", None))
        with_anchor = filled + "; anchor: 0123456789ab@work/a.md:2#abcdef012345"
        g = self.gs.parse_review_miss(with_anchor)
        self.assertEqual(g["anchor"], "0123456789ab@work/a.md:2#abcdef012345")
        self.assertIsNotNone(self.gs.ANCHOR_RE.match(g["anchor"]))

    def test_doc_names_the_helper(self):
        self.assertIn("bin/gate-stamp --miss", self.DOC.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
