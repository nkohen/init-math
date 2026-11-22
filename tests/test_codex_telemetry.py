"""tools/codex-telemetry: its metrics on a tiny synthetic Codex export, and its independence.

The fixture (tests/fixtures/codex-export-mini) is synthetic: two owner sessions about planar
graph colouring, a proof-referee, a claim-auditor, a worker, a guardian thread with no session
file, and an owner session in another folder that must stay out of scope. Each expected value
below is worked out by hand from those lines.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KIT = REPO / "tools/codex-telemetry"
FIXTURE = REPO / "tests/fixtures/codex-export-mini"
_spec = importlib.util.spec_from_file_location("telemetry", KIT / "telemetry.py")
tel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tel)


def _forbidden() -> re.Pattern:
    """The repository's independence words, read from tools/check-module.py (one source)."""
    src = (REPO / "tools/check-module.py").read_text(encoding="utf-8")
    m = re.search(r'^FORBIDDEN = re\.compile\(r"(.+?)"(?:, re\.I)?\)', src, re.M)
    assert m, "FORBIDDEN not found in tools/check-module.py"
    return re.compile(m.group(1), re.I)


def _scanned() -> list[Path]:
    files = [p for p in sorted(KIT.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    files += [p for p in sorted(FIXTURE.rglob("*")) if p.is_file()]
    return files + [Path(__file__).resolve()]


class Independence(unittest.TestCase):
    def test_forbidden_words(self):
        rx = _forbidden()
        for p in _scanned():
            with self.subTest(str(p.relative_to(REPO))):
                m = rx.search(p.read_text(encoding="utf-8", errors="replace"))
                self.assertIsNone(m, m and m.group(0))

    def test_private_terms(self):
        """The private-terms list lives outside the repository; its path comes from
        INIT_MATH_PRIVATE_TERMS (one case-insensitive regex per line, # comments)."""
        path = os.environ.get("INIT_MATH_PRIVATE_TERMS")
        if not path:
            self.skipTest("INIT_MATH_PRIVATE_TERMS is not set")
        pats = [line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
        rx = re.compile("|".join(f"(?:{p})" for p in pats), re.I)
        for p in _scanned():
            with self.subTest(str(p.relative_to(REPO))):
                m = rx.search(p.read_text(encoding="utf-8", errors="replace"))
                self.assertIsNone(m, m and "a private term matched")


def _table(rows) -> dict:
    return {m: (v, n, note) for m, v, n, note, _ in rows}


class Metrics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        terms = Path(cls.tmp.name) / "terms.txt"
        terms.write_text("# coined terms\nfractional-chromatic\nkempe\n", encoding="utf-8")
        cls.rows = tel.collect(FIXTURE, terms=str(terms))
        cls.t = _table(cls.rows)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def v(self, metric):
        return self.t[metric][0]

    def test_scope_and_threads(self):
        self.assertEqual(self.v("owner_sessions"), 2)          # the third is in another folder
        self.assertEqual(self.v("subagents"), 3)
        self.assertEqual(self.v("subagents.proof-referee"), 1)
        self.assertEqual(self.v("other_threads.guardian_review"), 1)
        self.assertEqual(self.v("missing_session_files"), 1)
        self.assertEqual(self.v("owner_messages"), 4)          # context and hook text excluded
        self.assertEqual(self.v("owner_turns"), 3)
        self.assertEqual(self.v("owner_in_turn_hours"), 1.0)

    def test_reviews_by_turn(self):
        self.assertEqual(self.v("reviews"), 5)
        self.assertEqual(self.t["reviews"][2], "1 aborted")
        self.assertEqual(self.v("reviews.tokens"), 4300)
        self.assertAlmostEqual(self.v("reviews.proof-referee.pass_rate"), 2 / 3)
        self.assertEqual(self.v("reviews.claim-auditor.pass_rate"), 1.0)
        # The third referee review names the document by its absolute path: same document.
        self.assertEqual(self.v("rereviews_after_pass"), 1)
        self.assertEqual(self.v("rereviews_after_pass.tokens"), 300)
        self.assertEqual(self.v("first_review_fast.all.pass_rate"), 1.0)
        self.assertEqual(self.t["first_review_fast.all.pass_rate"][1], 1)
        self.assertEqual(self.v("first_review_slow.proof-referee.pass_rate"), 0.0)
        self.assertEqual(self.v("literature_review_tokens"), 2000)

    def test_owner_side(self):
        self.assertEqual(self.v("reports.success_first_share"), 1.0)
        self.assertEqual(self.v("final_replies"), 3)
        self.assertAlmostEqual(self.v("proposals_reminder.ends_share"), 2 / 3)
        self.assertAlmostEqual(self.v("proposals_reminder.whole_share"), 1 / 3)
        self.assertEqual(self.v("owner_stall_messages"), 1)
        self.assertEqual(self.v("owner_notation_complaints"), 1)
        self.assertEqual(self.v("owner_term_questions"), 1)
        self.assertEqual(self.v("owner_corrections.special-case-not-general"), 1)
        self.assertEqual(self.v("reply_latency_min.median"), 15.0)   # 20, 10, 5, 30 minutes
        self.assertEqual(self.v("reply_latency_min.p90"), 27.0)
        self.assertAlmostEqual(self.v("coined_terms.reply_share"), 1 / 3)
        self.assertEqual(self.v("coined_terms.kempe"), 0)           # only a worker said it

    def test_tools_and_hooks(self):
        self.assertEqual(self.v("failing_tool_calls"), 3)
        self.assertEqual(self.v("failing_tool_calls.harness:link-check"), 1)
        self.assertEqual(self.v("failing_tool_calls.missing-module"), 1)
        self.assertEqual(self.v("failing_tool_calls.search-no-match"), 1)
        self.assertEqual(self.v("tool_script_errors.hook-blocked"), 1)
        self.assertEqual(self.v("bookkeeping.command_share"), 0.5)
        self.assertEqual(self.v("bookkeeping.step_share"), 0.5)
        self.assertEqual(self.v("compactions"), 2)
        self.assertEqual(self.v("compactions.owner_per_hour"), 1.0)
        self.assertEqual(self.v("hooks.proposals-nudge"), 1)
        self.assertEqual(self.v("hooks.tie-predispatch"), 1)
        self.assertEqual(self.v("journal.friction_rows"), 2)
        self.assertEqual(self.v("journal.friction_file_rows"), tel.NO_DATA)
        self.assertEqual(self.v("scratch_warnings"), 1)
        self.assertEqual(self.v("work_folder_files.max"), 3)        # two snapshot files + one edit

    def test_manuscript(self):
        self.assertEqual(self.v("manuscript.roots"), 1)             # the -v2 copy and scratch draft are not papers
        key = "manuscript.writeups/paper.tex"
        self.assertEqual(self.v(f"{key}.pages"), 3)                 # /Count inside a compressed stream
        self.assertEqual(self.v(f"{key}.abstract_citations"), 3)
        self.assertEqual(self.v(f"{key}.deferential_phrases"), 3)   # one in an \input file, none in comments
        self.assertEqual(self.v(f"{key}.notation_table"), 1)
        self.assertEqual(self.v(f"{key}.versioned_copies"), 2)

    def test_no_data_without_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            ex = Path(d) / "ex"
            shutil.copytree(FIXTURE, ex, ignore=shutil.ignore_patterns("project"))
            t = _table(tel.collect(ex))
        self.assertEqual(t["coined_terms.reply_share"][0], tel.NO_DATA)
        self.assertEqual(t["manuscript.pages"][0], tel.NO_DATA)

    def test_zip_matches_folder_and_is_deterministic(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "export.zip"
            with zipfile.ZipFile(z, "w") as zf:
                for p in sorted(FIXTURE.rglob("*")):
                    if p.is_file():
                        zf.write(p, "export/" + p.relative_to(FIXTURE).as_posix())
            first = tel.render(tel.collect(FIXTURE), "md")
            self.assertEqual(tel.render(tel.collect(z), "md"), first)
            self.assertEqual(tel.render(tel.collect(FIXTURE), "md"), first)

    def test_phrases_override_and_defaults_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            full = Path(d) / "all.json"
            full.write_text(json.dumps(tel.DEFAULTS), encoding="utf-8")
            self.assertEqual(tel.load_config(str(full)), tel.DEFAULTS)
            over = Path(d) / "over.json"
            over.write_text(json.dumps({"phrases": {"stall": []}}), encoding="utf-8")
            t = _table(tel.collect(FIXTURE, phrases=str(over)))
        self.assertEqual(t["owner_stall_messages"][0], 0)
        self.assertEqual(t["owner_notation_complaints"][0], 1)      # other lists keep their defaults

    def test_project_argument(self):
        t = _table(tel.collect(FIXTURE, project="/srv/lab/other"))
        self.assertEqual(t["owner_sessions"][0], 1)

    def test_refuses_output_inside_repo(self):
        out = REPO / "telemetry-test-output.md"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(tel.main([str(FIXTURE), "--out", str(out)]), 2)
        self.assertFalse(out.exists())
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "t.tsv"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tel.main([str(FIXTURE), "--out", str(out)]), 0)
            self.assertTrue(out.read_text(encoding="utf-8").startswith("metric\tvalue\tn\tnote\tdefinition\n"))


if __name__ == "__main__":
    unittest.main()
