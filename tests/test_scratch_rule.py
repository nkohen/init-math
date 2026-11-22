"""The scratch warning's rule sits in two emitted scripts (bin/doctor, core; .githooks/pre-commit,
commit_gate): they must stay the same text, and must agree on what counts."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path

T = Path(__file__).resolve().parent.parent / "skills/init-math/scripts/templates"
DOCTOR = T / "core/files/bin/doctor"
PRE_COMMIT = T / "modules/08-commit_gate/files/.githooks/pre-commit"


def block(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    a = text.index("# SCRATCH-RULE:")
    return text[a:text.index("def scratch_at_risk(")]


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class ScratchRule(unittest.TestCase):
    def test_same_text(self):
        self.assertEqual(block(DOCTOR), block(PRE_COMMIT))

    def test_same_verdicts(self):
        d, g = load(DOCTOR, "doctor_x"), load(PRE_COMMIT, "pre_commit_x")
        cases = {"paper.tex": "x", "refs.bib": "x", "briefs/a.tex": "x", "w-brief.md": "Lemma 1. X.",
                 "t-task.md": "Proof. Y.", "notes.md": "Lemma 1. X.", "chat.md": "no proof here",
                 "x.py": "Proof."}
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for rel, body in cases.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(body)
                self.assertEqual(d.scratch_worth_keeping(root, rel),
                                 g.scratch_worth_keeping(root, rel), rel)
            kept = {r for r in cases if d.scratch_worth_keeping(root, r)}
            self.assertEqual(kept, {"paper.tex", "refs.bib", "notes.md"})


if __name__ == "__main__":
    unittest.main()
