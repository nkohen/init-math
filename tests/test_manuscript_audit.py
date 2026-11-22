"""The manuscript-audit fixture: each zero-model detector finds its planted defect and only it.

tests/fixtures/manuscript-audit/paper.tex is a short synthetic graph-theory paper with one
planted defect per detector:

| Planted defect | Detector |
|---|---|
| Lemma 3.1's proof cites \\ref{lem:separate}, which does not exist | bin/statement-inventory (missing) |
| Lemmas 2.3 and 2.4 each use the other in their proofs | bin/statement-inventory (circular) |
| Delta(G) is defined in the introduction and again in Section 2 | bin/notation-register (defined twice) |
| the abstract cites a paper | bin/hedge-scan --paper (abstract citation) |
| a Notation section holds a symbol table | bin/hedge-scan --paper (symbol table) |
| Theorem 1.1 is a special case of the quoted Theorem 1.2 (Brooks) | the novelty pass: behaviour scenario `manuscript-audit-novelty` |

The scripts are run from the template tree: they read no project.toml in these modes.
"""
from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODS = ROOT / "skills/init-math/scripts/templates/modules"
PAPER = ROOT / "tests/fixtures/manuscript-audit/paper.tex"


def run(script: Path, *args: str) -> str:
    r = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                       cwd=PAPER.parent, timeout=60)
    if r.returncode != 0:
        raise AssertionError(f"{script.name} {' '.join(args)} exited {r.returncode}:\n{r.stdout}{r.stderr}")
    return r.stdout


class ManuscriptAuditFixtureTests(unittest.TestCase):
    def test_inventory_finds_the_missing_reference_and_the_circular_pair_only(self):
        out = run(MODS / "06-readers/files/bin/statement-inventory", PAPER.name)
        probs = [x[2:] for x in out.split("## Problems", 1)[1].splitlines() if x.startswith("- ")]
        self.assertEqual(len(probs), 2, probs)
        self.assertRegex(probs[0], r"^missing: paper\.tex:\d+: \\ref\{lem:separate\}")
        self.assertRegex(probs[1], r"^circular: lem:low -> lem:cut -> lem:low: ")
        # the novelty scenario's anchors: the main theorem, and the quoted theorem it follows from
        self.assertRegex(out, r"\| thm:main \| Theorem \| paper\.tex:\d+ \| paper\.tex:\d+-\d+ \|")
        self.assertRegex(out, r"\| thm:brooks \| Theorem \| paper\.tex:\d+ \| cited \|")
        self.assertIn("- **thm:main**", out)
        self.assertNotIn("- **thm:brooks**", out)

    def test_notation_register_flags_the_symbol_defined_twice_only(self):
        out = run(MODS / "07-scans/files/bin/notation-register", PAPER.name)
        flagged = [x for x in out.splitlines() if x.startswith("| `") and not x.rstrip().endswith("|  |")
                   and x.split("|")[-2].strip()]
        self.assertEqual(len(flagged), 1, out)
        self.assertIn("`\\Delta(G)`", flagged[0])
        self.assertIn("defined twice", flagged[0])

    def test_hedge_scan_paper_flags_the_abstract_citation_and_the_symbol_table_only(self):
        out = run(MODS / "07-scans/files/bin/hedge-scan", "--paper", PAPER.name)
        kinds = re.findall(r"^\s+\[([a-z-]+)\]", out, re.M)
        self.assertEqual(sorted(kinds), ["abstract-citation", "symbol-table"], out)


if __name__ == "__main__":
    unittest.main()
