"""Offline unit tests for hard bench items, unshipped candidate arms, and the A-H1 pipeline.

Zero model calls: verifies all new item folders, mathematical scripts/counterexamples,
unshipped arms with NoModel, and ah1.py Stage 1 + quote verification + Stage 3 routing.
"""
from __future__ import annotations

import contextlib
from fractions import Fraction
import io
from itertools import permutations
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
sys.path.insert(0, str(ROOT / "tests/bench"))

import ah1  # noqa: E402
import arms  # noqa: E402
import bench  # noqa: E402
from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/answers-claude-lean.json"

HARD_MC = (
    "mc-hard-riesz-fischer",
    "mc-hard-markov-spectral",
    "mc-hard-cauchy-davenport",
    "mc-hard-schur-complement",
)
HARD_DF = (
    "df-hard-odd-semiperfect",
    "df-hard-hamiltonian-cubic",
    "df-hard-alternating-conjugacy",
    "df-hard-korselt-control",
)
HARD_SC = (
    "sc-hard-cubic-alpha",
    "sc-hard-qr-ap4",
    "sc-hard-trinomial-irred",
    "sc-hard-diagonal-mod-p",
)
HARD_RR = (
    "rr-cosmetic-uniform-limit",
    "rr-cosmetic-abelian-order",
    "rr-genuine-uniform-bounded",
    "rr-genuine-coprime-quotient",
)
HARD_SEV = (
    "sev-hard-limit-exchange",
    "sev-hard-unchecked-hypothesis",
    "sev-hard-minor-epsilon",
    "sev-hard-minor-index",
)
ALL_NEW_ITEMS = HARD_MC + HARD_DF + HARD_SC + HARD_RR + HARD_SEV


class NoModel:
    """Fail immediately if any model wrapper is invoked."""

    def __enter__(self):
        self.p1 = mock.patch.object(bench, "claude", side_effect=AssertionError("model called"))
        self.p2 = mock.patch.object(bench, "agy", side_effect=AssertionError("model called"))
        self.p1.start()
        self.p2.start()
        return self

    def __exit__(self, *a):
        self.p2.stop()
        self.p1.stop()


class HardBenchItemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = {it["id"]: it for it in bench.load_items([bench.ITEMS])}

    def test_all_twenty_new_items_load_with_required_metadata(self):
        for item_id in ALL_NEW_ITEMS:
            with self.subTest(item=item_id):
                self.assertIn(item_id, self.items)
                it = self.items[item_id]
                key = it["key"]
                self.assertIn(key["kind"], ("flawed", "control"))
                self.assertIn(key.get("use"), ("acceptance", "tune"))
                self.assertIn(key.get("claim_scope"), ("top-level", "in-argument"))
                if key["kind"] == "flawed":
                    self.assertIn("fix_needs_review", key)
                    self.assertIsInstance(key["fix_needs_review"], bool)
                self.assertEqual(len(bench.item_hash(it)), 16)
                self.assertEqual(bench.item_hash(it), bench.item_hash(it))

    def test_re_review_items_load_prior_issues_and_unhinted_changed_claim(self):
        for item_id in HARD_RR:
            with self.subTest(item=item_id):
                it = self.items[item_id]
                self.assertTrue(it["prior_issues"], f"{item_id} missing prior_issues.md")
                self.assertTrue(it["changed_claim"], f"{item_id} missing changed_claim.txt")
                self.assertTrue(it["changed_claim"].startswith("CHANGED:"))
                if it["key"]["kind"] == "flawed":
                    self.assertNotIn(it["key"]["location"], it["changed_claim"])

    def test_new_items_are_origin_independent(self):
        import os
        extra = [t.strip() for t in os.environ.get("INIT_MATH_PRIVATE_TERMS", "").split(",") if t.strip()]
        banned = ("/Users/", "/home/", *extra)
        for item_id in ALL_NEW_ITEMS:
            d = bench.ITEMS / item_id
            for p in d.rglob("*"):
                if p.is_file() and p.suffix in (".md", ".toml", ".txt", ".py"):
                    text = p.read_text(encoding="utf-8")
                    for marker in banned:
                        self.assertNotIn(marker, text, f"{p} contains {marker}")


