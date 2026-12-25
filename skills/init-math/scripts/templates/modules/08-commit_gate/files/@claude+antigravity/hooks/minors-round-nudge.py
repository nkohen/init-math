#!/usr/bin/env python3
"""minors-round-nudge: refuse once a review round run for a passing verdict's minor points alone.

Event: PreToolUse, action `spawn`, for a reviewer of the commit gate (the keys of
[gates.verdicts] in project.toml). Shipped only to Claude Code projects (it lives under
`@claude/`): other harnesses hide the brief from hooks.

A passing verdict whose issues are all minor ends the round: the text is committed as the
reviewer saw it, the minor points are held (`bin/gate-stamp --held`), and they are applied
with the file's next substantive revision, whose review reads them. A round run for the
minor points alone returns new minor points in its own edits, so such rounds do not converge
(the gate-chain skill, "Minor points after a passing verdict"). This hook fires when a
reviewer is dispatched on a file it named in its brief, its latest verdict on that file passed
with minor points listed (a failing verdict recorded as passing because every issue in it is
minor counts: [gates] minors_only_pass), and the file changed since that verdict: the likely
case is a round for those points. It cannot tell a substantive revision, the tidy-up round before the owner
reads a reader-facing document, or a fix-check from such a round, so re-issuing proceeds. A
`LAST LOOK` brief is left alone (it answers one question).
Nudge, not a ban: fires once per reviewer, file and held verdict.
Bypass: MINORS_ROUND_OK=1, HOOKS_QUIET=1, or re-issue.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "minors-round-nudge"


def _load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


def main(ev):
    if ev.action != "spawn" or os.environ.get("MINORS_ROUND_OK") == "1":
        return
    root = Path(ev.root)
    stamp_py, log_py = root / "bin" / "gate-stamp", Path(__file__).resolve().parent / "gate-dispatch-log.py"
    if not (root / ".gates" / "stamps.jsonl").is_file() or not stamp_py.is_file() or not log_py.is_file():
        return
    gs = _load(stamp_py, "_gate_stamp")
    names = set(gs.verdicts(root))
    gate = ev.agent_type if ev.agent_type in names else None
    if not gate:
        return
    text = _payload.brief_text(ev.prompt or "", str(root))
    if "LAST LOOK" in text:
        return
    log = _load(log_py, "_gate_dispatch_log")
    for rel in log.brief_targets(ev.prompt or "", root):
        if "fix-check" in text.lower():
            since = gs.cycle_start(root, rel)
            v = gs.verdicts(root)
            _, latest = gs._latest_matching(
                gs.read_rows(root / ".gates" / "stamps.jsonl"),
                lambda r: (r.get("gate") == gate and r.get("path") == rel
                           and r.get("ts", "") >= since
                           and r.get("kind", "review") not in ("last-look", "interrupted", "audit")),
            )
            if latest is not None and latest.get("kind") == "fix-check" and gs.row_passed(latest, v):
                _payload.nudge_once(ev, HOOK, f"chain|{gate}|{rel}|{latest.get('id')}", (
                    f"{gate}'s latest stamp on {rel} this cycle is already a passing fix-check "
                    f"({latest.get('verdict')}, {str(latest.get('ts', ''))[:10]}). Do not chain "
                    f"another fix-check for newly listed minors: commit as reviewed, run a full "
                    f"review for substantive changes, or pass --allow-chain to bin/gate-stamp if "
                    f"the owner asked for another fix-check."))
        for row, items in gs.held_minors(root, rel, gate):
            key = gs.statement_key(root, gate, rel) if row.get("pkey") else None
            if gs.same_content(row, gs.blob_of(root, rel), key):
                continue  # the text as reviewed: not a round on changed text
            shown = "\n".join(f"  {x}" for x in items[:6]) + ("\n  ..." if len(items) > 6 else "")
            _payload.nudge_once(ev, HOOK, f"{gate}|{rel}|{row.get('id')}", (
                f"{gate} passed {rel} on {str(row.get('ts', ''))[:10]} ({row.get('verdict')}) with "
                f"{len(items)} minor point(s), and {rel} has changed since:\n{shown}\n"
                f"A review round for minor points alone is not run: commit the text as reviewed, "
                f"hold the points (bin/gate-stamp --held {rel}) and apply them with the file's next "
                f"substantive revision (the gate-chain skill, \"Minor points after a passing "
                f"verdict\"). Re-issue if this revision changes a statement, a proof, the evidence "
                f"or the claim, if it is the tidy-up round before the owner reads a reader-facing "
                f"document, or if it is a fix-check the owner asked for."))
    return


if __name__ == "__main__":
    _payload.run(main, HOOK)
