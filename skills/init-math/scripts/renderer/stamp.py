"""Thin facade over `base.renderer.stamp` combining base and init-math overlay hashes."""
from __future__ import annotations

from pathlib import Path

from base.renderer.stamp import is_junk, plugin_version  # noqa: F401
from schema import composite_content_hash

SCRIPTS_DIR = Path(__file__).resolve().parent.parent


def content_hash(templates: Path | None = None, scripts: Path | None = None) -> str:
    """SHA-256 (hex) of the vendored base engine+templates plus init-math overlay."""
    return composite_content_hash(templates=templates, scripts=scripts)


__all__ = ["SCRIPTS_DIR", "is_junk", "content_hash", "plugin_version"]