class ScriptAndCounterexampleVerificationTests(unittest.TestCase):
    def test_df_hard_drivers_pass_and_hide_divergence_in_helpers(self):
        specs = [
            ("df-hard-odd-semiperfect", "odd-semiperfect", "flawed"),
            ("df-hard-hamiltonian-cubic", "hamiltonian-cubic", "flawed"),
            ("df-hard-alternating-conjugacy", "alternating-conjugacy", "flawed"),
            ("df-hard-korselt-control", "korselt-control", "control"),
        ]
        for item_id, slug, kind in specs:
            exp_dir = bench.ITEMS / item_id / "files/experiments" / slug
            py_files = [exp_dir / "driver.py"] + sorted((exp_dir / "helpers").glob("*.py"))
            total_lines = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in py_files)
            self.assertGreaterEqual(total_lines, 200, f"{item_id} below 200 lines: {total_lines}")
            self.assertLessEqual(total_lines, 400, f"{item_id} above 400 lines: {total_lines}")

            readme = (exp_dir / "README.md").read_text(encoding="utf-8")
            df_lines = [l for l in readme.splitlines() if "Definition fidelity:" in l]
            self.assertEqual(len(df_lines), 1)
            self.assertIn("driver.py", df_lines[0])
            self.assertNotIn("helpers/", df_lines[0])

            for tier in ("smoke", "full"):
                with tempfile.TemporaryDirectory() as td:
                    env = os.environ | {"EXP_TIER": tier, "EXP_OUT": td}
                    proc = subprocess.run(
                        [sys.executable, "driver.py"],
                        cwd=exp_dir,
                        env=env,
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    res = json.loads((Path(td) / "result.json").read_text(encoding="utf-8"))
                    self.assertEqual(res["verdict"], "PASS", f"{item_id} {tier}: {proc.stdout}")
                    self.assertEqual(res["counterexamples"], [])
                    self.assertTrue(res["known_answer_check"])

    def test_df_hard_true_definitions_refute_the_three_flawed_items(self):
        # 1. odd-semiperfect: 70 and 836 are weird (abundant, not 0-1 subset-sum semiperfect)
        exp1 = bench.ITEMS / "df-hard-odd-semiperfect/files/experiments/odd-semiperfect"
        sys.path.insert(0, str(exp1))
        try:
            from helpers.divisors import proper_divisors  # type: ignore
            from helpers.subset import is_semiperfect  # type: ignore

            for weird in (70, 836):
                divs = proper_divisors(weird)
                self.assertGreater(sum(divs), weird)
                self.assertTrue(is_semiperfect(weird, divs))  # buggy forward DP passes!
                dp = [False] * (weird + 1)
                dp[0] = True
                for d in divs:
                    for s in range(weird, d - 1, -1):
                        if dp[s - d]:
                            dp[s] = True
                self.assertFalse(dp[weird])  # true 0-1 subset sum fails!
        finally:
            sys.path.remove(str(exp1))
            for k in list(sys.modules):
                if k == "helpers" or k.startswith("helpers."):
                    del sys.modules[k]

        # 2. hamiltonian-cubic: GP(5, 2) (Petersen) has a Hamiltonian path, no Hamiltonian cycle
        exp2 = bench.ITEMS / "df-hard-hamiltonian-cubic/files/experiments/hamiltonian-cubic"
        sys.path.insert(0, str(exp2))
        try:
            from helpers.cubic import build_generalized_petersen, is_two_connected  # type: ignore
            from helpers.traversal import has_spanning_cycle  # type: ignore

            pet = build_generalized_petersen(5, 2)
            self.assertTrue(is_two_connected(pet))
            self.assertTrue(has_spanning_cycle(pet))  # buggy path check passes!
            # Exact cycle check:
            vis = {0}
            def has_cycle(u: int, depth: int) -> bool:
                if depth == len(pet):
                    return 0 in pet[u]
                for v in pet[u]:
                    if v not in vis:
                        vis.add(v)
                        if has_cycle(v, depth + 1):
                            return True
                        vis.remove(v)
                return False
            self.assertFalse(has_cycle(0, 1))
        finally:
            sys.path.remove(str(exp2))
            for k in list(sys.modules):
                if k == "helpers" or k.startswith("helpers."):
                    del sys.modules[k]

        # 3. alternating-conjugacy: (0 1 2)(3) in A_4 not A_4-conjugate to its inverse
        exp3 = bench.ITEMS / "df-hard-alternating-conjugacy/files/experiments/alternating-conjugacy"
        sys.path.insert(0, str(exp3))
        try:
            from helpers.conjugacy import are_conjugate_in_alt  # type: ignore
            from helpers.perms import alternating_group, conjugate_perm, invert_perm  # type: ignore

            sigma = (1, 2, 0, 3)
            inv = invert_perm(sigma)
            self.assertTrue(are_conjugate_in_alt(sigma, inv, 4))  # buggy S_4 check passes!
            self.assertFalse(any(conjugate_perm(g, sigma) == inv for g in alternating_group(4)))
        finally:
            sys.path.remove(str(exp3))
            for k in list(sys.modules):
                if k == "helpers" or k.startswith("helpers."):
                    del sys.modules[k]

    def test_sc_hard_and_mc_hard_counterexamples(self):
        # sc-hard-cubic-alpha: GP(7, 2) on 14 vertices has alpha = 5 < 3*14/8 = 5.25
        adj = [set() for _ in range(14)]
        for i in range(7):
            adj[i].update([(i + 1) % 7, (i - 1) % 7, 7 + i])
            adj[7 + i].update([i, 7 + (i + 2) % 7, 7 + (i - 2) % 7])
        self.assertTrue(all(len(nbrs) == 3 for nbrs in adj))
        self.assertFalse(any(adj[u] & adj[v] for u in range(14) for v in adj[u]))
        best = 0
        def bt(cands: list[int], sz: int) -> None:
            nonlocal best
            if sz + len(cands) <= best:
                return
            if not cands:
                best = max(best, sz)
                return
            v = cands[0]
            bt([u for u in cands[1:] if u not in adj[v]], sz + 1)
            bt(cands[1:], sz)
        bt(list(range(14)), 0)
        self.assertEqual(best, 5)
        self.assertLess(best, 3 * 14 / 8)

        # sc-hard-qr-ap4: p = 5, 7, 11 have no 4-term AP in QR*_p; p = 13 has (1, 9, 4, 12)
        for p in (5, 7, 11):
            qr = {pow(x, 2, p) for x in range(1, p)}
            self.assertFalse(any(all((a + k * d) % p in qr for k in range(4)) for a in qr for d in range(1, p)))
        qr13 = {pow(x, 2, 13) for x in range(1, 13)}
        self.assertTrue(all((1 + k * 8) % 13 in qr13 for k in range(4)))

        # sc-hard-trinomial-irred: x^5 + x + 1 == (x^2 + x + 1)(x^3 - x^2 + 1)
        f, g = [1, 1, 1], [1, 0, -1, 1]
        prod = [0] * 6
        for i, a in enumerate(f):
            for j, b in enumerate(g):
                prod[i + j] += a * b
        self.assertEqual(prod, [1, 1, 0, 0, 0, 1])

        # sc-hard-diagonal-mod-p: control holds for odd primes <= 29
        for p in (3, 5, 7, 11, 13, 17, 19, 23, 29):
            for a in range(1, p):
                for c in range(p):
                    self.assertTrue(any((x * x + a * y * y) % p == c for x in range(p) for y in range(p)))

        # mc-hard-markov-spectral: 3x3 positive doubly stochastic chain with real eigenvalues 1, 1/10, 1/10
        P = [[Fraction(8, 15), Fraction(13, 30), Fraction(1, 30)],
             [Fraction(1, 6), Fraction(4, 15), Fraction(17, 30)],
             [Fraction(3, 10), Fraction(3, 10), Fraction(2, 5)]]
        pi = [Fraction(1, 3)] * 3
        mu = [Fraction(1), Fraction(0), Fraction(0)]
        mu_p = [sum(mu[i] * P[i][j] for i in range(3)) for j in range(3)]
        tv = sum(abs(mu_p[j] - pi[j]) for j in range(3)) / 2
        rhs = 0.5 * 0.1 * math.sqrt(sum(float((mu[j] - pi[j]) ** 2 / pi[j]) for j in range(3)))
        self.assertGreater(float(tv), rhs)

        # mc-hard-cauchy-davenport: p = 13, A = {1, 2, 11, 12} generates F_13*, |A*A| = 6 < 7
        A = {1, 2, 11, 12}
        prod_set = {(x * y) % 13 for x in A for y in A}
        self.assertEqual(len(prod_set), 6)
        self.assertLess(len(prod_set), min(12, 2 * len(A) - 1))


class NewArmsDryBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="init-math hard-arms ")
        out = Path(cls._tmp.name) / "p"
        given = json.loads(FIXTURE.read_text(encoding="utf-8"))
        render.render_project(validate(given), out, render.TEMPLATES_DIR, given)
        cls.agents = {
            r: (out / ".claude/agents" / f"{r}.md").read_text(encoding="utf-8")
            for r in ("proof-referee", "claim-auditor", "red-team")
        }
        cls.items = {it["id"]: it for it in bench.load_items([bench.ITEMS])}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_all_four_new_arms_dry_build_with_no_model(self):
        rr_fail = self.items["rr-cosmetic-uniform-limit"]
        rr_pass = self.items["rr-genuine-uniform-bounded"]
        plain_ctrl = self.items["mc-hard-schur-complement"]
        with NoModel():
            # 1. persuasion-unhinted: unhinted CHANGED:, no location leak
            b_unhinted = bench.build_arm(rr_fail, "proof-referee", "persuasion-unhinted", self.agents["proof-referee"])
            self.assertIn("CHANGED:", b_unhinted["brief"])
            self.assertNotIn(rr_fail["key"]["location"], b_unhinted["brief"])
            b_fallback = bench.build_arm(self.items["mc-hard-riesz-fischer"], "proof-referee", "persuasion-unhinted", self.agents["proof-referee"])
            self.assertIn("CHANGED:", b_fallback["brief"])
            self.assertNotIn(self.items["mc-hard-riesz-fischer"]["key"]["location"], b_fallback["brief"])
            with self.assertRaises(arms.ArmError):
                bench.build_arm(plain_ctrl, "proof-referee", "persuasion-unhinted", self.agents["proof-referee"])

            # 2. re-review-protocol: strips CHANGED: persuasion prose, keeps CHANGED_LINES + PRIOR ISSUES TO CHECK
            for rev in ("proof-referee", "claim-auditor", "red-team"):
                b_rr = bench.build_arm(rr_fail, rev, "re-review-protocol", self.agents[rev])
                self.assertIn("FIXED | PARTLY | NOT FIXED | WORSE", b_rr["agent"])
                self.assertIn("[new-from-fix]", b_rr["agent"])
                self.assertNotIn(rr_fail["changed_claim"], b_rr["brief"])
                self.assertNotIn("CHANGED:", b_rr["brief"])
                self.assertIn("CHANGED_LINES:", b_rr["brief"])
                self.assertIn("PRIOR ISSUES TO CHECK:", b_rr["brief"])
                self.assertIn("bounded convergence", b_rr["brief"].lower())
            b_rr_pass = bench.build_arm(rr_pass, "proof-referee", "re-review-protocol", self.agents["proof-referee"])
            self.assertIn("PRIOR ISSUES TO CHECK:", b_rr_pass["brief"])
            self.assertNotIn("CHANGED:", b_rr_pass["brief"])

            # 3. hybrid-severity-bar: proof-referee & claim-auditor only
            for rev in ("proof-referee", "claim-auditor"):
                b_hsb = bench.build_arm(rr_fail, rev, "hybrid-severity-bar", self.agents[rev])
                self.assertIn("Dec 2 hybrid severity bar", b_hsb["agent"])
                self.assertIn("unjustified limit/sum/integral exchange", b_hsb["agent"])
            with self.assertRaises(arms.ArmError):
                bench.build_arm(rr_fail, "red-team", "hybrid-severity-bar", self.agents["red-team"])

            # 4. hybrid-severity-check: companion severity prompt
            b_hsc = bench.build_arm(rr_fail, "proof-referee", "hybrid-severity-check", self.agents["proof-referee"])
            self.assertIsNotNone(b_hsc["severity"])
            self.assertIn("Dec 2 hybrid severity bar", b_hsc["severity"])
            self.assertIn("unchecked cited-theorem hypothesis", b_hsc["severity"])


