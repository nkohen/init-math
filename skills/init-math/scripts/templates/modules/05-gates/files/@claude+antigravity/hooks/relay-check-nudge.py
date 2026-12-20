#!/usr/bin/env python3
"""relay-check-nudge: refuse once a brief that relays a reviewer's proposed fix unchecked.

Event: PreToolUse, action `spawn`, for any agent that is not a reviewer (a worker, the
general agent). Shipped only to Claude Code projects (it lives under `@claude/`): other
harnesses hide the brief from hooks.

A reviewer's proposed fix (its replacement wording or mathematics) is the reviewer's reading,
not a fact: it can misquote the text, cite the wrong line of a source, or be wrong. Relayed
unchecked, a worker applies it faithfully. So the coordinator opens the place the fix touches
and the source it rests on, compares, and records the check in the brief as a line

    checked: <source file>:<line> — <what was compared>

(the gate-chain skill, "Relaying a reviewer's text"). This hook looks for a relayed fix:
  * a pasted reviewer issue line (`location — defect — why — fix — major|minor`);
  * "minimal fix", "the referee's proposed wording", "the auditor suggests", "per the
    review", "apply the reviewer's fixes", with the project's reviewer names as well as
    reviewer, referee, auditor;
and, when it finds one and the brief (the prompt plus any brief file it names) has no
`checked: <file>:<line>` line, refuses once. A reviewer's own brief is not checked: the
severity check is given the referee's objections word for word on purpose.
Nudge, not a ban: fires once per agent and brief; re-issuing proceeds (the brief relays no
fix, or the check is recorded elsewhere).
Bypass: RELAY_CHECK_OK=1, HOOKS_QUIET=1, or re-issue.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "relay-check-nudge"
REVIEWERS = {"claim-auditor", "proof-referee", "red-team", "severity-check", "cold-reader",
             "expositor", "provenance", "tie-auditor"}
NOT_RELAYS = {"lit-search"}
DASH = r"(?:—|–|--| - )"
# A reviewer issue line as the report forms write it, pasted: two or more dash-separated
# fields ending in its severity.
ISSUE_LINE = re.compile(r"^[^\n]*" + DASH + r"[^\n]*" + DASH + r"[ \t*_]*(?:major|minor)[ \t*_.)]*$",
                        re.I | re.M)
CHECKED = re.compile(r"^[ \t>*_-]*checked[*_]*:[ \t*_]*`?[^\s`]+:\d+", re.I | re.M)
FIXWORD = r"(?:fix(?:es)?|wording|replacement|rewrite|correction|suggestions?|change)"


def relay_patterns(names: set[str]) -> re.Pattern:
    who = "|".join(sorted({re.escape(n) for n in names} | {"reviewers?", "referees?", "auditors?",
                                                           "review", "gates?"}, key=len, reverse=True))
    return re.compile(
        r"\bminimal fix\b"
        rf"|\b(?:{who})(?:'s|s')?\s+(?:proposed|suggested|recommended|minimal)\s+{FIXWORD}\b"
        rf"|\b(?:{who})\s+(?:proposes|proposed|suggests|suggested|recommends|recommended)\b"
        rf"|\bper the (?:{who})\b"
        rf"|\b(?:apply|make|address)\s+(?:the|each|its|their|these)\s+(?:{who})(?:'s|s')?\s+"
        rf"(?:{FIXWORD}|points|issues|objections)\b",
        re.I)


def relays(text: str, names: set[str]) -> list[str]:
    found = [m.group(0).strip() for m in relay_patterns(names).finditer(text)]
    found += ["a pasted reviewer issue line" for _ in ISSUE_LINE.finditer(text)][:1]
    return sorted(set(found), key=str.lower)


def main(ev):
    if ev.action != "spawn" or not ev.prompt:
        return
    names = _payload.reviewer_names(ev.root, frozenset(REVIEWERS))
    if ev.agent_type in names or ev.agent_type in NOT_RELAYS:
        return
    if os.environ.get("RELAY_CHECK_OK") == "1":
        return
    text = _payload.brief_text(ev.prompt, ev.root)
    hits = relays(text, names)
    if not hits or CHECKED.search(text):
        return
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]
    shown = ", ".join(f"'{h[:60]}'" for h in hits[:3])
    _payload.nudge_once(
        ev, HOOK, f"{ev.agent_type}|{digest}",
        f"This brief relays a reviewer's proposed fix ({shown}) with no 'checked:' line. A "
        "reviewer's fix is its reading, not a fact: before a worker applies it, open the place "
        "it touches and the source it rests on, compare, and add one line per fix: "
        "'checked: <source file>:<line> — <what was compared>' (bin/quote-check prints the "
        "file:line of a quoted passage). Why: a misquoted or wrong fix, relayed, gets applied "
        "faithfully. See the gate-chain skill, 'Relaying a reviewer's text'. If the brief "
        "relays no fix, re-issue it unchanged (or set RELAY_CHECK_OK=1).",
    )


if __name__ == "__main__":
    _payload.run(main, HOOK)
