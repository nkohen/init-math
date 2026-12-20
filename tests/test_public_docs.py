"""0.4.0 D1, D2: the sample project and the harness table stay equal to the renderer; the
public documents name nothing from the build record."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))

from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
PUBLIC = ("docs/WHAT-INIT-MATH-IS-NOT.md", "SECURITY.md", "docs/WHAT-LEAVES-YOUR-MACHINE.md")
BUILD_RECORD = re.compile(r"PROGRESS|OPEN-QUESTIONS|PROVENANCE|research/", re.I)


def _tool(name: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "tools" / name), *args],
                          capture_output=True, text=True)


class SampleProjectTests(unittest.TestCase):
    def test_sample_equals_a_fresh_render(self):
        r = _tool("sample-project.py", "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class HarnessTableTests(unittest.TestCase):
    def test_modules_md_table_is_current(self):
        r = _tool("harness-table.py", "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def _owner(self, fixture: str) -> str:
        given = json.loads((FIX / fixture).read_text())
        with tempfile.TemporaryDirectory(prefix="init-math table ") as t:
            out = Path(t) / "p"
            render.render_project(validate(given), out, render.TEMPLATES_DIR, given)
            return (out / "docs/OWNER.md").read_text()

    def test_owner_manual_has_the_table_for_its_harness(self):
        claude = self._owner("answers-claude-lean.json")
        codex = self._owner("answers-codex-theory.json")
        ag = self._owner("answers-antigravity-theory.json")
        for text in (claude, codex, ag):
            self.assertIn("## Which checks run on this harness", text)
            self.assertIn("Agent started outside the project folder", text)
        self.assertRegex(claude, r"`brief-leak-nudge` \|[^\n]*\| probe-confirmed \|")
        self.assertRegex(codex, r"`large-doc-gate-nudge` \|[^\n]*\| probe-confirmed \|")
        self.assertRegex(codex, r"`brief-leak-nudge` \|[^\n]*\| absent \|")
        self.assertRegex(ag, r"`file-home-nudge` \|[^\n]*\| probe-confirmed \|")
        self.assertRegex(ag, r"`skill-log` \|[^\n]*\| absent \|")


class PublicDocsTests(unittest.TestCase):
    def test_public_documents_exist_and_cite_no_build_record(self):
        for rel in PUBLIC:
            with self.subTest(rel):
                text = (ROOT / rel).read_text(encoding="utf-8")
                self.assertFalse(BUILD_RECORD.search(text), BUILD_RECORD.search(text))


if __name__ == "__main__":
    unittest.main()
