#!/usr/bin/env python3
"""brief-leak-nudge: refuse once a reviewer brief that tells the reviewer the claim's history.

Event: PreToolUse, action `spawn`, for `claim-auditor`, `proof-referee` and `red-team`.
Shipped to Claude Code and Antigravity (`@claude+antigravity/`): other harnesses hide the
brief from hooks.

A reviewer judges what it is given. Told that an earlier pass found the claim sound, or
how confident the author is, it judges toward that: models switch from right answers to
wrong ones after reading what peers concluded. So the brief withholds earlier verdicts, the
author's confidence and the exploration (the gate-chain skill, "The brief"). This hook
looks for the leaks it can see:
  * a passing verdict word (SOUND, CLEAN, SURVIVED, ...; from [gates.verdicts] when the
    project has it) as a whole upper-case word, except on a quoted evidence entry
    (`result: <WORD>`) or a line that lists verdict options (it also names a failing word);
  * `CREDENCE NOW` or an `author-miss:` line;
  * a phrase such as "already checked", "previous round", "held up", "the author believes",
    except inside quotation marks, on a `>` quote line or on a CLAIM:/CITED:/READING: line
    (a verbatim quote of the text under review: "the previous round of the protocol").
A brief file the prompt points to (_payload.brief_text) is read as part of the brief.
The files the brief points the reviewer at are checked too, by name and by content: a path
under .gates/ (the review stamps and dispatches), and a file holding a `CREDENCE NOW` or
`author-miss:` line or a passing `Verdict:` line (a worker's handback, the author check, a
saved review). Agent charter files (`.agents/plugins/*/agents/*`, `.claude/agents/*`,
`.codex/agents/*`) are skipped because charters carry example `Verdict:` lines and `/swarm`
briefs must point reviewers at their own charter. Recorded evidence entries and credence
lines in the files stay: the reviewers are told to judge without them.
Nudge, not a ban: fires once per reviewer and set of leaks; re-issuing proceeds (a
quoted evidence line the reviewer needs is a reason to). It does not check the owner's name
(the provenance reviewer needs it) or scratch paths (briefs live there).
Bypass: BRIEF_LEAK_OK=1, HOOKS_QUIET=1, or re-issue.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402
import tomllib  # noqa: E402  (after _payload, which re-runs an old python3)

HOOK = "brief-leak-nudge"
REVIEWERS = {"claim-auditor", "proof-referee", "red-team"}
PASSING = ["SOUND", "SOUND-MINOR", "CLEAN", "SURVIVED", "SELF-CONTAINED", "READER-READY", "ATTRIBUTION-CLEAN"]
FAILING = ["OVER-CLAIMED", "UNSUPPORTED", "INCONSISTENT", "NEEDS-WORK", "REFUTED", "NARROWED",
           "INCONCLUSIVE", "SUPPORT-WITHDRAWN", "NEEDS-CONTEXT", "NEEDS-CITATIONS"]
PHRASES = re.compile(
    r"\balready (checked|reviewed|passed|verified)\b|\bprevious (pass|round|review)\b"
    r"|\bheld up\b|\bthe (author|worker) (is confident|believes)\b", re.I)
MARKS = re.compile(r"CREDENCE NOW|author-miss:")
# A verbatim quote of the text under review: phrases in it are the document's, not history.
QUOTED = re.compile(r'"[^"\n]*"|\u201c[^\u201d\n]*\u201d|`[^`\n]*`')
QUOTE_LINE = re.compile(r"^\s*(?:>|[-*]?\s*(?:CLAIM|CITED|READING)\s*:)", re.I)
# Files the brief points the reviewer at: project paths, read up to POINTED_CAP bytes each.
POINTED_RE = re.compile(r"(?<![\w/:.-])(?!https?://)[A-Za-z0-9_.][A-Za-z0-9_./-]*\.(?:md|tex|txt|jsonl)\b")
CHARTER_RE = re.compile(r"^(?:\.agents/plugins/[^/]+/agents/|\.claude/agents/|\.codex/agents/)")
POINTED_MAX, POINTED_CAP = 8, 200_000


def _word(w: str) -> re.Pattern:
    return re.compile(r"(?<![A-Za-z-])" + re.escape(w) + r"(?![A-Za-z-])")


def passing_words(root: str) -> list[str]:
    try:
        with open(Path(root) / "project.toml", "rb") as f:
            v = tomllib.load(f).get("gates", {}).get("verdicts") or {}
    except (OSError, tomllib.TOMLDecodeError):
        v = {}
    words = {str(x).upper() for vals in v.values() for x in vals}
    return sorted(words or set(PASSING))


def leaks(text: str, words: list[str]) -> list[str]:
    pats = [(w, _word(w)) for w in words]
    fails = [_word(w) for w in FAILING]
    found = []
    for line in text.splitlines():
        if re.search(r"\bresult:\s*[A-Z-]+", line):
            continue
        if any(p.search(line) for p in fails):
            continue
        for w, p in pats:
            if p.search(line):
                found.append(w)
        found += MARKS.findall(line)
        if not QUOTE_LINE.match(line):
            found += [m.group(0).lower() for m in PHRASES.finditer(QUOTED.sub(" ", line))]
    return sorted(set(found))


def pointed_leaks(prompt: str, text: str, root: str, words: list[str]) -> list[str]:
    """Leaks in the files the brief points the reviewer at: "<path> (<what>)" each."""
    base = Path(root).resolve()
    briefs = set(_payload.brief_files(prompt, root))
    verdict = re.compile(r"^\W*(?i:verdict)\W*:\W*(?:" + "|".join(re.escape(w) for w in words)
                         + r")(?![A-Za-z-])", re.M)
    out, seen = [], set()
    for m in POINTED_RE.finditer(text):
        try:
            p = (base / m.group(0)).resolve()
        except (OSError, RuntimeError):
            continue
        if base not in p.parents or p in seen or p in briefs or not p.is_file():
            continue
        rel = p.relative_to(base).as_posix()
        if CHARTER_RE.match(rel):
            continue
        seen.add(p)
        if rel.startswith(".gates/"):
            out.append(f"{rel} (the review log)")
        else:
            try:
                with open(p, "rb") as fh:
                    body = fh.read(POINTED_CAP).decode("utf-8", "replace")
            except OSError:
                continue
            what = sorted(set(MARKS.findall(body))) + (["a passing Verdict: line"] if verdict.search(body) else [])
            if what:
                out.append(f"{rel} ({', '.join(what)})")
        if len(seen) == POINTED_MAX:
            break
    return out


def main(ev):
    if ev.action != "spawn" or ev.agent_type not in REVIEWERS:
        return
    if os.environ.get("BRIEF_LEAK_OK") == "1":
        return
    words = passing_words(ev.root)
    text = _payload.brief_text(ev.prompt, ev.root)
    hits = leaks(text, words) + pointed_leaks(ev.prompt, text, ev.root, words)
    if not hits:
        return
    _payload.nudge_once(
        ev, HOOK, f"{ev.agent_type}|{'|'.join(hits)}",
        f"This {ev.agent_type} brief tells the reviewer the claim's history: {', '.join(hits)}. "
        "A reviewer told that an earlier pass found the claim sound, or how confident the "
        "author is, judges toward it. Give the claim, the text and the evidence; on a "
        "re-review say what changed and where, not how it fared before (the gate-chain skill, "
        "'The brief'). A file the brief points the reviewer at counts as part of it: point "
        "at the text and the evidence, not at the review log, a handback or the author "
        "check. If the line is needed, for example a quoted evidence entry, re-issue "
        "the dispatch.",
    )


if __name__ == "__main__":
    _payload.run(main, HOOK)
