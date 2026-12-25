"""The render stamp: which init-project (and optional overlay) rendered a project.

A content hash of what renders a project (the renderer's Python and every template), so the
same bytes give the same stamp however init-project was installed (checkout or tarball).
The git commit id is NOT part of the stamp.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent

_JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
_JUNK_SUFFIXES = {".pyc", ".pyo", ".swp", ".swo", ".swx", ".orig", ".rej", ".bak", ".tmp"}


def is_junk(path: Path) -> bool:
    """A file no template author wrote: OS and editor droppings and Python's bytecode."""
    n = path.name
    return (n in _JUNK_NAMES or path.suffix in _JUNK_SUFFIXES or n.endswith("~")
            or n.startswith((".#", "._")) or (n.startswith("#") and n.endswith("#"))
            or "__pycache__" in path.parts)


def _hash_entries(entries: dict[str, Path]) -> str:
    h = hashlib.sha256()
    for rel, p in sorted(entries.items()):
        name, data = rel.encode("utf-8"), p.read_bytes()
        h.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    return h.hexdigest()


def _base_entries(scripts: Path, templates: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for p in scripts.rglob("*.py"):
        rel = p.relative_to(scripts)
        if p.is_file() and rel.parts[0] != "templates" and not is_junk(rel):
            found[rel.as_posix()] = p
    for p in templates.rglob("*"):
        rel = p.relative_to(templates)
        if p.is_file() and not is_junk(rel):
            found["templates/" + rel.as_posix()] = p
    return found


def _overlay_entries(overlay_dir: Path) -> dict[str, Path]:
    """Hash only overlay files that affect rendering (overlay.toml, schema.py, templates/**,
    scripts/**/*.py) so overlay docs/tests/notes do not churn render stamps."""
    found: dict[str, Path] = {}
    for top in ("overlay.toml", "schema.py"):
        fp = overlay_dir / top
        if fp.is_file() and not is_junk(fp.relative_to(overlay_dir)):
            found[top] = fp
    tpl = overlay_dir / "templates"
    if tpl.is_dir():
        for p in tpl.rglob("*"):
            rel = p.relative_to(overlay_dir)
            if p.is_file() and not is_junk(rel):
                found[rel.as_posix()] = p
    scr = overlay_dir / "scripts"
    if scr.is_dir():
        for p in scr.rglob("*.py"):
            rel = p.relative_to(overlay_dir)
            if p.is_file() and not is_junk(rel):
                found[rel.as_posix()] = p
    return found


def content_hash(templates: Path | None = None, scripts: Path | None = None) -> str:
    """SHA-256 (hex) of the base renderer and templates."""
    scripts = Path(scripts) if scripts else SCRIPTS_DIR
    templates = Path(templates) if templates else scripts / "templates"
    return _hash_entries(_base_entries(scripts, templates))


def overlay_hash(overlay_dir: Path | str) -> str:
    """SHA-256 (hex) of an overlay tree (excluding .git and junk files)."""
    return _hash_entries(_overlay_entries(Path(overlay_dir)))


def composite_hash(templates: Path | None = None, scripts: Path | None = None,
                   overlay_dir: Path | str | None = None) -> dict[str, str | None]:
    """Return {'base': sha256hex, 'overlay': sha256hex|None}."""
    base_h = content_hash(templates=templates, scripts=scripts)
    ov_h = overlay_hash(overlay_dir) if overlay_dir else None
    return {"base": base_h, "overlay": ov_h}


def plugin_version(root: Path | None = None) -> str:
    """The version in init-project's plugin manifest or VERSION file, or 'unknown'."""
    explicit = root is not None
    root = Path(root) if root else SCRIPTS_DIR.parents[2]
    for rel in (".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json", "plugin.json"):
        try:
            return str(json.loads((root / rel).read_text(encoding="utf-8"))["version"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    candidates = [root / "VERSION"]
    if not explicit:
        candidates.append(SCRIPTS_DIR / "VERSION")
    for vf in candidates:
        if vf.is_file():
            return vf.read_text(encoding="utf-8").strip() or "unknown"
    return "unknown"
