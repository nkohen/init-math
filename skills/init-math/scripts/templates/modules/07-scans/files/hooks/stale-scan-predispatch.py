#!/usr/bin/env python3
"""stale-scan pre-dispatch nudge (PreToolUse, spawn).

When claim-auditor, proof-referee or red-team is dispatched AGAIN on a file that was edited
since its previous dispatch, and `bin/stale-status-scan` has not been run on that file since
the edit, refuse once. Why: a fix that changes a claim usually leaves the old phrasing in
other places in the file, and the reviewer then spends a round finding them.
Run `bin/stale-status-scan --phrase "<old phrase>" <file>` and re-dispatch, or re-issue the
same dispatch to proceed. Bypass: STALE_SCAN_OK=1 or HOOKS_QUIET=1.
An edit made with the file-editing tool is usually scanned already: hooks/stale-scan-after-edit.py
runs the scan on the wording the edit removed and records the time, so this hook fires mostly
after edits made through a shell command or a script, or edits that one could not scan.
A brief file the prompt points to (_payload.brief_text) is read as part of the brief. When the
brief names its target on a `Reviewed:` (or FILE:, Target:) line, only that line's paths count:
the others are cited evidence, not under review. A path in a "do not open/read" clause, and
the brief file itself, never count. A brief with a `kind: wording` line (a wording-only change,
which leaves no old claim behind) is let through; the dispatch time is still recorded. A
`kind: fix` brief is not: a fix that changes a claim is what the scan is for.
Reads logs/state/stale-scan-times.json (written by bin/stale-status-scan); keeps its own
dispatch times in logs/state/stale-scan-predispatch.json. See docs/discipline/scans.md.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "stale-scan-predispatch"
REVIEWERS = {"claim-auditor", "proof-referee", "red-team"}
PATH_RE = re.compile(r"(?<![\w/:.-])(?!https?://)[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:md|tex|txt)\b")


def _load(p: Path) -> dict:
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def main(ev):
    if ev.action != "spawn" or ev.agent_type not in REVIEWERS or os.environ.get("STALE_SCAN_OK") == "1":
        return
    root = Path(ev.root).resolve()
    state = _payload.state_dir(str(root))
    disp_f = state / "stale-scan-predispatch.json"
    dispatched = _load(disp_f)
    scans = _load(state / "stale-scan-times.json")
    now, stale = time.time(), []
    briefs = set(_payload.brief_files(ev.prompt, str(root)))
    text = _payload.brief_text(ev.prompt, str(root))
    targets = _payload.target_text(text)
    wording = _payload.fix_kind(text) == "wording"
    for m in PATH_RE.finditer(targets):
        if targets is text and _payload.negated(text, m.start()):
            continue
        p = (root / m.group(0)).resolve()
        if root not in p.parents or not p.is_file() or p in briefs:
            continue
        rel = p.relative_to(root).as_posix()
        mtime = p.stat().st_mtime
        last = dispatched.get(rel)
        if last is not None and mtime > last and scans.get(rel, 0) < mtime:
            stale.append((rel, int(mtime)))
        dispatched[rel] = now
    disp_f.write_text(json.dumps(dispatched, indent=1, sort_keys=True))
    if not stale or wording:
        return
    names = ", ".join(r for r, _ in stale)
    _payload.nudge_once(
        ev, HOOK, "|".join(f"{r}@{t}" for r, t in stale),
        f"Re-dispatching {ev.agent_type} on {names}, which changed since the last review, with no "
        "stale-status-scan since the change. A fix that changes a claim usually leaves the old "
        "wording elsewhere in the file. Edits made with the file-editing tool are scanned automatically; "
        "this change was not (made by a shell command or script, or one the automatic scan could "
        "not cover). Run bin/stale-status-scan --phrase \"<old phrase>\" "
        f"{names} first, or re-issue to proceed. See docs/discipline/scans.md.",
    )


if __name__ == "__main__":
    _payload.run(main, HOOK)
