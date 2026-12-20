"""Unit and integration tests for A2 (cross-model severity-check guard) in .githooks/pre-commit
and A4 (bin/gate-step).
"""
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

REPO = Path(__file__).resolve().parent.parent
GATE_DIR = REPO / "skills/init-math/scripts/templates/modules/08-commit_gate/files"
PRE_COMMIT = GATE_DIR / ".githooks/pre-commit"
GATE_STAMP = GATE_DIR / "bin/gate-stamp"
GATE_STATE = GATE_DIR / "bin/gate-state"
GATE_STEP = GATE_DIR / "bin/gate-step"

CONFIG = """[gates]
enabled = true
refuse = "always"

[gates.verdicts]
claim-auditor = ["SOUND"]
proof-referee = ["CLEAN", "CLEAN-MINOR"]
severity-check = ["NO-MAJOR"]

[gates.failing]
claim-auditor = ["OVER-CLAIMED"]
proof-referee = ["NEEDS-WORK"]
severity-check = ["MAJOR-STANDS"]

[gates.overrules]
severity-check = "proof-referee"

[gates.proof]
paths = ["**/*.md"]
exclude = ["docs/**"]
gates = ["proof-referee", "claim-auditor"]
"""

NOTE = """---
status: draft
---
# Lemma 1

**Lemma 1.** Every positive even integer >= 2 is a sum of 1s.

Proof. Write 2k = 1 + ... + 1. QED.
"""


