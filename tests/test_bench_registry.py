"""A rendered reviewer prompt must be in the registry of measured prompts (R12).

Run with `python3 -m unittest tests.test_bench_registry`. The registry is
tests/bench/measured-prompts.toml; a changed prompt fails here until its new hash is
registered with a note about the run that measured it, or registered `unmeasured`.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402

REGISTRY = ROOT / "tests/bench/measured-prompts.toml"
FIXTURE = ROOT / "tests/fixtures/answers-claude-lean.json"
REVIEWERS = ("proof-referee", "claim-auditor", "severity-check", "red-team")


def prompt_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


class MeasuredPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="init-math registry ")
        out = Path(cls._tmp.name) / "p"
        given = json.loads(FIXTURE.read_text(encoding="utf-8"))
        render.render_project(validate(given), out, render.TEMPLATES_DIR, given)
        cls.hashes = {a: prompt_hash(out / ".claude/agents" / f"{a}.md") for a in REVIEWERS}
        cls.registry = tomllib.loads(REGISTRY.read_text(encoding="utf-8"))["prompt"]

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_every_reviewer_prompt_is_registered(self):
        for agent, h in self.hashes.items():
            with self.subTest(agent=agent):
                listed = [r for r in self.registry if r["agent"] == agent and r["hash"] == h]
                self.assertTrue(
                    listed,
                    f"{agent}'s rendered prompt has hash {h}, which tests/bench/measured-prompts.toml "
                    "does not list. Bench the change (docs/TESTING.md section 3) and register the hash "
                    "with a note on the run that reports it, or register it `unmeasured`.")

    def test_entries_are_well_formed(self):
        for r in self.registry:
            with self.subTest(agent=r["agent"], hash=r["hash"]):
                self.assertIn(r["agent"], REVIEWERS)
                self.assertIn(r["status"], ("measured", "unmeasured"))
                self.assertTrue(r["note"].strip())
                self.assertTrue(r["progress"].strip())


if __name__ == "__main__":
    unittest.main()
