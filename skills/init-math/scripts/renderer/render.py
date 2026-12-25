"""Thin facade over `base.renderer.render` bound to the init-math overlay."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from base.renderer import render as _base
from base.renderer.overlay import OverlayMeta, load_overlay_meta
from .answers import AnswersError, read_answers, validate

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
OVERLAY_DIR = SCRIPTS_DIR
TEMPLATES_DIR = SCRIPTS_DIR / "templates"
BASE_TEMPLATES_DIR = _base.TEMPLATES_DIR

ADAPTERS = _base.ADAPTERS
RenderError = _base.RenderError
Module = _base.Module
FRAGMENTS = _base.FRAGMENTS
STATUSES = _base.STATUSES
resolve_enabled = _base.resolve_enabled

# Kept for --list-modules / tests noting deferred modules.
CATALOG = {
    "core": 0,
    "questions": 1, "conjectures": 2, "known_results": 3, "literature": 4,
    "gates": 5, "readers": 6, "scans": 7, "commit_gate": 8,
    "firsthand": 9, "experiments": 10, "cache": 11, "lean": 12,
    "tiers": 13, "stopping": 14, "launch": 15, "guard": 16,
    "reflect": 17, "retro": 18, "program_review": 19, "daemon": 20, "usage": 21,
    "attempts": 22,
}

_SUPPRESSED_BASE_MODS = frozenset({"design_doc", "wiki", "web_quarantine"})


def load_modules(templates: Path = TEMPLATES_DIR, overlay_templates: Path | None = None) -> list[Module]:
    """Load base + init-math overlay modules, excluding suppressed base-only modules."""
    ov_tpl = overlay_templates if overlay_templates is not None else templates
    mods = _base.load_modules(BASE_TEMPLATES_DIR, overlay_templates=ov_tpl)
    meta = load_overlay_meta(OVERLAY_DIR)
    suppressed = {s for s in meta.suppress if "/" not in s and "." not in s} | _SUPPRESSED_BASE_MODS
    return [m for m in mods if m.id not in suppressed]


def _temp_overlay_for(templates: Path) -> OverlayMeta | None:
    return None if Path(templates).resolve() == TEMPLATES_DIR.resolve() else OverlayMeta(
        dir=OVERLAY_DIR,
        name="init-math",
        version="0.4.0",
        commit_tag="init-math",
        version_trailer="init-math version",
        templates_dir=Path(templates).resolve(),
        suppress=load_overlay_meta(OVERLAY_DIR).suppress,
    )


def render_project(ans: dict, out: Path, templates: Path = TEMPLATES_DIR,
                   given: dict | None = None) -> dict:
    """Render an init-math project by composing init-math overlay on top of base/."""
    templates = Path(templates)
    if templates.resolve() == TEMPLATES_DIR.resolve():
        return _base.render_project(
            ans, out, templates=BASE_TEMPLATES_DIR, given=given, overlay_dir=OVERLAY_DIR
        )
    # Support tests passing a copied/modified templates directory (overlay templates).
    import tempfile
    import shutil
    with tempfile.TemporaryDirectory(prefix="init-math-ov-") as td:
        tmp_ov = Path(td)
        shutil.copy2(OVERLAY_DIR / "overlay.toml", tmp_ov / "overlay.toml")
        (tmp_ov / "schema.py").write_text("from schema import *  # noqa: F401,F403\n", encoding="utf-8")
        (tmp_ov / "templates").symlink_to(templates.resolve())
        return _base.render_project(
            ans, out, templates=BASE_TEMPLATES_DIR, given=given, overlay_dir=tmp_ov
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="renderer", description=__doc__.splitlines()[0])
    ap.add_argument("--answers", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--templates", default=str(TEMPLATES_DIR))
    args = ap.parse_args(argv)
    if sys.version_info < (3, 11):
        print("init-math needs Python >= 3.11", file=sys.stderr)
        return 2
    try:
        given = read_answers(args.answers)
        report = render_project(validate(given), Path(args.out), Path(args.templates), given)
    except (AnswersError, RenderError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps({k: report[k] for k in ("harness", "modules_on", "modules_off", "hooks_skipped")}, indent=2))
    return 0


__all__ = ["render_project", "load_modules", "resolve_enabled", "validate", "RenderError", "main",
           "TEMPLATES_DIR", "CATALOG"]

if __name__ == "__main__":
    raise SystemExit(main())