def _load_hook():
    loader = importlib.machinery.SourceFileLoader("pre_commit_test", str(PRE_COMMIT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class CrossModelOverruleHook(unittest.TestCase):
    def setUp(self):
        self.hook = _load_hook()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for args in (
            ["init", "-q"],
            ["config", "user.name", "Test"],
            ["config", "user.email", "t@e.org"],
            ["config", "commit.gpgsign", "false"],
            ["config", "core.hooksPath", ".githooks"],
        ):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        (self.root / ".githooks").mkdir()
        (self.root / ".githooks/pre-commit").write_text(PRE_COMMIT.read_text(encoding="utf-8"))
        os.chmod(self.root / ".githooks/pre-commit", 0o755)
        (self.root / "bin").mkdir()
        for src in (GATE_STAMP, GATE_STATE, GATE_STEP):
            dst = self.root / "bin" / src.name
            dst.write_text(src.read_text(encoding="utf-8"))
            os.chmod(dst, 0o755)
        (self.root / "logs/state").mkdir(parents=True)
        (self.root / "logs/state/harness-hooks-seen").write_text("ok\n")
        (self.root / "project.toml").write_text(CONFIG)
        (self.root / "wiki").mkdir()
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.root, check=True)
        self.env = {
            **os.environ,
            "GATE_STAMP_TRANSCRIPTS": str(self.root / "no-tr"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _blob(self, rel: str) -> str:
        return subprocess.run(
            ["git", "hash-object", "--", rel],
            cwd=self.root, capture_output=True, text=True, check=True,
        ).stdout.strip()

    def test_overruled_blocks_cross_model_and_allows_same_family(self):
        verdicts = {"proof-referee": ["CLEAN"], "severity-check": ["NO-MAJOR"]}
        overrules = {"severity-check": "proof-referee"}
        blob = "abc123"
        sent = [
            {"gate": "proof-referee", "path": "a.md", "blob": blob, "model": "gemini-4-neon-high"},
            {"gate": "severity-check", "path": "a.md", "blob": blob},
        ]
        stamps_cross = [
            {"gate": "proof-referee", "path": "a.md", "blob": blob, "verdict": "NEEDS-WORK",
             "ts": "2026-01-01T00:00:00"},
            {"gate": "severity-check", "path": "a.md", "blob": blob, "verdict": "NO-MAJOR",
             "ts": "2026-01-01T00:01:00"},
        ]
        self.assertFalse(self.hook.overruled("proof-referee", "a.md", blob, stamps_cross, sent, verdicts, overrules))

        sent_same = [
            {"gate": "proof-referee", "path": "a.md", "blob": blob, "model": "claude-sonnet-5-5"},
            {"gate": "severity-check", "path": "a.md", "blob": blob},
        ]
        self.assertTrue(self.hook.overruled("proof-referee", "a.md", blob, stamps_cross, sent_same, verdicts, overrules))

        sent_both_gem = [
            {"gate": "proof-referee", "path": "a.md", "blob": blob, "model": "gemini-4-neon-high"},
            {"gate": "severity-check", "path": "a.md", "blob": blob, "model": "gemini-4-neon-high"},
        ]
        self.assertTrue(self.hook.overruled("proof-referee", "a.md", blob, stamps_cross, sent_both_gem, verdicts, overrules))

    def test_pre_commit_refuses_cross_model_overrule_end_to_end(self):
        rel = "wiki/lemma.md"
        (self.root / rel).write_text(NOTE)
        subprocess.run(["git", "add", rel], cwd=self.root, check=True)
        blob = self._blob(rel)
        (self.root / ".gates").mkdir()
        (self.root / ".gates/dispatches.jsonl").write_text(
            json.dumps({"id": "d1", "gate": "claim-auditor", "path": rel, "blob": blob,
                        "ts": "2026-01-01T00:00:00"}) + "\n"
            + json.dumps({"id": "d2", "gate": "proof-referee", "path": rel, "blob": blob,
                          "ts": "2026-01-01T00:00:00", "model": "gpt-5.2"}) + "\n"
            + json.dumps({"id": "d3", "gate": "severity-check", "path": rel, "blob": blob,
                          "ts": "2026-01-01T00:01:00"}) + "\n"
        )
        (self.root / ".gates/stamps.jsonl").write_text(
            json.dumps({"id": "s1", "gate": "claim-auditor", "path": rel, "blob": blob,
                        "verdict": "SOUND", "pass": True, "kind": "review",
                        "ts": "2026-01-01T00:00:10", "excerpt": "Verdict: SOUND\nAll checked."}) + "\n"
            + json.dumps({"id": "s2", "gate": "proof-referee", "path": rel, "blob": blob,
                          "verdict": "NEEDS-WORK", "pass": False, "kind": "review",
                          "ts": "2026-01-01T00:00:20", "excerpt": "Verdict: NEEDS-WORK\n1. Gap."}) + "\n"
            + json.dumps({"id": "s3", "gate": "severity-check", "path": rel, "blob": blob,
                          "verdict": "NO-MAJOR", "pass": True, "kind": "review",
                          "ts": "2026-01-01T00:01:20", "excerpt": "Verdict: NO-MAJOR\nMinor only."}) + "\n"
        )
        r = subprocess.run(["git", "commit", "-m", "try cross-model overrule"],
                           cwd=self.root, capture_output=True, text=True, env=self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs a passing proof-referee review", r.stderr)

    def test_gate_step_cli_pass_fail_and_selftest(self):
        rel = "wiki/lemma.md"
        (self.root / rel).write_text(NOTE)
        blob = self._blob(rel)
        (self.root / ".gates").mkdir()
        (self.root / ".gates/dispatches.jsonl").write_text(
            json.dumps({"id": "d1", "gate": "proof-referee", "path": rel, "blob": blob,
                        "ts": "2026-01-01T00:00:00", "model": "gemini-4-neon-high"}) + "\n"
        )
        vf = self.root / "verdict.txt"
        vf.write_text("Reviewed: wiki/lemma.md\nVerdict: NEEDS-WORK\n\nFlagged:\n"
                      "1. [5] wiki/lemma.md:7 — base case omitted — major\n")
        r = subprocess.run(
            [sys.executable, str(self.root / "bin/gate-step"), "proof-referee", rel, str(vf),
             "--scope", "r1-diff:l5-8"],
            cwd=self.root, capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OBJECTIONS:", r.stdout)
        self.assertIn("1. [5] wiki/lemma.md:7", r.stdout)
        self.assertIn("cross-model (gemini)", r.stdout)
        self.assertIn("bin/brief-scaffold --fix wiki/lemma.md", r.stdout)
        row = json.loads((self.root / ".gates/stamps.jsonl").read_text().splitlines()[-1])
        self.assertEqual(row.get("scope"), "r1-diff:l5-8")

        st = subprocess.run([sys.executable, str(GATE_STEP), "--selftest"],
                            capture_output=True, text=True)
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)


if __name__ == "__main__":
    unittest.main()
