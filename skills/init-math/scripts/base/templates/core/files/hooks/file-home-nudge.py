#!/usr/bin/env python3
"""file-home-nudge (PreToolUse, edit): keep working files out of notes/.

notes/ holds standing notes on how the project works. Working files, plans, or checks
belong under work/<slug>/ (or work/<slug>/scratch/ for git-ignored throwaway files).
Bypass: HOOKS_QUIET=1. See docs/discipline/work-folders.md.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "file-home-nudge"


def main(ev: _payload.Event) -> None:
    if ev.action != "edit":
        return
    root = Path(ev.root).resolve()
    notes = root / "notes"
    new = []
    for p in ev.paths:
        f = Path(p) if Path(p).is_absolute() else Path(ev.cwd or ev.root) / p
        f = f.resolve()
        if not f.is_relative_to(root) or f.exists():
            continue
        if f.is_relative_to(notes):
            new.append(f.relative_to(root).as_posix())
    if not new:
        return
    _payload.nudge_once(
        ev, HOOK, "|".join(sorted(new)),
        f"New file under notes/: {', '.join(new)}. notes/ is for standing notes on how the "
        "project works. Put working drafts, plans, or checks in work/<slug>/ (copy "
        "work/TEMPLATE/ and add a row to work/_index.md); throwaway files go in "
        "work/<slug>/scratch/. Re-issue the edit if this really is a standing note.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