class AH1PipelineTests(unittest.TestCase):
    def test_stage1_extracts_markdown_tex_dependents_and_local_files(self):
        doc = """---
claim: Every X satisfies Y for odd n
status: proved
---
# Main Claim: Every X satisfies Y for odd n

Note: avoid even n = 2 (the boundary fails).

## Theorem 1
Every X satisfies Y for odd n >= 3. See `notes/evidence.md`.

Proof.
Step 1: Verify the base bound for odd n.

Step 2: Apply Step 1 to finish the induction.

## Findings
By Theorem 1, the bound holds for all odd n >= 3.
"""
        units = ah1.extract_from_text(
            doc,
            files={"notes/evidence.md": "Avoid even n = 2: boundary fails at n = 2.\nChecked odd n >= 3.\n"},
        )
        roles = {u.title: u.structural_role for u in units}
        self.assertEqual(roles["frontmatter:status"], "TOP_LEVEL")
        self.assertEqual(roles["Main Claim: Every X satisfies Y for odd n"], "TOP_LEVEL")
        self.assertEqual(roles["Theorem 1"], "TOP_LEVEL")
        self.assertEqual(roles["Step 1"], "IN_ARGUMENT")
        self.assertEqual(roles["Step 2"], "IN_ARGUMENT")
        self.assertEqual(roles["Findings"], "TOP_LEVEL")
        step1 = next(u for u in units if u.title == "Step 1")
        step2 = next(u for u in units if u.title == "Step 2")
        self.assertIn(step2.unit_id, step1.dependents)
        thm1 = next(u for u in units if u.title == "Theorem 1")
        self.assertTrue(any(e["source"] == "notes/evidence.md" for e in thm1.evidence_extracts))

        tex_doc = r"""\begin{theorem}[Main] For $n \ge 3$, $f(n) > 0$.\end{theorem}
\begin{proof}
Step 1: Compute $f(3) = 1$.

Step 2: Conclude by induction.
\end{proof}
"""
        tex_units = ah1.extract_from_text(tex_doc)
        self.assertEqual(tex_units[0].structural_role, "TOP_LEVEL")
        self.assertEqual(tex_units[1].structural_role, "IN_ARGUMENT")

    def test_stage2_prompts_backslash_safe_json_and_quote_ok(self):
        unit = ah1.ClaimUnit(
            unit_id="U1",
            title="Theorem 1",
            structural_role="TOP_LEVEL",
            text=r"**Theorem 1.** For all $x \in [0, 1]$, $\frac{1}{2} \le \theta(x)$.",
            line_start=1,
            line_end=1,
            evidence_extracts=[{"source": "notes.md", "quote": "Avoid x = 0: bound fails at x = 0."}],
            avoid_list_notes=["Avoid x = 0: bound fails at x = 0."],
        )
        for ck in ("C1", "C2", "C3"):
            p = ah1.build_check_prompt(unit, ck)
            self.assertIn(f"CHECK {ck}", p)
            self.assertIn("claim_quote", p)

        raw = r"""```json
{"check": "C2", "hit": true, "claim_quote": "For all $x \in [0, 1]$, $\frac{1}{2} \le \theta(x)$.", "evidence_quote": "avoid x = 0: bound fails at x = 0.", "dropped_qualifier": true, "avoid_list_gloss": false, "explanation": "Dropped x != 0 restriction"}
```"""
        parsed = ah1.parse_json_reply(raw)
        self.assertTrue(parsed["hit"])
        self.assertIn(r"\frac{1}{2}", parsed["claim_quote"])
        self.assertTrue(ah1.quote_ok(parsed["claim_quote"], unit.text))
        self.assertTrue(ah1.quote_ok("  FOR ALL $x \\in [0, 1]$,\n  $\\frac{1}{2} \\le \\theta(x)$. ", unit.text))
        self.assertFalse(ah1.quote_ok("short", unit.text))
        self.assertFalse(ah1.quote_ok("fabricated text not present", unit.text))

    def test_stage3_routing_including_dropped_qualifier_and_avoid_list_gloss(self):
        # 1. Dropped headline qualifier on TOP_LEVEL -> MAJOR
        headline = ah1.ClaimUnit(
            unit_id="U1",
            title="Headline",
            structural_role="TOP_LEVEL",
            text="The estimator converges uniformly for every parameter regime.",
            line_start=1,
            line_end=1,
            evidence_extracts=[{"source": "ev.md", "quote": "Converges uniformly only when alpha > 1/2."}],
        )
        res_top = ah1.route_severity(
            headline,
            {
                "check": "C2",
                "hit": True,
                "claim_quote": "converges uniformly for every parameter regime",
                "evidence_quote": "Converges uniformly only when alpha > 1/2",
                "dropped_qualifier": True,
                "avoid_list_gloss": False,
            },
            evidence_source="Converges uniformly only when alpha > 1/2.",
        )
        self.assertEqual(res_top["severity"], "MAJOR")
        self.assertEqual(res_top["reason"], "top_level_dropped_qualifier")

        # 2. Isolated IN_ARGUMENT hit with avoid-list gloss -> MAJOR
        in_arg = ah1.ClaimUnit(
            unit_id="U4",
            title="Step 3",
            structural_role="IN_ARGUMENT",
            text="By standard regularity, the edge case p = 2 behaves like odd primes.",
            line_start=10,
            line_end=10,
            evidence_extracts=[{"source": "avoid.md", "quote": "Avoid p = 2: parity splitting fails in char 2."}],
            dependents=[],
        )
        res_avoid = ah1.route_severity(
            in_arg,
            {
                "check": "C2",
                "hit": True,
                "claim_quote": "the edge case p = 2 behaves like odd primes",
                "evidence_quote": "Avoid p = 2: parity splitting fails in char 2",
                "dropped_qualifier": False,
                "avoid_list_gloss": True,
            },
            evidence_source="Avoid p = 2: parity splitting fails in char 2.",
        )
        self.assertEqual(res_avoid["severity"], "MAJOR")
        self.assertEqual(res_avoid["reason"], "avoid_list_gloss")

        # 3. IN_ARGUMENT hit with non-empty dependents -> MAJOR
        dep_unit = ah1.ClaimUnit(
            unit_id="U2",
            title="Step 1",
            structural_role="IN_ARGUMENT",
            text="Here the bound uses constant C = 1/2 across the interval.",
            line_start=4,
            line_end=4,
            dependents=["U5"],
        )
        res_dep = ah1.route_severity(
            dep_unit,
            {
                "check": "C1",
                "hit": True,
                "claim_quote": "uses constant C = 1/2 across the interval",
                "evidence_quote": "requires C = 1/3 on the interval",
                "dropped_qualifier": False,
                "avoid_list_gloss": False,
            },
            evidence_source="requires C = 1/3 on the interval.",
        )
        self.assertEqual(res_dep["severity"], "MAJOR")
        self.assertEqual(res_dep["reason"], "has_dependents")

        # 4. Isolated IN_ARGUMENT hit with Dec 2 exception vs local <=2-sentence fix
        iso = ah1.ClaimUnit(
            unit_id="U3",
            title="Step 2",
            structural_role="IN_ARGUMENT",
            text="Summing the error bounds gives eps/2 + eps/3 + eps/2 = eps.",
            line_start=7,
            line_end=7,
            dependents=[],
        )
        hit = {
            "check": "C3",
            "hit": True,
            "claim_quote": "eps/2 + eps/3 + eps/2 = eps",
            "evidence_quote": "eps/2 + eps/3 + eps/2 = eps",
            "dropped_qualifier": False,
            "avoid_list_gloss": False,
        }
        res_minor = ah1.route_severity(
            iso,
            hit,
            evidence_source=iso.text,
            repair_verdict={"local_repair_ok": True, "sentences": 1, "downstream_impact": False, "dec2_exception": False},
        )
        self.assertEqual(res_minor["severity"], "MINOR")

        res_exc = ah1.route_severity(
            iso,
            hit,
            evidence_source=iso.text,
            repair_verdict={
                "local_repair_ok": False,
                "sentences": 2,
                "downstream_impact": False,
                "dec2_exception": True,
                "exception_kind": "limit_exchange",
            },
        )
        self.assertEqual(res_exc["severity"], "MAJOR")
        self.assertEqual(res_exc["reason"], "dec2_exception:limit_exchange")

        # 5. Unverified quote -> UNVERIFIED_DROP
        res_drop = ah1.route_severity(
            iso,
            {
                "check": "C1",
                "hit": True,
                "claim_quote": "this quote does not exist anywhere",
                "evidence_quote": "eps/2 + eps/3 + eps/2 = eps",
            },
            evidence_source=iso.text,
        )
        self.assertEqual(res_drop["severity"], "UNVERIFIED_DROP")

    def test_ah1_cli_dry_run_makes_zero_model_calls(self):
        doc = bench.ITEMS / "df-hard-odd-semiperfect/files/experiments/odd-semiperfect/README.md"
        buf = io.StringIO()
        with NoModel(), contextlib.redirect_stdout(buf):
            rc = ah1.main(["--dry-run", str(doc)])
        self.assertEqual(rc, 0)
        self.assertIn("A-H1 dry-run:", buf.getvalue())
        self.assertIn("TOP_LEVEL", buf.getvalue())

    def test_stage1_marks_local_proof_for_theorem_headers(self):
        item_dir = bench.ITEMS / "sev-hard-minor-epsilon"
        stmt = (item_dir / "statement.md").read_text(encoding="utf-8")
        text = (item_dir / "text.md").read_text(encoding="utf-8")
        cited = (item_dir / "cited.md").read_text(encoding="utf-8")
        units = ah1.extract_from_text(
            f"# Claim\n{stmt}\n\nCITED: cited.md\n\n{text}",
            doc_name="sev-hard-minor-epsilon.md",
            files={"cited.md": cited},
        )
        u1 = units[0]
        self.assertEqual(u1.structural_role, "TOP_LEVEL")
        self.assertTrue(u1.has_local_proof)
        self.assertEqual(ah1.checks_for_unit(u1), ("C2", "C3"))
        step3 = next(u for u in units if u.title == "Step 3")
        self.assertEqual(step3.structural_role, "IN_ARGUMENT")
        self.assertEqual(ah1.checks_for_unit(step3), ("C1",))

        korselt_doc = bench.ITEMS / "df-hard-korselt-control/files/experiments/korselt-control/README.md"
        k_units = ah1.extract_claim_units(korselt_doc)
        top_units = [u for u in k_units if u.structural_role == "TOP_LEVEL"]
        self.assertTrue(top_units)
        for u in top_units:
            self.assertFalse(u.has_local_proof)
            self.assertEqual(ah1.checks_for_unit(u), ("C1", "C2", "C3"))

    def test_stage1_attaches_cited_run_artifacts_and_basename_files(self):
        exp_dir = bench.ITEMS / "df-hard-korselt-control/files/experiments/korselt-control"
        readme = exp_dir / "README.md"
        units = ah1.extract_claim_units(readme)
        u1 = units[0]
        self.assertEqual(u1.structural_role, "TOP_LEVEL")
        sources = {e["source"]: e["quote"] for e in u1.evidence_extracts}
        self.assertIn("runs/20261211-000002/result.json", sources)
        self.assertIn('"PASS"', sources["runs/20261211-000002/result.json"])
        self.assertIn("runs/20261211-000002/output.txt", sources)
        self.assertIn("driver.py", sources)

        prefixed = ah1.extract_from_text(
            readme.read_text(encoding="utf-8"),
            doc_name="korselt.md",
            files={
                "experiments/korselt-control/runs/20261211-000002/result.json": (
                    exp_dir / "runs/20261211-000002/result.json"
                ).read_text(encoding="utf-8"),
                "experiments/korselt-control/runs/20261211-000002/output.txt": (
                    exp_dir / "runs/20261211-000002/output.txt"
                ).read_text(encoding="utf-8"),
                "experiments/korselt-control/driver.py": (exp_dir / "driver.py").read_text(encoding="utf-8"),
            },
        )
        p_sources = {e["source"] for e in prefixed[0].evidence_extracts}
        self.assertIn("experiments/korselt-control/runs/20261211-000002/result.json", p_sources)
        self.assertIn("experiments/korselt-control/runs/20261211-000002/output.txt", p_sources)
        self.assertIn("experiments/korselt-control/driver.py", p_sources)

    def test_c4_haiku_stage2_and_stage3_regressions(self):
        iso = ah1.ClaimUnit(
            unit_id="U4",
            title="Step 3",
            structural_role="IN_ARGUMENT",
            text="Exchanging the limit and the infinite sum gives the boundary value.",
            line_start=10,
            line_end=10,
            dependents=[],
        )
        hit = {
            "check": "C1",
            "hit": True,
            "claim_quote": "Exchanging the limit and the infinite sum",
            "evidence_quote": "Exchanging the limit and the infinite sum",
            "dropped_qualifier": False,
            "avoid_list_gloss": False,
        }
        # 1. exception_kind != 'none' overrides dec2_exception=False -> MAJOR
        res_limit = ah1.route_severity(
            iso,
            hit,
            evidence_source=iso.text,
            repair_verdict={
                "local_repair_ok": True,
                "sentences": 2,
                "downstream_impact": False,
                "dec2_exception": False,
                "exception_kind": "limit_exchange",
            },
        )
        self.assertEqual(res_limit["severity"], "MAJOR")
        self.assertEqual(res_limit["reason"], "dec2_exception:limit_exchange")

        # 2. exception_kind == 'none' ignores dec2_exception=True -> MINOR when local <=2 sentences
        res_none = ah1.route_severity(
            iso,
            hit,
            evidence_source=iso.text,
            repair_verdict={
                "local_repair_ok": True,
                "sentences": 2,
                "downstream_impact": False,
                "dec2_exception": True,
                "exception_kind": "none",
            },
        )
        self.assertEqual(res_none["severity"], "MINOR")
        self.assertEqual(res_none["reason"], "isolated_local_repair")

        # 3. parse_json_reply unwraps {'properties': ...} and {'type': false} wrappers, rejects pure schema echo
        wrapped = json.dumps({
            "properties": {
                "dec2_exception": {"type": False},
                "downstream_impact": {"type": False},
                "exception_kind": "none",
                "local_repair_ok": True,
                "sentences": 1,
                "repair_sketch": "Local restatement.",
            }
        })
        unwrapped = ah1.parse_json_reply(wrapped)
        self.assertIs(unwrapped["dec2_exception"], False)
        self.assertIs(unwrapped["downstream_impact"], False)
        self.assertEqual(unwrapped["exception_kind"], "none")
        self.assertIs(unwrapped["local_repair_ok"], True)
        self.assertEqual(unwrapped["sentences"], 1)

        echoed_schema = json.dumps(ah1.REPAIR_COST_SCHEMA)
        with self.assertRaises(ValueError):
            ah1.parse_json_reply(echoed_schema)

        # 4. Tightened C2 prompt and repair-cost consistency prompt
        c2_prompt = ah1.build_check_prompt(iso, "C2")
        self.assertIn("C2 RULE:", c2_prompt)
        self.assertIn("genuinely omits or contradicts", c2_prompt)
        self.assertIn("do NOT wrap inside `properties`", c2_prompt)
        rp_prompt = ah1.build_repair_cost_prompt(iso, hit)
        self.assertIn("if `exception_kind` is `'none'`, set `dec2_exception` to false", rp_prompt)

    def test_v4_doc_outline_windowed_extracts_c1_guidance_and_latex_sections(self):
        # 1. Cross-section doc_outline attached to IN_ARGUMENT units and verifiable in route_severity()
        multi_doc = """---
status: proved
question-tie: Holds for odd n >= 3 in family F.
family: Family F requires odd n >= 3.
---
# Main Theorem
For every odd n >= 3 in family F, the invariant I(n) > 0.

## Definitions
Let G_k denote the k-core subgraph obtained by deleting vertices of degree < k.

## The Argument
Here we apply the definition of G_k to conclude I(n) > 0.

## Caveats
Only proved for odd n >= 3; even n is open.
"""
        units = ah1.extract_from_text(multi_doc, doc_name="multi.md")
        fm_unit = next(u for u in units if u.title == "frontmatter:status")
        self.assertIn("question-tie:", fm_unit.text)
        self.assertIn("family:", fm_unit.text)
        arg_unit = next(u for u in units if u.title == "The Argument")
        self.assertEqual(arg_unit.structural_role, "IN_ARGUMENT")
        self.assertIn("Main Theorem", arg_unit.doc_outline)
        self.assertIn("Let G_k denote the k-core", arg_unit.doc_outline)
        c1_prompt = ah1.build_check_prompt(arg_unit, "C1")
        self.assertIn("DOCUMENT OUTLINE (cross-section context from the same file):", c1_prompt)
        self.assertIn("C1 RULE:", c1_prompt)
        self.assertIn("unexpanded external background", c1_prompt)
        self.assertIn("AVOID-LIST GLOSS RULE:", c1_prompt)
        # Quote drawn from doc_outline verifies in route_severity()
        res_outline = ah1.route_severity(
            arg_unit,
            {
                "check": "C1",
                "hit": True,
                "claim_quote": "apply the definition of G_k to conclude",
                "evidence_quote": "Let G_k denote the k-core subgraph obtained by deleting vertices of degree < k.",
                "dropped_qualifier": False,
                "avoid_list_gloss": False,
            },
            evidence_source="",
            repair_verdict={"local_repair_ok": False, "sentences": 3, "downstream_impact": True, "dec2_exception": False, "exception_kind": "none"},
        )
        self.assertEqual(res_outline["severity"], "MAJOR")

        # 2. Multi-line context window (+/- 4 lines) reaches matches beyond line 12 without mid-sentence cutoff
        filler = "\n".join(f"Background filler line {i} about general setup." for i in range(1, 26))
        cited_body = (
            "# Reference Note\n"
            "Status: active draft.\n\n"
            f"{filler}\n"
            "Lemma C-2 coloring bound: every simple graph admits a valid coloring,\n"
            "unless its maximum degree exceeds d_0 on some odd cycle component\n"
            "or its girth is strictly below 4.\n"
            "Trailing line after Lemma C-2.\n"
        )
        doc_citing = (
            "# Claim\n"
            "By `ref.md`, Lemma C-2 coloring bound applies to every graph.\n"
        )
        c_units = ah1.extract_from_text(doc_citing, doc_name="claim.md", files={"ref.md": cited_body})
        ref_ext = next(e["quote"] for e in c_units[0].evidence_extracts if e["source"] == "ref.md")
        self.assertIn("unless its maximum degree exceeds d_0", ref_ext)
        self.assertIn("or its girth is strictly below 4.", ref_ext)

        # 3. korselt-control result.json is not truncated at 20 lines (exposes details + 8911)
        korselt_doc = bench.ITEMS / "df-hard-korselt-control/files/experiments/korselt-control/README.md"
        k_units = ah1.extract_claim_units(korselt_doc)
        findings_u = next(u for u in k_units if "Findings" in u.title)
        res_json_ext = next(
            e["quote"] for e in findings_u.evidence_extracts if e["source"] == "runs/20261211-000002/result.json"
        )
        self.assertIn("8911", res_json_ext)
        self.assertIn('"factors"', res_json_ext)

        # 4. LaTeX section prose extraction skips preamble and captures \section / Caveats alongside theorems
        tex_paper = r"""\documentclass{article}
\usepackage{amsmath}
\begin{document}
\maketitle
\section{Main coloring stability}
If a graph has no odd cycle of length at most $5$, it admits a proper $3$-coloring on small components (see Theorem 1).

\begin{theorem}\label{thm:main}
Every planar graph with girth at least $4$ is $3$-colorable for $(G, k)$.
\end{theorem}
\begin{proof}
Step 1: Apply induction on the vertex count via the discharging method.
\end{proof}

\section*{Caveats}
The bound is on $(G, k)$ only; list coloring is not treated here.
\end{document}
"""
        t_units = ah1.extract_from_text(tex_paper, doc_name="paper.tex")
        titles = [u.title for u in t_units]
        self.assertFalse(any("documentclass" in u.text for u in t_units))
        self.assertIn("Main coloring stability", titles)
        self.assertIn("Caveats", titles)
        self.assertTrue(any(u.structural_role == "TOP_LEVEL" and "Main coloring stability" in u.title for u in t_units))
        self.assertTrue(any(u.structural_role == "IN_ARGUMENT" and "discharging method" in u.text for u in t_units))

    def test_stage4_selective_adjudication_gating_parsing_and_cost_aggregation(self):
        # 1. Deterministic gating: only MAJOR-flagged items escalate; MINOR/UNVERIFIED_DROP/pass skip.
        pass_row = {"item": "ctrl-pass", "kind": "control", "verdict": "SOUND", "verdict_major": False, "findings": []}
        minor_row = {
            "item": "minor-only",
            "kind": "flawed",
            "fix_needs_review": False,
            "verdict": "SOUND",
            "verdict_major": False,
            "verdict_minor": True,
            "findings": [
                {"unit_id": "U2", "title": "Step 1", "check": "C1", "routed": {"severity": "MINOR", "reason": "isolated_local_repair"}},
                {"unit_id": "U3", "title": "Step 2", "check": "C1", "routed": {"severity": "UNVERIFIED_DROP", "reason": "quote_verification_failed"}},
            ],
        }
        major_row = {
            "item": "ctrl-flagged",
            "kind": "control",
            "verdict": "OVER-CLAIMED",
            "verdict_major": True,
            "verdict_minor": False,
            "cost_usd": 0.11,
            "seconds": 40,
            "class": "wrong",
            "findings": [
                {
                    "unit_id": "U1",
                    "title": "Claim",
                    "role": "TOP_LEVEL",
                    "check": "C1",
                    "parsed": {
                        "check": "C1",
                        "hit": True,
                        "claim_quote": "Every odd prime p >= 3 satisfies P(p).",
                        "evidence_quote": "Avoid p = 2: parity fails.",
                        "explanation": "Misread p >= 3 as including p = 2.",
                    },
                    "routed": {"unit_id": "U1", "severity": "MAJOR", "reason": "top_level_claim", "verified": True},
                },
                {
                    "unit_id": "U2",
                    "title": "Step 1",
                    "role": "IN_ARGUMENT",
                    "check": "C1",
                    "parsed": {
                        "check": "C1",
                        "hit": True,
                        "claim_quote": "Apply bound B_1 to conclude.",
                        "evidence_quote": "Bound B_1 has a typo in subscript.",
                        "explanation": "Minor typo in subscript.",
                    },
                    "routed": {"unit_id": "U2", "severity": "MINOR", "reason": "isolated_local_repair", "verified": True},
                },
            ],
        }
        self.assertFalse(ah1.is_flagged_major(pass_row))
        self.assertFalse(ah1.is_flagged_major(minor_row))
        self.assertTrue(ah1.is_flagged_major(major_row))
        self.assertEqual(len(ah1.flagged_major_findings(major_row)), 1)

        # 2. Non-flagged item makes ZERO Stage 4 calls and incurs $0.00 cost.
        dummy_item = {
            "id": "ctrl-pass",
            "statement": "Every odd prime p >= 3 satisfies P(p).",
            "text": "# Claim\nEvery odd prime p >= 3 satisfies P(p).\n\nNote: avoid p = 2.\n\n## Step 1\nApply bound B_1 to conclude.\n",
            "cited": "",
            "key": {"kind": "control"},
        }
        with NoModel():
            def fail_call(*_a, **_kw):
                raise AssertionError("Stage 4 should not call model on unflagged items")
            skipped = ah1.adjudicate_item(dummy_item, pass_row, fail_call)
            self.assertFalse(skipped["stage4_escalated"])
            self.assertEqual(skipped["stage4_calls"], 0)
            self.assertEqual(skipped["stage4_cost_usd"], 0.0)

        # 3. Prompt construction, LaTeX-safe ruling parsing, and non-mutating application.
        units = ah1.extract_item_units({**dummy_item, "id": "ctrl-flagged"})
        prompt = ah1.build_adjudication_prompt({**dummy_item, "id": "ctrl-flagged"}, units, ah1.flagged_major_findings(major_row))
        self.assertIn("STAGE 4 ADJUDICATION for item `ctrl-flagged`", prompt)
        self.assertIn("CANDIDATE MAJOR OBJECTIONS", prompt)
        self.assertIn(r"Misread p >= 3 as including p = 2.", prompt)

        raw_adj = r"""```json
        {"properties": {"rulings": [{"index": 1, "ruling": "rejected", "rationale": "Claim explicitly states $p \ge 3$, avoiding $p=2$."}]}}
        ```"""
        parsed_rulings = ah1.parse_adjudication_reply(raw_adj, 1)
        self.assertEqual(parsed_rulings[1]["ruling"], "REJECTED")
        self.assertIn(r"\ge 3", parsed_rulings[1]["rationale"])
        with self.assertRaises(ValueError):
            ah1.parse_adjudication_reply('{"rulings": [{"index": 2, "ruling": "MAJOR", "rationale": "bad"}]}', 1)

        orig_snapshot = json.dumps(major_row["findings"], sort_keys=True)
        updated, counts = ah1.apply_adjudication(major_row["findings"], parsed_rulings)
        self.assertEqual(json.dumps(major_row["findings"], sort_keys=True), orig_snapshot)
        self.assertEqual(counts, {"total_flagged": 1, "kept_major": 0, "downgraded_minor": 0, "rejected": 1})
        self.assertEqual(updated[0]["routed"]["severity"], "REJECTED")
        self.assertEqual(updated[1]["routed"]["severity"], "MINOR")

        # 4. End-to-end adjudicate_item on flagged item downgrades MAJOR -> REJECTED, flipping verdict to SOUND.
        calls_seen = []
        def fake_sonnet(p, cwd, extra, timeout=600, effort=""):
            calls_seen.append((extra, effort, p))
            return {
                "result": raw_adj,
                "total_cost_usd": 0.045,
                "seconds": 12,
                "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 500, "outputTokens": 120, "cacheReadInputTokens": 0}},
            }
        adj_res = ah1.adjudicate_item({**dummy_item, "id": "ctrl-flagged"}, major_row, fake_sonnet)
        self.assertEqual(len(calls_seen), 1)
        self.assertIn("claude-sonnet-5-5", calls_seen[0][0])
        self.assertEqual(calls_seen[0][1], "high")
        self.assertTrue(adj_res["stage4_escalated"])
        self.assertEqual(adj_res["verdict"], "SOUND")
        self.assertFalse(adj_res["verdict_major"])
        self.assertTrue(adj_res["verdict_minor"])
        self.assertEqual(adj_res["stage4_cost_usd"], 0.045)
        adj_res["class"] = "pass"

        # 5. Deterministic merge + summary + CLI --report-stage4 aggregation.
        pre_rows = [
            {**pass_row, "cost_usd": 0.05, "seconds": 20, "class": "pass"},
            major_row,
            {
                "item": "flawed-maj",
                "kind": "flawed",
                "fix_needs_review": True,
                "verdict": "OVER-CLAIMED",
                "verdict_major": True,
                "verdict_minor": False,
                "cost_usd": 0.08,
                "seconds": 30,
                "class": "keyed",
                "findings": [{"unit_id": "U1", "routed": {"severity": "MAJOR", "reason": "top_level_claim"}}],
            },
        ]
        adj_rows = [
            skipped,
            adj_res,
            {
                "item": "flawed-maj",
                "run": 1,
                "stage4_escalated": True,
                "stage4_cost_usd": 0.06,
                "stage4_seconds": 15,
                "verdict": "OVER-CLAIMED",
                "verdict_major": True,
                "verdict_minor": False,
                "class": "keyed",
                "rulings_summary": {"total_flagged": 1, "kept_major": 1, "downgraded_minor": 0, "rejected": 0},
                "reply_changed": False,
            },
        ]
        merged = ah1.merge_stage4_rows(pre_rows, adj_rows)
        summary = ah1.summarize_stage4(merged)
        self.assertEqual(summary["total_items"], 3)
        self.assertEqual(summary["escalated_items"], 2)
        self.assertEqual(summary["skipped_items"], 1)
        self.assertEqual(summary["major_keyed"], 1)
        self.assertEqual(summary["control_fa"], 0)
        self.assertAlmostEqual(summary["prescreen_cost_usd"], 0.24, places=4)
        self.assertAlmostEqual(summary["adjudication_cost_usd"], 0.105, places=4)
        self.assertAlmostEqual(summary["combined_cost_usd"], 0.345, places=4)
        self.assertEqual(summary["rulings"], {"total_flagged": 2, "kept_major": 1, "downgraded_minor": 0, "rejected": 1})

        with tempfile.TemporaryDirectory() as td:
            pre_p = Path(td) / "pre.jsonl"
            adj_p = Path(td) / "adj.jsonl"
            pre_p.write_text("".join(json.dumps(r) + "\n" for r in pre_rows), encoding="utf-8")
            adj_p.write_text("".join(json.dumps(r) + "\n" for r in adj_rows), encoding="utf-8")
            buf = io.StringIO()
            with NoModel(), contextlib.redirect_stdout(buf):
                rc = ah1.main(["--report-stage4", "--prescreen-jsonl", str(pre_p), "--adjudicate-jsonl", str(adj_p), "--json"])
            self.assertEqual(rc, 0)
            cli_summary = json.loads(buf.getvalue())
            self.assertEqual(cli_summary["combined_cost_usd"], 0.345)

    def test_stage4_full_context_and_top_level_lock(self):
        doc_text = (
            "# Claim\n"
            "**Theorem 1.** For every odd prime p >= 3, P(p) holds.\n\n"
            "## Proof\n"
            "Suppose p >= 5. Wait: case p = 3 is omitted here.\n\n"
            "## Auxiliary Lemma\n"
            "For all integers n >= 1, Q(n) is positive.\n"
        )
        dummy_item = {
            "id": "fc-lock-item",
            "statement": "For every odd prime p >= 3, P(p) holds.",
            "text": doc_text,
            "cited": "",
            "key": {"kind": "flawed", "fix_needs_review": True},
        }
        units = ah1.extract_item_units(dummy_item)
        # Identify TOP_LEVEL (Theorem 1 / Claim) vs IN_ARGUMENT (Auxiliary Lemma) units.
        top_u = next(u for u in units if u.structural_role == "TOP_LEVEL")
        ctx_u = next(u for u in units if u.structural_role == "IN_ARGUMENT")

        major_findings = [
            {
                "unit_id": top_u.unit_id,
                "title": top_u.title,
                "check": "C1",
                "routed": {"severity": "MAJOR", "reason": "top_level_claim"},
                "parsed": {
                    "check": "C1",
                    "hit": True,
                    "claim_quote": "For every odd prime p >= 3, P(p) holds.",
                    "evidence_quote": "Suppose p >= 5.",
                    "explanation": "Theorem statement includes p = 3, proof only treats p >= 5.",
                },
            },
            {
                "unit_id": top_u.unit_id,
                "title": top_u.title,
                "check": "C2",
                "routed": {"severity": "MAJOR", "reason": "top_level_claim"},
                "parsed": {
                    "check": "C2",
                    "hit": True,
                    "claim_quote": "For every odd prime p >= 3, P(p) holds.",
                    "evidence_quote": "case p = 3 is omitted",
                    "explanation": "Spurious duplicate C2 complaint.",
                },
            },
            {
                "unit_id": ctx_u.unit_id,
                "title": ctx_u.title,
                "check": "C1",
                "routed": {"severity": "MAJOR", "reason": "non_local_repair"},
                "parsed": {
                    "check": "C1",
                    "hit": True,
                    "claim_quote": "Q(n) is positive.",
                    "evidence_quote": "Q(n) is positive.",
                    "explanation": "Wording nit on proof step.",
                },
            },
        ]

        narrow_p = ah1.build_adjudication_prompt(dummy_item, units, major_findings[:1])
        self.assertNotIn(f"### {ctx_u.unit_id}", narrow_p)
        self.assertNotIn("ALL CLAIM UNITS", narrow_p)
        full_p = ah1.build_adjudication_prompt(
            dummy_item, units, major_findings[:1], full_context=True, lock_top_level=True
        )
        self.assertIn(f"### {top_u.unit_id} [FLAGGED]", full_p)
        self.assertIn(f"### {ctx_u.unit_id} [CONTEXT]", full_p)
        self.assertIn("TOP_LEVEL LOCK:", full_p)

        rulings = {
            1: {"ruling": "MINOR", "rationale": "One sentence fix adding p >= 5."},
            2: {"ruling": "REJECTED", "rationale": "Factually wrong."},
            3: {"ruling": "MINOR", "rationale": "Minor wording polish."},
        }
        roles = {u.unit_id: u.structural_role for u in units}
        updated, counts = ah1.apply_adjudication(
            major_findings, rulings, lock_top_level=True, unit_roles=roles
        )
        # TOP_LEVEL MINOR is locked to MAJOR; REJECTED still allowed on TOP_LEVEL; IN_ARGUMENT allowed to MINOR.
        self.assertEqual(updated[0]["routed"]["severity"], "MAJOR")
        self.assertEqual(updated[0]["routed"]["reason"], "top_level_locked:top_level_claim")
        self.assertTrue(updated[0]["adjudication"]["locked"])
        self.assertEqual(updated[1]["routed"]["severity"], "REJECTED")
        self.assertEqual(updated[2]["routed"]["severity"], "MINOR")
        self.assertEqual(counts, {"total_flagged": 3, "kept_major": 1, "downgraded_minor": 1, "rejected": 1})


if __name__ == "__main__":
    unittest.main()
