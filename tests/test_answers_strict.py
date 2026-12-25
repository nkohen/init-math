"""Tests for strict unknown-key rejection in renderer/answers.py."""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "init-math" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from renderer.answers import AnswersError, stored_answers, validate  # noqa: E402


def _base_answers() -> dict:
    return {
        "project": {
            "name": "Demo",
            "owner": "Ada",
            "field": "algebra",
            "subarea": "groups",
            "research_kinds": ["theory", "experiment"],
            "init_date": "2026-12-20",
        },
        "harness": "claude",
        "seeds": {
            "questions": [{
                "id": "Q001",
                "sentence": "Does X hold?",
                "answer_shapes": ["yes", "no"],
            }],
            "conjectures": [{
                "id": "C001",
                "statement": "X holds for all n.",
                "questions": ["Q001"],
                "tie": "Settles A1 versus A2 directly.",
            }],
            "sources": [{"cite": "Smith 2020"}],
            "active_question": "Q001",
            "moves": [{"id": "toy-case", "says": "check small n"}],
            "problem_names": [{"name": "X-problem", "relation": "same problem"}],
        },
        "stack": {
            "proof_assistant": "none",
            "failure_signatures": [{"label": "oom", "regex": "out of memory"}],
        },
        "modules": {"disable": ["lean"]},
        "tiers": {"strong": "opus", "worker": "sonnet"},
        "tiers_by_harness": {"claude": {"strong": "opus", "worker": "sonnet"}},
        "codex": {"git_commits": True, "network": True},
        "arguments": {"labels": ["heuristic"]},
        "experiments": {"limits": {"smoke": {"time_s": 10, "mem_mb": 256}}},
        "exposition": {"prior_work": [], "model_text": ""},
    }


class TestAnswersStrictKeys(unittest.TestCase):
    def test_round_trip_valid_with_derived_keys(self) -> None:
        raw = _base_answers()
        ans = validate(raw)
        stored = stored_answers(raw, ans)
        # Re-validating stored answers (containing derived `active` and `{"n","text"}` shapes) passes.
        revalidated = validate(stored, strict=True)
        self.assertEqual(revalidated["seeds"]["active_question"], "Q001")
        self.assertTrue(revalidated["seeds"]["questions"][0]["active"])

    def test_all_fixture_answers_round_trip(self) -> None:
        for p in sorted((ROOT / "tests").rglob("*answers*.json")):
            if "init-answers" in p.name:
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(raw, dict) or "project" not in raw:
                continue
            ans = validate(raw, strict=True)
            stored = stored_answers(raw, ans)
            validate(stored, strict=True)

    def test_unknown_keys_rejected_strict_and_warned_non_strict(self) -> None:
        cases = [
            (["bogus_top"], "answers"),
            (["project", "typo"], "project"),
            (["tiers", "typo"], "tiers"),
            (["tiers_by_harness", "claude", "typo"], "tiers_by_harness.claude"),
            (["codex", "typo"], "codex"),
            (["stack", "typo"], "stack"),
            (["stack", "failure_signatures", 0, "typo"], "stack.failure_signatures[0]"),
            (["modules", "enabled"], "modules"),
            (["seeds", "typo"], "seeds"),
            (["seeds", "questions", 0, "typo"], "seeds.questions[0]"),
            (["seeds", "conjectures", 0, "typo"], "seeds.conjectures[0]"),
            (["seeds", "sources", 0, "typo"], "seeds.sources[0]"),
            (["seeds", "moves", 0, "typo"], "seeds.moves[0]"),
            (["seeds", "problem_names", 0, "typo"], "seeds.problem_names[0]"),
            (["arguments", "typo"], "arguments"),
            (["experiments", "typo"], "experiments"),
            (["exposition", "typo"], "exposition"),
        ]
        for path, where in cases:
            bad = copy.deepcopy(_base_answers())
            cur = bad
            for k in path[:-1]:
                cur = cur[k]
            cur[path[-1]] = "x"
            with self.subTest(path=path):
                with self.assertRaises(AnswersError) as ctx:
                    validate(bad, strict=True)
                self.assertIn(where, str(ctx.exception))
                warns: list[str] = []
                validate(bad, strict=False, unknown_warnings=warns)
                self.assertTrue(any(where in w for w in warns), warns)


if __name__ == "__main__":
    unittest.main()
