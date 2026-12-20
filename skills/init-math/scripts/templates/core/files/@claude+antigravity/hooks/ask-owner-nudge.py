"""ask-owner-nudge: refuse once a structured question to the owner that they cannot answer as
written: an option with a thin description, or a label used but never defined.

Event: PreToolUse, action `ask` (the harness's structured ask-the-owner tool), and
PostToolUse on the same tool. Shipped to Claude Code and Antigravity projects (it lives
under `@claude+antigravity/`); harnesses without such a tool do not get it.

PreToolUse: refuses once per distinct question set when
  * an option's description is under MIN_WORDS words (every option says in plain words what
    concretely changes in the project if chosen: which documents, claims or work), or
  * the question text uses a bare label ("(A)", "option B", "A or B") that neither the text
    nor an option's label defines.
Re-issuing the identical question proceeds.

PostToolUse: the question reached the owner; record the time
(logs/state/owner-asked.last, hooks/_payload.py). For 30 minutes after that, this hook and
askquestion-fanout-nudge stay silent, so a decision walkthrough the owner asked for is not
refused question by question.

Unlike the fan-out nudge, this one does not skip owner-only decisions: those are the ones the
owner most needs the context for. See docs/discipline/owner-reports.md.
Bypass: ASK_CONTEXT_OK=1 or HOOKS_QUIET=1. Fails open, loudly (hooks/_payload.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "ask-owner-nudge"
MIN_WORDS = 12

# A bare label: "(A)", "option B", "A or B" (single capital letters A-D).
LABEL_RE = re.compile(r"\(([A-D])\)|\b[Oo]ption ([A-D])\b|\b([A-D]) or ([A-D])\b")


def _defined_in(text: str, letter: str) -> bool:
    """`A:`, `A —`, `A =`, `(A) is ...`, `option A means ...` in the same text."""
    return bool(re.search(
        rf"(?:\(\s*{letter}\s*\)|\b[Oo]ption {letter}|\b{letter})\s*(?::|—|–|=|-{{1,2}}\s|\bis\b|\bmeans\b)",
        text))


def _defined_by_option(options: list, letter: str) -> bool:
    for o in options:
        label = str(o.get("label") or "").strip() if isinstance(o, dict) else ""
        if label == letter or re.match(rf"^\(?{letter}\)?\s*[:.)—–-]", label) \
                or re.match(rf"^[Oo]ption {letter}\b", label):
            return True
    return False


def problems(qs: list, harness: str = "claude") -> list[str]:
    out = []
    for q in qs:
        if not isinstance(q, dict):
            continue
        text = str(q.get("question") or "")
        options = [o for o in q.get("options") or [] if isinstance(o, dict)]
        letters = set()
        for m in LABEL_RE.finditer(text):
            letters.update(g for g in m.groups() if g)
        for letter in sorted(letters):
            if not _defined_in(text, letter) and not _defined_by_option(options, letter):
                out.append(f"label {letter} is used in the question but defined nowhere in it")
        for o in options:
            label = str(o.get("label") or "")
            desc = str(o.get("description") or "")
            n = len(desc.split())
            if n < MIN_WORDS:
                if harness == "antigravity" and desc == label:
                    out.append(f"option '{label[:40]}' is only {n} words")
                else:
                    out.append(f"option '{label[:40]}' has a {n}-word description")
    return out


def main(ev: _payload.Event) -> None:
    if ev.action != "ask":
        return
    if ev.event == "PostToolUse":
        _payload.mark_owner_asked(ev.root)
        return
    if os.environ.get("ASK_CONTEXT_OK") == "1" or _payload.owner_asked_recently(ev.root):
        return
    ti = ev.raw.get("tool_input") or {}
    qs = ti.get("questions") if isinstance(ti, dict) else None
    if not isinstance(qs, list):
        return
    found = problems(qs, harness=ev.harness)
    if not found:
        return
    key = hashlib.sha1(json.dumps(qs, sort_keys=True).encode()).hexdigest()
    _payload.nudge_once(
        ev, HOOK, key,
        "The owner cannot answer this question as written. Noticed: " + "; ".join(found[:4])
        + ". Give each option, in plain words, what concretely changes if it is chosen (which "
        "documents, claims or work), mark your recommendation, and define every label (A, B, "
        "option 2) where it is used. If the question already does, re-send it unchanged "
        "(bypass: ASK_CONTEXT_OK=1). See docs/discipline/owner-reports.md.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
