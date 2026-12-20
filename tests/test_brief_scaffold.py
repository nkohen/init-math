"""Unit tests for bin/brief-scaffold (A3.2/A4/A5) and bin/sync-claim (A4)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
T = ROOT / "skills/init-math/scripts/templates"
SCAFFOLD = T / "modules/05-gates/files/bin/brief-scaffold"
SYNC_CLAIM = T / "modules/05-gates/files/bin/sync-claim"
LEAK_HOOK = T / "modules/05-gates/files/@claude+antigravity/hooks/brief-leak-nudge.py"
PAYLOAD_PY = T / "core/files/hooks/_payload.py"
GATE_TABLE = "docs/discipline/gate-chain.md"


def _git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


class BriefScaffoldAndSyncClaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "docs" / "discipline").mkdir(parents=True)
        (self.root / GATE_TABLE).write_text(
            "| Reviewer | Passing verdict | Other verdicts |\n|---|---|---|\n"
            "| `claim-auditor` | `SOUND` | `OVER-CLAIMED`, `UNSUPPORTED` |\n"
            "| `proof-referee` | `CLEAN`, `CLEAN-MINOR` | `NEEDS-WORK` |\n"
            "| `red-team` | `SURVIVED` | `REFUTED`, `NARROWED` |\n",
            encoding="utf-8",
        )
        (self.root / "wiki" / "known-results").mkdir(parents=True)
        (self.root / "wiki" / "known-results" / "lemma-k.md").write_text(
            "---\nstatus: proved\n---\n# Lemma K\n## Statement\nFor all prime p >= 5, K(p) holds.\n",
            encoding="utf-8",
        )
        (self.root / "wiki" / "known-results" / "unused-big.md").write_text(
            "---\nstatus: proved\n---\n# Unused Big\n" + ("Detail line.\n" * 60),
            encoding="utf-8",
        )
        (self.root / "work" / "p1").mkdir(parents=True)
        (self.root / "work" / "p1" / "README.md").write_text(
            "# Work P1\n- Theorem 1: holds for prime p >= 5 (@assumes: GRH); status: supported.\n",
            encoding="utf-8",
        )
        for cmd in (
            ["init", "-q"],
            ["config", "user.name", "Test"],
            ["config", "user.email", "test@example.org"],
            ["config", "commit.gpgsign", "false"],
        ):
            _git(self.root, *cmd)

        self.doc_rel = "work/p1/proof.md"
        self.doc = self.root / self.doc_rel
        self.doc_lines = (
            [
                "---",
                "status: supported",
                "---",
                "# Main Proof",
                "## Summary",
                "Theorem 1 holds for prime p >= 5 under [[lemma-k]].",
                "",
                "## Background",
            ]
            + [f"Unchanged background paragraph line {i} citing [[unused-big]]." for i in range(1, 51)]
            + [
                "",
                "## Main Results",
                "**Theorem 1.** For all prime p >= 5, X(p) = 0.",
                "@assumes: GRH",
                "Proof.",
                "By [[lemma-k]], the prime case follows.",
                "QED.",
                "",
                "**Proposition 2.** A companion bound holds for n >= 3.",
                "Proof.",
                "Direct check.",
                "QED.",
            ]
        )
        self.doc.write_text("\n".join(self.doc_lines) + "\n", encoding="utf-8")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-qm", "init")
        self.base_blob = _git(self.root, "hash-object", "--", self.doc_rel)
        (self.root / ".gates").mkdir()
        (self.root / ".gates" / "stamps.jsonl").write_text(
            json.dumps({
                "id": "st1",
                "ts": "2026-12-01T10:00:00",
                "gate": "claim-auditor",
                "path": self.doc_rel,
                "blob": self.base_blob,
                "verdict": "SOUND",
                "pass": True,
                "kind": "review",
            })
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _run_scaffold(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCAFFOLD), "--root", str(self.root), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _run_sync(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SYNC_CLAIM), "--root", str(self.root), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_l201_regression_and_scoped_size_reduction(self):
        # Edit only Theorem 1's proof; keep 50 lines of background citing [[unused-big]] untouched.
        edited = list(self.doc_lines)
        edited[-8] = "By [[lemma-k]], the odd prime p >= 5 case follows."
        self.doc.write_text("\n".join(edited) + "\n", encoding="utf-8")

        prev = self.root / "prev.txt"
        prev.write_text(
            "CITED:\n"
            "- [[lemma-k]]: For all prime p >= 5, K(p) holds.\n"
            "- [[unused-big]]: Large unused lemma from earlier pass.\n"
            "- [[stale-extra]]: Unreferenced citation from earlier pass.\n"
        )

        r = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel, "--prev", str(prev))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        # L201 regression: unused --prev CITED entries MUST NOT leak into --scoped output
        self.assertNotIn("unused-big", out)
        self.assertNotIn("stale-extra", out)
        self.assertIn("[[lemma-k]]", out)
        self.assertIn("ALLOWED FILES: work/p1/proof.md, wiki/known-results/lemma-k.md", out)
        self.assertIn("SCOPED TEXT:", out)
        self.assertNotIn("Background paragraph line 25", out)

        # Size reduction vs whole doc + unused cited file
        full_plus_cited = self.doc.stat().st_size + (self.root / "wiki/known-results/unused-big.md").stat().st_size
        self.assertLess(len(out.encode("utf-8")), 0.8 * full_plus_cited)
        self.assertLess(len(out.encode("utf-8")), self.doc.stat().st_size + 1200)

    def test_scoped_passes_brief_leak_nudge(self):
        edited = list(self.doc_lines)
        edited[-8] = "By [[lemma-k]], the odd prime p >= 5 case follows."
        self.doc.write_text("\n".join(edited) + "\n", encoding="utf-8")
        r = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel)
        self.assertEqual(r.returncode, 0, r.stderr)

        hooks_dir = self.root / "hooks"
        hooks_dir.mkdir()
        shutil.copy2(PAYLOAD_PY, hooks_dir / "_payload.py")
        shutil.copy2(LEAK_HOOK, hooks_dir / "brief-leak-nudge.py")
        payload = json.dumps({
            "hook_event_name": "PreToolUse",
            "tool_name": "Agent",
            "cwd": str(self.root),
            "tool_input": {"subagent_type": "claim-auditor", "prompt": r.stdout},
        })
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        env.pop("HOOKS_QUIET", None)
        env.pop("BRIEF_LEAK_OK", None)
        hr = subprocess.run(
            [sys.executable, str(hooks_dir / "brief-leak-nudge.py"), "--harness", "claude"],
            input=payload,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual((hr.returncode, hr.stderr), (0, ""), hr.stderr)

    def test_scoped_refusals(self):
        # No prior passing stamp for proof-referee
        r = self._run_scaffold("--scoped", "proof-referee", self.doc_rel)
        self.assertEqual(r.returncode, 2)

        # --kind last-look refused
        r = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel, "--base", "HEAD", "--kind", "last-look")
        self.assertEqual(r.returncode, 2)

        # Diff > 25% of file lines refused
        edited = list(self.doc_lines)
        for i in range(10, 35):
            edited[i] = f"Modified line {i}."
        self.doc.write_text("\n".join(edited) + "\n", encoding="utf-8")
        r = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel)
        self.assertEqual(r.returncode, 2)

    def test_scoped_guards_and_checks_resolution(self):
        # 1. --max-chars cap enforcement and 0-disables override
        edited = list(self.doc_lines)
        edited[-8] = "By [[lemma-k]], the odd prime p >= 5 case follows."
        self.doc.write_text("\n".join(edited) + "\n", encoding="utf-8")
        r_cap = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel, "--max-chars", "200")
        self.assertEqual(r_cap.returncode, 2)
        self.assertIn("exceeds --max-chars 200", r_cap.stderr)
        r_nocap = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel, "--max-chars", "0")
        self.assertEqual(r_nocap.returncode, 0, r_nocap.stderr)
        self.assertIn("Do not suppress Read/Grep/Glob tools", r_nocap.stdout)

        # 2. checks/*.out resolution into CITED: and ALLOWED FILES:
        (self.root / "checks").mkdir()
        (self.root / "checks" / "sample.out").write_text(
            "SUMMARY: n=17 verified\nchecked: all 17 cases clean\n", encoding="utf-8"
        )
        edited_out = list(self.doc_lines)
        edited_out[-8] = "By [[lemma-k]] and checks/sample.out, the odd prime case follows."
        self.doc.write_text("\n".join(edited_out) + "\n", encoding="utf-8")
        r_out = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel)
        self.assertEqual(r_out.returncode, 0, r_out.stderr)
        self.assertIn("ALLOWED FILES: work/p1/proof.md, wiki/known-results/lemma-k.md, checks/sample.out", r_out.stdout)
        self.assertIn("SUMMARY: n=17 verified", r_out.stdout)

        # 3. Unresolved CITED: refuses by default; --allow-unresolved permits
        edited_unres = list(self.doc_lines)
        edited_unres[-8] = "By [[lemma-k]] and [[unresolved-ref]], the odd prime case follows."
        self.doc.write_text("\n".join(edited_unres) + "\n", encoding="utf-8")
        r_unres = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel)
        self.assertEqual(r_unres.returncode, 2)
        self.assertIn("unresolved CITED", r_unres.stderr)
        r_allow = self._run_scaffold("--scoped", "claim-auditor", self.doc_rel, "--allow-unresolved")
        self.assertEqual(r_allow.returncode, 0, r_allow.stderr)
        self.assertIn("- [[unresolved-ref]]: <its statement, pasted from the source>", r_allow.stdout)

    def test_fill_and_per_result(self):
        edited = list(self.doc_lines)
        edited[-8] = "By [[lemma-k]], the odd prime p >= 5 case follows."
        self.doc.write_text("\n".join(edited) + "\n", encoding="utf-8")
        r = self._run_scaffold("proof-referee", self.doc_rel, "--fill")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("CLAIM: **Theorem 1.** For all prime p >= 5, X(p) = 0.", out)
        self.assertIn("CHECK 0 PER MAIN RESULT:", out)
        self.assertIn("For all prime p >= 5, K(p) holds.", out)
        self.assertIn("CHANGED: lines ", out)

        # --per-result flag on single-theorem file
        single = self.root / "work/p1/single.md"
        single.write_text("**Theorem 1.** A single statement.\n")
        r2 = self._run_scaffold("proof-referee", "work/p1/single.md", "--per-result")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("CHECK 0 PER MAIN RESULT:", r2.stdout)

    def test_fix_brief(self):
        r = self._run_scaffold("--fix", self.doc_rel, "--lines", "61-66")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("kind: fix", out)
        self.assertIn(f"FILE: {self.doc_rel} (lines 61-66)", out)
        self.assertIn("FINDINGS:", out)
        self.assertIn("SOURCE CHECK:", out)
        self.assertIn("For all prime p >= 5, K(p) holds.", out)
        self.assertIn("RESTATING LINES:", out)
        self.assertIn("work/p1/proof.md:2: status: supported", out)
        self.assertIn("work/p1/README.md:2:", out)
        self.assertIn("MARKERS:", out)

    def test_sync_claim_consistent_and_mismatched(self):
        # Consistent with work/p1/README.md
        r = self._run_sync(self.doc_rel)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 mismatches", r.stdout)

        # Introduce stale status, dropped @assumes, and dropped qualifier in README
        (self.root / "work" / "p1" / "README.md").write_text(
            "# Work P1\n- Theorem 1: CLAIM: X(p) = 0 for all p; status: proved.\n",
            encoding="utf-8",
        )
        r2 = self._run_sync(self.doc_rel)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("--- canonical", r2.stdout)
        self.assertIn("+++ sibling", r2.stdout)
        self.assertIn("@@ status @@", r2.stdout)
        self.assertIn("@@ @assumes @@", r2.stdout)
        self.assertIn("@@ claim-qualifier", r2.stdout)


if __name__ == "__main__":
    unittest.main()
