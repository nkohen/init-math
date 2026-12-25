"""Overlay loading: metadata (overlay.toml) and optional schema extension (schema.py)."""
from __future__ import annotations

import importlib.util
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

_COMMIT_TAG_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass
class OverlayMeta:
    dir: Path
    name: str
    version: str
    commit_tag: str
    version_trailer: str
    templates_dir: Path
    suppress: tuple[str, ...] = field(default_factory=tuple)


def load_overlay_meta(overlay_dir: Path | str) -> OverlayMeta:
    d = Path(overlay_dir).expanduser().resolve()
    if not d.is_dir():
        raise FileNotFoundError(f"overlay directory does not exist: {d}")
    toml_path = d / "overlay.toml"
    data: dict = {}
    if toml_path.exists():
        with open(toml_path, "rb") as f:
            data = tomllib.load(f)
    name = str(data.get("name") or d.name).strip()
    version = str(data.get("version") or "0.0.0").strip()
    commit_tag = str(data.get("commit_tag") or name).strip()
    if not _COMMIT_TAG_RE.match(commit_tag):
        raise ValueError(
            f"overlay.toml commit_tag {commit_tag!r} must match {_COMMIT_TAG_RE.pattern}"
        )
    version_trailer = str(data.get("version_trailer") or f"{name} version").strip()
    raw_suppress = data.get("suppress") or []
    if not isinstance(raw_suppress, list):
        raise ValueError("overlay.toml suppress must be a list of module ids or relative paths")
    suppress = tuple(str(x).strip() for x in raw_suppress if str(x).strip())
    templates_dir = d / "templates"
    if not templates_dir.is_dir():
        if (d / "core").is_dir() or (d / "modules").is_dir():
            templates_dir = d
    return OverlayMeta(
        dir=d,
        name=name,
        version=version,
        commit_tag=commit_tag,
        version_trailer=version_trailer,
        templates_dir=templates_dir,
        suppress=suppress,
    )


def load_overlay_schema(overlay_dir: Path | str | None) -> ModuleType | None:
    if not overlay_dir:
        return None
    d = Path(overlay_dir).expanduser().resolve()
    sp = d / "schema.py"
    if not sp.is_file():
        return None
    spec = importlib.util.spec_from_file_location("init_project_overlay_schema", sp)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
