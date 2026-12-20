"""The render stamp: which init-math rendered a project.

A version number names many commits, and an install from a tarball or for Codex has no commit
to record. The stamp is a content hash of what renders a project (the renderer's Python and
every template), so the same bytes give the same stamp however init-math was installed.

What is hashed, and why:
- Under `templates/`: every file the renderer would read or copy, whatever its extension.
  The renderer copies a non-`.tmpl` file as it is (`bin/` scripts have no extension,
  `.gitattributes`, `.githooks/pre-commit`), so a list of extensions would miss a file that
  changes the output. Only `is_junk` files are left out, and the renderer's own walk skips
  the same ones, so nothing that is hashed is ignored and nothing ignored is hashed.
- Elsewhere under `scripts/`: `*.py` only (the renderer, the adapters, `init_project.py`).
- Not hashed: file modes, mtimes, `__pycache__/` (the renderer's own imports create it, so it
  would change the hash between a first and a second render), `*.pyc`, `.DS_Store`, editor
  swap and backup files, AppleDouble `._*` files.
- Each file contributes its path relative to `scripts/` (POSIX) and its raw bytes, in sorted
  path order, with lengths so that no two trees can give the same byte stream.

The commit id is not part of the stamp: it depends on how init-math was installed, so it goes
in the initial commit message only.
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


def _entries(scripts: Path, templates: Path) -> dict[str, Path]:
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


def content_hash(templates: Path | None = None, scripts: Path | None = None) -> str:
    """SHA-256 (hex) of the renderer and the templates; see the module docstring."""
    scripts = Path(scripts) if scripts else SCRIPTS_DIR
    templates = Path(templates) if templates else scripts / "templates"
    h = hashlib.sha256()
    for rel, p in sorted(_entries(scripts, templates).items()):
        name, data = rel.encode("utf-8"), p.read_bytes()
        h.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    return h.hexdigest()


def plugin_version(root: Path | None = None) -> str:
    """The version in init-math's plugin manifest (`.claude-plugin/plugin.json`,
    `.antigravity-plugin/plugin.json`, or the `plugin.json` Codex installs), or "unknown"."""
    root = Path(root) if root else SCRIPTS_DIR.parents[2]
    for rel in (".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json", "plugin.json"):
        try:
            return str(json.loads((root / rel).read_text())["version"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return "unknown"
