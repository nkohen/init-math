"""Tests for D5 cross-model audit (`bin/cross-audit` and `bin/gate-stamp --kind audit`)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
GATE_STAMP = REPO / "skills/init-math/scripts/templates/modules/08-commit_gate/files/bin/gate-stamp"
CROSS_AUDIT = REPO / "skills/init-math/scripts/templates/modules/08-commit_gate/files/bin/cross-audit"
LEAK_NUDGE = REPO / "skills/init-math/scripts/templates/modules/05-gates/files/@claude+antigravity/hooks/brief-leak-nudge.py"


CORE_HOOKS = REPO / "skills/init-math/scripts/templates/core/files/hooks"


def _load(name: str, path: Path):
    if str(CORE_HOOKS) not in sys.path:
        sys.path.insert(0, str(CORE_HOOKS))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class CrossAuditTests(unittest.TestCase):
    def setUp(self):
        self.gs = _load("gs_d5", GATE_STAMP)
        self.ca = _load("ca_d5", CROSS_AUDIT)
        self.leak = _load("leak_d5", LEAK_NUDGE)
        self.tmp = tempfile.TemporaryDirectory(prefix="cross-audit-test-")
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / "bin").mkdir()
        (self.root / "bin/gate-stamp").write_text(GATE_STAMP.read_text(encoding="utf-8"), encoding="utf-8")
        (self.root / "bin/cross-audit").write_text(CROSS_AUDIT.read_text(encoding="utf-8"), encoding="utf-8")
        (self.root / ".gates").mkdir()
        (self.root / "work").mkdir()
        (self.root / "project.toml").write_text(
            '[review]\nlimit = 2\n'
            '[gates.cross_audit]\nevery = 3\n'
            '[gates.verdicts]\n'
            'claim-auditor = ["SOUND"]\n'
            'proof-referee = ["CLEAN", "CLEAN-MINOR"]\n'
            'red-team = ["SURVIVED"]\n'
            '[gates.failing]\n'
            'claim-auditor = ["OVER-CLAIMED", "UNSUPPORTED"]\n'
            'proof-referee = ["NEEDS-WORK"]\n'
            'red-team = ["REFUTED"]\n',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _add_doc(self, rel: str, text: str) -> str:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return self.gs.blob_of(self.root, rel)

    def _stamp_raw(self, gate: str, rel: str, blob: str, verdict: str, model: str,
                   kind: str = "review", ts: str = "2026-12-10T00:00:00", pass_: bool | None = None):
        if pass_ is None:
            pass_ = verdict in self.gs.verdicts(self.root).get(gate, [])
        with (self.root / ".gates" / "dispatches.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "id": f"d-{gate}-{kind}-{rel}-{ts}", "gate": gate, "path": rel, "blob": blob,
                "ts": ts, "model": model,
            }) + "\n")
        with (self.root / ".gates" / "stamps.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "id": f"s-{gate}-{kind}-{rel}-{ts}", "gate": gate, "path": rel, "blob": blob,
                "verdict": verdict, "pass": pass_, "kind": kind, "model": model, "ts": ts,
                "excerpt": f"Reviewed: {rel}\nVerdict: {verdict}\nFull review body text here.",
            }) + "\n")

    def test_no_literal_severity_check_string(self):
        self.assertNotIn("severity-check", GATE_STAMP.read_text(encoding="utf-8"))
        self.assertNotIn("severity-check", CROSS_AUDIT.read_text(encoding="utf-8"))

    def test_gate_stamp_audit_non_blocking_and_clears_one_family(self):
        rel = "work/p.md"
        blob = self._add_doc(rel, "---\nstatus: proved\n---\n# P\n**Theorem 1.** x=x.\n*Proof.* Trivial. QED\n")
        env = {**os.environ, "GATE_STAMP_TRANSCRIPTS": str(self.root / "no-tr")}
        with mock.patch.dict(env, env):
            ex = self.root / "aud.txt"
            ex.write_text("Reviewed: work/p.md\nVerdict: CLEAN\nEvery step checked in full.\n", encoding="utf-8")
            # Audit stamp works even without dispatch (e.g. --export manual external review),
            # but never satisfies valid() on its own.
            r = subprocess.run(
                [sys.executable, str(GATE_STAMP), "--root", str(self.root),
                 "--kind", "audit", "proof-referee", rel, "CLEAN", str(ex), "--model", "gemini-4-neon-high"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(self.gs.valid(self.root, "proof-referee", rel, blob))

            # Now add two Claude review stamps -> valid() passes, and the Gemini audit clears one_family()
            self._stamp_raw("claim-auditor", rel, blob, "SOUND", "claude-opus-5-5", ts="2026-12-10T01:00:00")
            self._stamp_raw("proof-referee", rel, blob, "CLEAN", "claude-sonnet-5-5", ts="2026-12-10T01:01:00")
            self.assertTrue(self.gs.valid(self.root, "proof-referee", rel, blob))
            rows = self.gs.read_rows(self.root / ".gates" / "stamps.jsonl")
            self.assertEqual(self.gs.one_family(self.root, rows, rel), ("", []))

            # Does not count toward [review] limit (limit = 2, only 1 proof-referee review exists)
            counts = self.gs.review_counts(rows, rel, "")
            self.assertEqual(counts["proof-referee"], 1)

            # A failing audit stamp does NOT invalidate valid()
            fail_ex = self.root / "aud-fail.txt"
            fail_ex.write_text("Reviewed: work/p.md\nVerdict: NEEDS-WORK\n1. Step 1 gap — major\n", encoding="utf-8")
            r2 = subprocess.run(
                [sys.executable, str(GATE_STAMP), "--root", str(self.root),
                 "--kind", "audit", "proof-referee", rel, "NEEDS-WORK", str(fail_ex), "--model", "gpt-5.1"],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertTrue(self.gs.valid(self.root, "proof-referee", rel, blob))

    def test_scan_eligibility_rules(self):
        # 1. proved, single family (claude) -> eligible
        b1 = self._add_doc("work/t1.md", "---\nstatus: proved\n---\n# T1\n**Theorem 1.** A.\n")
        self._stamp_raw("claim-auditor", "work/t1.md", b1, "SOUND", "claude-opus-5-5")
        self._stamp_raw("proof-referee", "work/t1.md", b1, "CLEAN", "claude-sonnet-5-5")

        # 2. supported, single gate (claude) -> eligible (no cross-family audit exists)
        b2 = self._add_doc("work/t2.md", "---\nstatus: supported\n---\n# T2\nClaim.\n")
        self._stamp_raw("claim-auditor", "work/t2.md", b2, "SOUND", "claude-opus-5-5")

        # 3. TeX % role: main -> eligible
        b3 = self._add_doc("work/t3.tex", "% role: main\n\\begin{theorem} X \\end{theorem}\n")
        self._stamp_raw("proof-referee", "work/t3.tex", b3, "CLEAN", "claude-sonnet-5-5")

        # 4. Already cross-family audited -> NOT eligible
        b4 = self._add_doc("work/t4.md", "---\nstatus: proved\n---\n# T4\n")
        self._stamp_raw("claim-auditor", "work/t4.md", b4, "SOUND", "claude-opus-5-5")
        self._stamp_raw("proof-referee", "work/t4.md", b4, "CLEAN", "claude-sonnet-5-5")
        self._stamp_raw("proof-referee", "work/t4.md", b4, "CLEAN", "gemini-4-neon-high", kind="audit")

        # 5. Native cross-family reviews (claude + gemini) -> NOT eligible
        b5 = self._add_doc("work/t5.md", "---\nstatus: proved\n---\n# T5\n")
        self._stamp_raw("claim-auditor", "work/t5.md", b5, "SOUND", "claude-opus-5-5")
        self._stamp_raw("proof-referee", "work/t5.md", b5, "CLEAN", "gemini-4-neon-high")

        # 6. Draft / weakly-supported -> NOT eligible
        b6 = self._add_doc("work/t6.md", "---\nstatus: weakly-supported\n---\n# T6\n")
        self._stamp_raw("claim-auditor", "work/t6.md", b6, "SOUND", "claude-opus-5-5")

        elig = [c["path"] for c in self.ca.scan_eligible(self.gs, self.root)]
        self.assertEqual(elig, ["work/t1.md", "work/t2.md", "work/t3.tex"])

    def test_modulo_selector_persistence_and_record_pass(self):
        for i in range(1, 5):
            rel = f"work/m{i}.md"
            b = self._add_doc(rel, f"---\nstatus: proved\n---\n# M{i}\n**Theorem {i}.** X.\n")
            self._stamp_raw("proof-referee", rel, b, "CLEAN", "claude-sonnet-5-5")

        # every = 3 -> 4 eligible items -> seq 3 (work/m3.md) is selected!
        r1 = subprocess.run(
            [sys.executable, str(CROSS_AUDIT), "--root", str(self.root), "--select", "--json"],
            capture_output=True, text=True, check=True,
        )
        d1 = json.loads(r1.stdout)
        self.assertEqual(d1["counter"], 4)
        self.assertEqual(d1["selected"]["path"], "work/m3.md")
        self.assertTrue((self.root / "logs/state/cross-audit.json").is_file())

        # Re-running --select on unchanged state is idempotent (counter stays 4, pending stays m3)
        r2 = subprocess.run(
            [sys.executable, str(CROSS_AUDIT), "--root", str(self.root), "--select", "--json"],
            capture_output=True, text=True, check=True,
        )
        d2 = json.loads(r2.stdout)
        self.assertEqual(d2["counter"], 4)
        self.assertEqual(d2["selected"]["path"], "work/m3.md")

        # Record pass on m3 clears pending and records pass
        subprocess.run(
            [sys.executable, str(CROSS_AUDIT), "--root", str(self.root), "--record-pass",
             "work/m3.md", "--gate", "proof-referee", "--model", "gemini-4-neon-high", "--verdict", "CLEAN"],
            capture_output=True, text=True, check=True,
        )
        r3 = subprocess.run(
            [sys.executable, str(CROSS_AUDIT), "--root", str(self.root), "--status", "--json"],
            capture_output=True, text=True, check=True,
        )
        d3 = json.loads(r3.stdout)
        self.assertIsNone(d3["selected"])
        self.assertEqual(len(d3["passes"]), 1)
        self.assertEqual(d3["passes"][0]["path"], "work/m3.md")

    def test_export_strips_verdicts_source_and_leaks(self):
        self._add_doc(
            "wiki/known-results/R1.md",
            "% source: Secret External Paper\n"
            "# R1\nVerdict: SOUND\nFor all x >= 1, g(x) > 0.\n",
        )
        rel = "work/leak.md"
        b = self._add_doc(
            rel,
            "---\nstatus: proved\nrole: main\n---\n"
            "# Main Result\n"
            "% source: Famous Mathematician 1999 Theorem 4\n"
            "Verdict: CLEAN\n"
            "result: SOUND\n"
            "CREDENCE NOW: high\n"
            "author-miss: step 2 (2026-12-01)\n"
            "review-miss: claim-auditor passed on 2026-12-01\n"
            "one_family: claude\n"
            "This was already checked in the previous round and held up.\n"
            "See .gates/stamps.jsonl for history.\n"
            "Inline note % source: hidden inline ref\n"
            "**Theorem 1.** By [[R1]], every n >= 1 satisfies f(n) > 0.\n"
            "*Proof.* Immediate from g(n) > 0. QED\n",
        )
        self._stamp_raw("proof-referee", rel, b, "CLEAN", "claude-sonnet-5-5")
        out_brief = self.root / "export-brief.md"
        r = subprocess.run(
            [sys.executable, str(CROSS_AUDIT), "--root", str(self.root),
             "--export", str(out_brief), "--target", rel],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("exported cross-audit brief", r.stdout)
        txt = out_brief.read_text(encoding="utf-8")
        for forbidden in (
            "% source:", "Secret External Paper", "Famous Mathematician", "hidden inline ref",
            "Verdict: CLEAN", "result: SOUND", "CREDENCE NOW", "author-miss:", "review-miss:",
            "one_family", "already checked", "previous round", "held up", ".gates/",
        ):
            self.assertNotIn(forbidden, txt)
        self.assertIn("every n >= 1 satisfies f(n) > 0", txt)
        # Verify brief-leak-nudge finds zero leaks
        words = self.leak.passing_words(str(self.root))
        self.assertEqual(self.leak.leaks(txt, words), [])

    def test_run_config_defaults_off_and_reads_the_table(self):
        cfg = self.ca.run_config(self.gs, self.root)
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["command"], [])
        with (self.root / "project.toml").open("a", encoding="utf-8") as fh:
            fh.write('[gates.cross_audit.run]\nenabled = true\ncommand = "agy -p"\n'
                     'model = "gemini-4-neon-high"\ntimeout_s = 0\nenv_passthrough = ["X_KEY"]\n')
        cfg = self.ca.run_config(self.gs, self.root)
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["command"], ["agy", "-p"])
        self.assertEqual(cfg["timeout_s"], self.ca.RUN_DEFAULT_TIMEOUT)  # 0 is not a limit
        self.assertEqual(cfg["env_passthrough"], ["X_KEY"])

    def test_run_passes_a_minimal_environment_and_stamps_with_the_model(self):
        blob = self._add_doc("work/r.md", "---\nstatus: proved\n---\n**Lemma 1.** x = x.\n*Proof.* Reflexivity. QED\n")
        self._stamp_raw("proof-referee", "work/r.md", blob, "CLEAN", "claude-sonnet-5-5")
        self._stamp_raw("claim-auditor", "work/r.md", blob, "SOUND", "claude-opus-5-5")
        stub = self.root / "stub.py"
        stub.write_text(
            "import json, os, pathlib, sys\n"
            "sys.stdin.read()\n"
            "pathlib.Path(sys.argv[0]).with_suffix('.env').write_text(json.dumps(sorted(os.environ)))\n"
            "print('Reviewed: work/r.md\\n\\nEach step follows; the proof is complete as written.\\n\\nVerdict: CLEAN')\n",
            encoding="utf-8")
        with (self.root / "project.toml").open("a", encoding="utf-8") as fh:
            fh.write("[gates.cross_audit.run]\nenabled = true\n"
                     f"command = [{json.dumps(sys.executable)}, {json.dumps(str(stub))}, \"--model={{model}}\"]\n"
                     'model = "gemini-4-carbon-medium"\nenv_passthrough = ["CA_TEST_PASS"]\n')
        env = {**os.environ, "CA_TEST_PASS": "1", "CA_TEST_SECRET": "x"}
        r = subprocess.run([sys.executable, str(self.root / "bin/cross-audit"), "--root", str(self.root),
                            "--run", "proof-referee", "work/r.md"], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        seen = json.loads(stub.with_suffix(".env").read_text())
        self.assertIn("CA_TEST_PASS", seen)
        self.assertNotIn("CA_TEST_SECRET", seen)
        self.assertNotIn("CLAUDE_PROJECT_DIR", seen)
        rows = self.gs.read_rows(self.root / ".gates" / "stamps.jsonl")
        audit = [x for x in rows if x.get("kind") == "audit"]
        self.assertEqual([(a["gate"], a["model"], a["verdict"]) for a in audit],
                         [("proof-referee", "gemini-4-carbon-medium", "CLEAN")])
        fam, _ = self.gs.one_family(self.root, rows, "work/r.md")
        self.assertEqual(fam, "")

    def test_selftests_pass(self):
        for script in (GATE_STAMP, CROSS_AUDIT):
            r = subprocess.run([sys.executable, str(script), "--selftest"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
