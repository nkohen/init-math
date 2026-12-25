"""Unit tests for reviewer bench governance and report checks."""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


sys.path.insert(0, str(ROOT / "tests/bench"))
bench = _load_module("bench_tool", ROOT / "tests/bench/bench.py")


class BenchGovernanceTests(unittest.TestCase):
    def _run_report(self, rows: list[dict]) -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            bench.report(rows)
        return buf.getvalue()

    def test_report_ceiling_saturated_by_rate_and_mde(self):
        # 1) Major catch >= 0.90 -> CEILING-SATURATED + major/minor separation.
        rows_hi = [
            {"item": f"maj-{i}", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "keyed", "fix_needs_review": True}
            for i in range(9)
        ] + [
            {"item": "maj-9", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "pass", "fix_needs_review": True},
            {"item": "min-0", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "noted", "fix_needs_review": False},
        ]
        out = self._run_report(rows_hi)
        self.assertIn("major catch (fix_needs_review=true): 0.90", out)
        self.assertIn("minor calibration (fix_needs_review=false): 1/1 runs", out)
        self.assertIn("CEILING-SATURATED: uninformative for recall (do not reject candidate arm on Δ=0)", out)

        # 2) Below 0.90 but 1.0 - rate < mde (e.g., 3/4 = 0.75, se=0.25, mde≈0.99 -> 0.25 < 0.99).
        rows_mde = [
            {"item": f"m-{i}", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "keyed" if i < 3 else "pass", "fix_needs_review": True}
            for i in range(4)
        ]
        out_mde = self._run_report(rows_mde)
        self.assertIn("CEILING-SATURATED: uninformative for recall", out_mde)

        # 3) Well below ceiling with enough items so 1.0 - rate >= mde (e.g., 6/12 = 0.50, mde ≈ 0.60 -> wait:
        #    for 20 items half 1 half 0, stdev ≈ 0.51, se ≈ 0.114, mde ≈ 0.45 < 0.50).
        rows_ok = [
            {"item": f"ok-{i}", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "keyed" if i < 10 else "pass", "fix_needs_review": True}
            for i in range(20)
        ]
        out_ok = self._run_report(rows_ok)
        self.assertNotIn("CEILING-SATURATED:", out_ok)

    def test_report_confound_warning(self):
        base = {"item": "i1", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
                "run": 1, "class": "keyed", "commit": "abc", "dirty": False,
                "items_hash": "h1", "backend": "claude", "grader": "sonnet"}
        for field, alt in (("commit", "def"), ("dirty", True), ("items_hash", "h2"),
                           ("backend", "antigravity"), ("grader", "flash")):
            other = {**base, "arm": "cand", field: alt}
            with self.subTest(field=field):
                out = self._run_report([base, other])
                self.assertIn("CONFOUND:", out)
                self.assertIn(field, out)
        # Matching metadata produces no CONFOUND warning.
        same = {**base, "arm": "cand"}
        self.assertNotIn("CONFOUND:", self._run_report([base, same]))

    def test_limit_regex_and_error_exclusion(self):
        self.assertIsNotNone(bench.LIMIT.search("Error: usage limit reached for today"))
        self.assertIsNotNone(bench.LIMIT.search("You've hit your weekly limit"))
        self.assertIsNotNone(bench.LIMIT.search("Third-party quota reached. Please switch to Gemini models"))
        self.assertIsNone(bench.LIMIT.search("NEEDS-WORK: the limit does not commute"))
        out_block = {"result": "API Error: Request blocked before it reached Anthropic's API (HTTP 403)"}
        bench._classify_cli_error(out_block)
        self.assertEqual(out_block["error"], "api blocked")
        out_limit = {"result": "Third-party quota reached. Please switch to Gemini models"}
        bench._classify_cli_error(out_limit)
        self.assertEqual(out_limit["error"], "usage limit")
        out = self._run_report([
            {"item": "x1", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "error"},
            {"item": "x2", "kind": "flawed", "reviewer": "proof-referee", "arm": "plain",
             "run": 1, "class": "pass", "fix_needs_review": True},
        ])
        self.assertIn("1 runs left out (usage limit): x1 plain run1", out)
        self.assertIn("1 runs, 1 items", out)

    def test_run_one_strips_claude_session_start_and_antigravity_hooks(self):
        item = {"id": "synth", "local": True, "key": {"kind": "control", "slips": []},
                "use": "tune", "statement": "1 + 1 = 2.", "text": "Proof: trivial.", "cited": ""}
        gs = SimpleNamespace(caveat_lines=lambda proj, reply: [])
        seen = {}

        def fake_call(prompt, cwd, extra, advisor="", effort="", backend=None):
            s = cwd / ".claude" / "settings.json"
            if s.exists():
                seen["claude_hooks"] = json.loads(s.read_text(encoding="utf-8")).get("hooks", {})
            seen["ag_hooks_exists"] = (cwd / ".agents" / "hooks.json").exists()
            return {"result": "- **Verdict**: `CLEAN`\n", "seconds": 0.1}

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            with mock.patch.object(bench, "call_llm", side_effect=fake_call):
                with mock.patch.object(bench, "BACKEND", "claude"):
                    row = bench.run_one(item, "proof-referee", "plain", 1, out, None, "sonnet", gs)
            self.assertEqual(row["class"], "pass")
            self.assertNotIn("SessionStart", seen.get("claude_hooks", {}))
            self.assertFalse(seen["ag_hooks_exists"])

            seen.clear()
            with mock.patch.object(bench, "call_llm", side_effect=fake_call):
                with mock.patch.object(bench, "BACKEND", "antigravity"):
                    row_ag = bench.run_one(item, "proof-referee", "plain", 1, out, None, "sonnet", gs)
            self.assertEqual(row_ag["class"], "pass")
            self.assertFalse(seen["ag_hooks_exists"])

    def test_no_grade_rows_and_regrade(self):
        """`run --no-grade` saves the verdict and pass/fail without calling the grader;
        `regrade` grades those rows as `run` would; the report leaves ungraded rows out."""
        gs = SimpleNamespace(caveat_lines=lambda proj, reply: [])

        def fake_call(prompt, cwd, extra, advisor="", effort="", backend=None):
            return {"result": "- **Verdict**: `CLEAN`\n", "seconds": 0.1}

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            items_dir = td / "items"
            for iid, kind in (("ctl-x", "control"), ("flw-x", "flawed")):
                d = items_dir / iid
                d.mkdir(parents=True)
                (d / "key.toml").write_text(f'kind = "{kind}"\nslips = []\n', encoding="utf-8")
                (d / "statement.md").write_text("1 + 1 = 2.\n", encoding="utf-8")
                (d / "text.md").write_text("Proof: trivial.\n", encoding="utf-8")
            items = {i["id"]: i for i in bench.load_items([items_dir])}
            out = td / "out"
            graded = []
            with mock.patch.object(bench, "call_llm", side_effect=fake_call), \
                    mock.patch.object(bench, "grade", side_effect=lambda *a, **k: graded.append(a) or {}):
                rows = [bench.ungraded(bench.run_one(items[i], "proof-referee", "plain", 1, out, None,
                                                     "sonnet", gs, classify_now=False))
                        for i in ("ctl-x", "flw-x")]
            self.assertEqual(graded, [], "--no-grade must not call the grader")
            for r in rows:
                self.assertEqual((r["class"], r["grade"], r["passed"], r["grader"]),
                                 ("ungraded", "ungraded", True, None))
                self.assertNotIn("_reply", r)
                self.assertNotIn("_passed", r)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                bench.report(rows)
            self.assertIn("2 runs left out (ungraded", buf.getvalue())

            (out / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            with mock.patch.object(bench, "grade",
                                   side_effect=lambda *a, **k: graded.append(a[2]) or
                                   {"class": "missed", "why": "w"}), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bench.main(["regrade", str(out), "--items", str(items_dir),
                                             "--grader", "g1"]), 0)
            self.assertEqual(graded, ["g1"], "only the flawed row needs the grader")
            after = {r["item"]: r for r in map(json.loads, (out / "results.jsonl").read_text().splitlines())}
            self.assertEqual(after["ctl-x"]["class"], "pass")
            for r in after.values():
                self.assertEqual((r["grade"], r["grader"], r["class_before"]), ("graded", "g1", "ungraded"))
            self.assertNotEqual(after["flw-x"]["class"], "ungraded")

    def test_run_no_grade_end_to_end(self):
        """`bench.py run --no-grade` through main(): rows saved ungraded, the grader never called."""
        def fake_call(prompt, cwd, extra, advisor="", effort="", backend=None):
            return {"result": "- **Verdict**: `NEEDS-WORK`\n- [a] p:1 — x — y — z — major\n", "seconds": 0.1}

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            d = td / "items" / "flw-y"
            d.mkdir(parents=True)
            (d / "key.toml").write_text('kind = "flawed"\nslips = []\n', encoding="utf-8")
            (d / "statement.md").write_text("1 + 1 = 2.\n", encoding="utf-8")
            (d / "text.md").write_text("Proof: trivial.\n", encoding="utf-8")
            out = td / "out"
            with mock.patch.object(bench, "call_llm", side_effect=fake_call), \
                    mock.patch.object(bench, "grade", side_effect=AssertionError("grader called")), \
                    mock.patch.object(bench, "grade_control", side_effect=AssertionError("grader called")), \
                    contextlib.redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(bench.main(["run", "--no-grade", "--items", str(td / "items"), "--effort", "low",
                                             "--runs", "1", "--out", str(out)]), 0)
            self.assertIn("ungraded: grade with `bench.py regrade", buf.getvalue())
            row = json.loads((out / "results.jsonl").read_text().splitlines()[0])
            self.assertEqual((row["class"], row["grade"], row["passed"], row["verdict"]),
                             ("ungraded", "ungraded", False, "NEEDS-WORK"))
            self.assertNotIn("_reply", row)

    def test_no_grade_keeps_the_severity_check_and_regrade_grades_the_re_marked_reply(self):
        """`run --no-grade --arm severity-live`, then `regrade`: the row keeps the severity check's
        fields, and the grader sees the reply as re-marked, as `run` would have graded it."""
        referee = "- **Verdict**: `NEEDS-WORK`\n- [a] p:1 — x — y — z — major\n"

        def fake_call(prompt, cwd, extra, advisor="", effort="", backend=None):
            if extra[:2] == ["--agent", "severity-check"]:
                return {"result": "1: MINOR — local\nVerdict: NO-MAJOR", "seconds": 0.1}
            return {"result": referee, "seconds": 0.1}

        graded = []

        def fake_grade(item, reply, grader):
            graded.append(reply)
            return {"class": "wrong", "why": "w"}

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            d = td / "items" / "flw-s"
            d.mkdir(parents=True)
            (d / "key.toml").write_text('kind = "flawed"\nslips = []\n', encoding="utf-8")
            (d / "statement.md").write_text("1 + 1 = 2.\n", encoding="utf-8")
            (d / "text.md").write_text("Proof: trivial.\n", encoding="utf-8")
            out = td / "out"
            with mock.patch.object(bench, "call_llm", side_effect=fake_call), \
                    mock.patch.object(bench, "BACKEND", "claude"), \
                    mock.patch.object(bench, "grade", side_effect=AssertionError("grader called")), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bench.main(["run", "--no-grade", "--arm", "severity-live", "--adjudicator", "m",
                                             "--items", str(td / "items"), "--effort", "low",
                                             "--runs", "1", "--out", str(out)]), 0)
            row = json.loads((out / "results.jsonl").read_text().splitlines()[0])
            self.assertEqual((row["grade"], row["verdict"], row["verdict_before"], row["passed"]),
                             ("ungraded", "CLEAN-MINOR", "NEEDS-WORK", True))
            self.assertEqual((row["severity_verdict"], row["hits_judged"], row["adjudicator"]), ("NO-MAJOR", 1, "m"))
            pre = out / "runs" / "proof-referee-severity-live" / "flw-s" / "run1.pre.reply.md"
            self.assertEqual(pre.read_text(encoding="utf-8"), referee)
            with mock.patch.object(bench, "grade", side_effect=fake_grade), \
                    contextlib.redirect_stdout(io.StringIO()):
                bench.main(["regrade", str(out), "--grader", "g", "--items", str(td / "items")])
            self.assertEqual(len(graded), 2, "the re-marked reply and the reply before the check")
            self.assertIn("CLEAN-MINOR", graded[0], "the grader sees the re-marked reply")
            self.assertNotIn("— major", graded[0])
            self.assertEqual(graded[1], referee, "the pre-check baseline is the referee's own reply")
            row = json.loads((out / "results.jsonl").read_text().splitlines()[0])
            self.assertEqual((row["grade"], row["severity_verdict"], row["verdict_before"], row["class_pre_check"]),
                             ("graded", "NO-MAJOR", "NEEDS-WORK", "wrong"))

    def test_no_grade_is_refused_outside_run(self):
        for argv in (["screen", "--no-grade", "--effort", "low"],
                     ["run", "--no-grade", "--arm", "per-lemma", "--effort", "low"]):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as e:
                bench.main(argv)
            self.assertEqual(e.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
