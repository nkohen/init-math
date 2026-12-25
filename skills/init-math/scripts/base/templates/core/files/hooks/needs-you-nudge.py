"""needs-you-nudge: at the end of a turn, catch a report that asks the owner for something but
has no numbered "Needs you" list, or whose list the owner cannot act on as written.

Event: Stop (the agent is about to end its turn).

Fires, once per distinct final message, when the turn's final message
  * asks the owner for something (phrases such as "your decision", "your approval", "needs
    your", "do you want", "should I", "would you like", "let me know", "please confirm",
    "shall I", "waiting on you") and has no "Needs you" heading (a Markdown heading or a bold
    line; "Needs your decision" counts), or
  * has the heading but no numbered item under it, or uses a bare label there ("option B",
    "(A)", "A or B") that the list never defines.
The bias is toward NOT firing: a missed nudge costs little, a false one costs a turn.

Delivery: at Stop the only way to reach the agent is to ask it to continue (exit 2 on
Claude; {"decision": "block"} on Codex), so the message asks it to restate the end of its
report as the list, or to stop again when nothing is asked. Inert on a turn that is itself
the continuation of a stop reminder, and in a dispatched agent's session.
Needs the final message (the payload's `last_assistant_message`, or the transcript); without
it, does nothing. Bypass: NEEDS_YOU_OK=1 or HOOKS_QUIET=1. Fails open, loudly.
See docs/discipline/owner-reports.md.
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

HOOK = "needs-you-nudge"
TAIL_BYTES = 4_000_000
ASK = re.compile(
    r"\b(?:your (?:yes|decision|approval|go-ahead|call|answer|choice|ok)\b"
    r"|needs? your\b|waiting on you\b|do you want\b|would you like\b|should I\b|shall I\b"
    r"|let me know\b|please confirm\b|can you confirm\b|which (?:do|would) you\b)", re.I)
HEADING = re.compile(r"^[ \t]*(?:#{1,6}[ \t]*|\*\*[ \t]*)Needs (?:you\b|your decision)", re.I | re.M)
NEXT_HEADING = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+\S|\*\*[^*\n]+\*\*[ \t]*$)", re.M)
NUMBERED = re.compile(r"^[ \t]*\d+[.)][ \t]+\S", re.M)
LABEL_RE = re.compile(r"\(([A-D])\)|\b[Oo]ption ([A-D])\b|\b([A-D]) or ([A-D])\b")


def _defined(text: str, letter: str) -> bool:
    return bool(re.search(
        rf"(?:\(\s*{letter}\s*\)|\b[Oo]ption {letter}|\b{letter})\s*(?::|—|–|=|-{{1,2}}\s|\bis\b|\bmeans\b)",
        text))


def needs_you_section(text: str) -> str | None:
    m = HEADING.search(text)
    if not m:
        return None
    rest = text[m.end():]
    first_nl = rest.find("\n")
    body = rest[first_nl + 1:] if first_nl >= 0 else ""
    nxt = NEXT_HEADING.search(body)
    return body[:nxt.start()] if nxt else body


def problems(final: str) -> list[str]:
    section = needs_you_section(final)
    if section is None:
        m = ASK.search(final)
        return [f'it asks the owner for something ("{m.group(0)}") but has no "Needs you" '
                "heading"] if m else []
    out = []
    if not NUMBERED.search(section):
        out.append('its "Needs you" heading has no numbered item under it')
    letters = set()
    for m in LABEL_RE.finditer(section):
        letters.update(g for g in m.groups() if g)
    out += [f"label {x} is used in the list but defined nowhere in it"
            for x in sorted(letters) if not _defined(section, x)]
    return out


def _is_owner(rec: dict) -> bool:
    if rec.get("isSidechain"):
        return False
    if rec.get("type") == "USER_INPUT":
        return bool(_payload.ag_user_text(rec.get("content")))
    if rec.get("type") == "user":
        c = (rec.get("message") or {}).get("content")
    elif isinstance(rec.get("payload"), dict) and rec["payload"].get("role") == "user":
        c = rec["payload"].get("content")
    else:
        return False
    if isinstance(c, str):
        return bool(c.strip()) and not c.lstrip().startswith("<")
    if isinstance(c, list):
        kinds = {b.get("type") for b in c if isinstance(b, dict)}
        return bool(kinds) and not kinds & {"tool_result", "function_call_output"}
    return False


def _assistant_text(rec: dict) -> str | None:
    if rec.get("isSidechain"):
        return None
    if rec.get("type") == "PLANNER_RESPONSE":
        t = _payload.ag_planner_text(rec)
        return t or None
    if rec.get("type") == "assistant":
        content = (rec.get("message") or {}).get("content")
    elif isinstance(rec.get("payload"), dict) and rec["payload"].get("role") == "assistant":
        content = rec["payload"].get("content")
    else:
        return None
    if isinstance(content, str):
        return content
    texts = [str(b.get("text") or "") for b in content or []
             if isinstance(b, dict) and b.get("type") in ("text", "output_text")]
    return "\n".join(texts) if texts else None


def final_from_transcript(path: str | None) -> str | None:
    if not path or not Path(path).is_file():
        return None
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    recs = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            recs.append(r)
    start = max((i for i, r in enumerate(recs) if _is_owner(r)), default=-1) + 1
    final = None
    for r in recs[start:]:
        t = _assistant_text(r)
        if t:
            final = t
    return final


def main(ev: _payload.Event) -> None:
    if ev.event != "Stop" or ev.agent_type:
        return
    raw = ev.raw
    if raw.get("stop_hook_active") or os.environ.get("NEEDS_YOU_OK") == "1":
        return
    final = (raw.get("last_assistant_message") or raw.get("last-assistant-message")
             or final_from_transcript(ev.transcript_path))
    if not final:
        return
    found = problems(str(final))
    if not found:
        return
    key = hashlib.sha256(str(final).encode("utf-8")).hexdigest()[:16]
    _payload.stop_continue(ev, HOOK, key, (
        "Your final message " + "; ".join(found) + ". End a report that waits on the owner "
        "with a numbered \"## Needs you\" list: one decision per item, each self-contained "
        "(what to do or decide, why it is the owner's, the options and what each changes, your "
        "recommendation, phrased as the action so a bare yes accepts it; the exact command or "
        "link for a manual step), every label defined. `bin/needs-you --report` prints the "
        "queued items in that form. Restate only the end of your report; if nothing is asked "
        "of the owner, stop again (bypass: NEEDS_YOU_OK=1). See docs/discipline/owner-reports.md."))


if __name__ == "__main__":
    _payload.run(main, HOOK)
