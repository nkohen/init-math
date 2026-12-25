"""Thin facade over `base.renderer.answers` bound to the init-math overlay."""
from __future__ import annotations

from pathlib import Path

from base.renderer import answers as _base
from schema import (  # noqa: F401
    BUILTIN_MOVES,
    CAS_NAMES,
    DEFAULT_LABELS,
    DEFAULT_LIMITS,
    DEFAULT_REVIEW_LIMIT,
    EXAMPLE_KINDS,
    PROBLEM_RELATIONS,
    PROOF_ASSISTANTS,
    REQUIRED_KEYS,
    RESEARCH_KINDS,
    TOOL_SIGNATURES,
    default_driver,
    default_signatures,
    names_cas,
    slugify,
    tie_label_problem,
)

OVERLAY_DIR = Path(__file__).resolve().parent.parent
HARNESSES = _base.HARNESSES
ANTIGRAVITY_TIERS = _base.ANTIGRAVITY_TIERS
DEFAULT_TIERS = _base.DEFAULT_TIERS
COMMON_SIGNATURES = _base.COMMON_SIGNATURES
AnswersError = _base.AnswersError
read_answers = _base.read_answers


def validate(a: dict, *, strict: bool = True, unknown_warnings: list[str] | None = None) -> dict:
    return _base.validate(a, strict=strict, unknown_warnings=unknown_warnings, overlay_dir=OVERLAY_DIR)


def load_answers(path: str | Path, *, strict: bool = True, unknown_warnings: list[str] | None = None) -> dict:
    return _base.load_answers(path, strict=strict, unknown_warnings=unknown_warnings, overlay_dir=OVERLAY_DIR)


def warnings_for(ans: dict, base: Path | None = None) -> list[str]:
    return _base.warnings_for(ans, base=base, overlay_dir=OVERLAY_DIR)


def stored_answers(given: dict, ans: dict) -> dict:
    return _base.stored_answers(given, ans, overlay_dir=OVERLAY_DIR)
