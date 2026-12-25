#!/usr/bin/env python3
"""web-quarantine-guard (PreToolUse, web + edit): enforce the Dual-LLM boundary.

  1. Web tools (`web` action) are permitted ONLY when `ev.agent_type == "web-reader"`.
  2. When `ev.agent_type == "web-reader"`, edits are permitted ONLY under `proposed/`.

Honest scope: tamper-evident guard, not a sandbox.
Bypass for the owner: WEB_QUARANTINE_OK=1 (or HOOKS_QUIET=1).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "web-quarantine-guard"
WEB_READER = "web-reader"


def _norm_rel(root: str, raw: str, cwd: str = "") -> str:
    s = raw.strip().strip("'\"")
    if not s:
        return ""
    p = Path(s)
    base = Path(cwd) if cwd else Path(root)
    if not p.is_absolute():
        p = base / p
    try:
        return p.resolve(strict=False).relative_to(Path(root).resolve(strict=False)).as_posix()
    except (ValueError, OSError):
        r = s.replace("\\", "/")
        while r.startswith("./"):
            r = r[2:]
        return r


def _edit_rels(ev: _payload.Event) -> list[str]:
    if ev.tool_name == "apply_patch":
        rels: list[str] = []
        for ln in ev.command.splitlines():
            m = re.match(r"^\*\*\* (?:Add|Update|Delete) File:\s*(.+)$", ln)
            if m:
                rels.append(_norm_rel(ev.root, m.group(1), ev.cwd))
        return rels
    return [_norm_rel(ev.root, p, ev.cwd) for p in ev.paths]


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse":
        return
    if os.environ.get("WEB_QUARANTINE_OK") == "1" or os.environ.get("HOOKS_QUIET") == "1":
        return
    if ev.action == "web" and ev.agent_type != WEB_READER:
        who = ev.agent_type or "main session"
        _payload.block(
            f"[{HOOK}] Refused: web access from {who} violates web quarantine. "
            f"Delegate web fetches to the `{WEB_READER}` subagent, which writes untrusted "
            "summaries only into gitignored `proposed/`. "
            "(Bypass for the owner: WEB_QUARANTINE_OK=1.)"
        )
    if ev.action == "edit" and ev.agent_type == WEB_READER:
        bad = [r for r in _edit_rels(ev) if not r.startswith("proposed/")]
        if bad:
            _payload.block(
                f"[{HOOK}] Refused: `{WEB_READER}` may write ONLY under `proposed/`, "
                f"not: {', '.join(sorted(set(bad)))}. "
                "(Bypass for the owner: WEB_QUARANTINE_OK=1.)"
            )


if __name__ == "__main__":
    _payload.run(main, HOOK)
