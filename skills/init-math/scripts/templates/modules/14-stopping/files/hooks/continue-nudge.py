"""continue-nudge: when the owner's last message said to continue or to finish, ask once for more work.

Event: Stop (the agent is about to end its turn).

If the owner's most recent message is only a continue signal ("continue", "keep going",
"carry on", ...), ending the turn at an incremental checkpoint is the classic early stop.
The same holds for a standing mandate in that message: "complete X", "finish X", "stop only
at a theorem or an obstruction", "don't stop until ...". Such a directive holds until X is
done or an obstruction is named, not until the first pass. This hook asks the agent, once
per such message, to keep going if a concrete next step exists. If the agent is done, or
really is at a genuine block, fork or worked-through deep core, it says so in a line and
stops again; the hook does not fire twice for the same message. It reads only the last
message: a mandate given earlier in the session is the agent's to keep.
See docs/discipline/stopping.md.

Needs the session transcript: with no transcript path, or an unreadable one, it does
nothing. Owner switch: CONTINUE_NUDGE_OFF=1 in the environment.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "continue-nudge"
MAX_LEN = 150
TAIL_BYTES = 2_000_000  # only the end of a long transcript matters

_CONTINUE_RE = re.compile(
    r"^\s*(?:ok(?:ay)?[,.!]?\s+)?(?:please\s+)?(?:let'?s\s+)?"
    r"(?:continue|keep\s+(?:going|it\s+going|at\s+it)|carry\s+on|go\s+on|proceed|resume)\b",
    re.I,
)

# A standing mandate, anywhere in the message: an imperative "complete/finish ..." at the
# start of a sentence (optionally after "please", "now", "can you", ...), or a phrase that
# sets the stopping point ("stop only at", "don't stop until", "keep going until",
# "see it through"). Questions about completion ("is it complete?", "did you finish?") and
# past or descriptive uses ("I finished", "the proof is complete") do not match.
_MANDATE_RE = re.compile(
    r"(?:^|[.!?;:\n]\s*|\band\s+|\bthen\s+)"
    r"(?:(?:ok(?:ay)?|now|so|please|then|right|go\s+ahead\s+and|"
    r"(?:can|could|would|will)\s+you(?:\s+please)?)[,]?\s+)*"
    r"(?:complete|finish)\s+(?!up\s+(?:for|with)\b)(?:off\s+|up\s+)?"
    r"(?:(?:the|this|that|these|those|it|all|every|each|your|our|my|what)\b|(?-i:[A-Z0-9]))"
    r"|\bstop\s+only\s+(?:at|when|if|once|after)\b"
    r"|\bonly\s+stop\s+(?:at|when|if|once|after)\b"
    r"|\b(?:do\s+not|don'?t|never)\s+stop\s+(?:until|before|unless|short|at\s+(?:the\s+)?first)\b"
    r"|\bkeep\s+(?:going|working|at\s+it|pushing)\s+until\b"
    r"|\b(?:carry|see)\s+(?:it|this|that|them|the\s+\w+)\s+through\b",
    re.I,
)

MANDATE_MESSAGE = (
    "The owner's last message gave a standing mandate (complete or finish something, or stop "
    "only at a stated point). It holds until that target is done to the extent asked or you "
    "reach an obstruction you can name (an input you lack, a fork only the owner can decide, "
    "a hard step reduced to an explicit hypothesis whose cheap bricks are exhausted); a first "
    "pass, a reviewed lemma or a checkpoint is not the end. If neither has happened, keep "
    "working now. If one has, add one line saying which, leaving your report above as it is; "
    "this fires once per message. See docs/discipline/stopping.md."
)

MESSAGE = (
    "The owner's last message was a bare continue signal. If a next step is concretely "
    "specified and nothing genuinely blocks it, do it now and report progress inline. Stop "
    "only at a genuine block (an input you lack), a fork only the owner can decide, or a hard "
    "core you have already broken into bricks and attempted the cheapest of. Never end on an "
    "offer like 'is this a reasonable checkpoint?'. If you are at such a boundary, name it in "
    "one line and stop again; this fires once per message. See docs/discipline/stopping.md."
)


def _text_of(content) -> str | None:
    """Plain text of a user message's content, or None if it is a tool result carrier."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind in ("tool_result", "function_call_output"):
                return None
            if kind in ("text", "input_text") and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return None


def _user_message(obj: dict) -> tuple[str, str] | None:
    """(key, text) if this transcript line is a message typed by the human, else None.

    Tolerates the two common layouts: {"type": "user", "message": {...}} and
    {"type": "response_item", "payload": {"type": "message", "role": "user", ...}}."""
    if obj.get("isSidechain"):
        return None
    if obj.get("type") == "USER_INPUT":
        text = _payload.ag_user_text(obj.get("content"))
        if not text:
            return None
        key = str(obj.get("created_at") or obj.get("step_index") or "") + "\n" + text[:200]
        return key, text
    msg = None
    if obj.get("type") == "user" and isinstance(obj.get("message"), dict):
        msg = obj["message"]
    elif isinstance(obj.get("payload"), dict) and obj["payload"].get("role") == "user":
        msg = obj["payload"]
    elif obj.get("role") == "user":
        msg = obj
    if not msg or msg.get("role") != "user":
        return None
    text = _text_of(msg.get("content"))
    if text is None:
        return None
    text = text.strip()
    # Harness-injected context (system reminders, environment blocks, notifications).
    if not text or text.startswith("<") or text.startswith("[system") or "<command-name>" in text:
        return None
    key = str(obj.get("timestamp") or obj.get("uuid") or "") + "\n" + text[:200]
    return key, text


def last_user_message(path: str) -> tuple[str, str] | None:
    p = Path(path)
    if not p.is_file():
        return None
    with open(p, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    for line in reversed(lines):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            hit = _user_message(obj)
            if hit:
                return hit
    return None


def main(ev: _payload.Event) -> None:
    if os.environ.get("CONTINUE_NUDGE_OFF") == "1":
        return
    if ev.raw.get("stop_hook_active"):
        return  # already continuing because of a Stop hook
    hit = last_user_message(ev.transcript_path) if ev.transcript_path else None
    if not hit:
        raw_prompt = str(ev.raw.get("prompt") or "").strip()
        text = _payload.ag_user_text(raw_prompt) if raw_prompt else None
        if not text:
            return
        hit = (f"prompt:{ev.session_id}\n{text[:200]}", text)
    key, text = hit
    if is_mandate(text):
        _payload.stop_continue(ev, HOOK, key, MANDATE_MESSAGE)
    elif len(text) <= MAX_LEN and _CONTINUE_RE.match(text):
        _payload.stop_continue(ev, HOOK, key, MESSAGE)


def is_mandate(text: str) -> bool:
    """True if the owner's message gives a standing mandate (see _MANDATE_RE)."""
    return bool(_MANDATE_RE.search(text))


if __name__ == "__main__":
    _payload.run(main, HOOK)
