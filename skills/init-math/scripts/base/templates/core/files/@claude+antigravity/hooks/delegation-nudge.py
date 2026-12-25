"""delegation-nudge: say once per turn when the coordinator itself has drafted a long text.

Event: PostToolUse, action `edit` (main session only).

The coordinator's context is the project's most expensive: every line it drafts itself
(a note, a wiki page, a section of a write-up) is paid for again at each later turn, and a
worker would have drafted it from a brief at a fraction of the cost. So the hook tallies,
per turn, the lines the main session writes to drafted content: Markdown and source files
under wiki/, writeups/ and work/ (a Write counts its content, an Edit its new text). The
records it keeps are not counted: index files, wiki/log.md, a work folder's README.md (its
RESUME HERE) and anything under scratch/ (briefs). The first time the tally passes LIMIT
lines it says, once per turn, that drafting, ingesting and rewriting go to a worker, unless
this is a batch of reviewer minors or a record fix. A PostToolUse hook cannot refuse (the
edit has run); exit 2 shows the message to the model.

Turn: the payload's prompt id (the owner's message the turn answers); without one, the last
owner message in the transcript; without a transcript, the tally restarts after IDLE_S
seconds with no counted write. Bypass: DELEGATION_OK=1, HOOKS_QUIET=1.
See docs/discipline/coordination.md.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "delegation-nudge"
LIMIT = 80
IDLE_S = 600
TAIL_BYTES = 400_000
_SCOPE = re.compile(r"^(?:wiki|writeups|work)/.+\.(?:md|tex)$")
_RECORD = re.compile(r"(?:^|/)_index\.md$|^wiki/log\.md$|^work/[^/]+/README\.md$|(?:^|/)scratch/")


def counted_lines(ev) -> int:
    ti = ev.raw.get("tool_input") or {}
    if not isinstance(ti, dict):
        return 0
    if ev.tool_name in ("Write", "write_file"):
        text = ti.get("content")
    elif ev.tool_name == "MultiEdit" or (ev.tool_name == "edit_file" and isinstance(ti.get("edits"), list)):
        text = "\n".join(str(e.get("new_string") or "") for e in ti.get("edits") or []
                         if isinstance(e, dict))
    else:
        text = ti.get("new_string")
    return len(str(text).splitlines()) if text else 0


def in_scope(root: str, path: str) -> bool:
    try:
        rel = Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return False
    return bool(_SCOPE.match(rel)) and not _RECORD.search(rel)


def _human(obj: dict) -> bool:
    if obj.get("type") == "USER_INPUT":
        return bool(str(obj.get("content") or "").strip())
    if obj.get("isSidechain") or obj.get("type") != "user":
        return False
    c = (obj.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return False
        c = "\n".join(str(b.get("text", "")) for b in c if isinstance(b, dict) and b.get("type") == "text")
    return isinstance(c, str) and bool(c.strip()) and not c.lstrip().startswith("<")


def turn_key(ev) -> str | None:
    pid = str(ev.raw.get("prompt_id") or "")
    if pid:
        return pid
    p = Path(ev.transcript_path or "")
    if not ev.transcript_path or not p.is_file():
        return None
    with open(p, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and _human(obj):
            if obj.get("type") == "USER_INPUT":
                return f"ag:{obj.get('step_index', obj.get('created_at', ''))}"
            return str(obj.get("uuid") or obj.get("timestamp") or "")
    return None


def main(ev):
    if os.environ.get("DELEGATION_OK") == "1" or os.environ.get("HOOKS_QUIET") == "1":
        return
    if ev.action != "edit" or not ev.paths or ev.agent_type or ev.raw.get("agent_id"):
        return
    n = counted_lines(ev)
    if not n or not in_scope(ev.root, ev.paths[0]):
        return
    f = _payload.state_dir(ev.root) / "delegation-nudge.json"
    try:
        st = json.loads(f.read_text())
    except (OSError, ValueError):
        st = {}
    now = time.time()
    key = turn_key(ev)
    fresh = st.get("turn") != key if key is not None else \
        (st.get("turn") is not None or now - float(st.get("last", 0)) > IDLE_S)
    if fresh:
        st = {"turn": key, "total": 0, "fired": False}
    st["total"] = int(st.get("total", 0)) + n
    st["last"] = now
    fire = st["total"] > LIMIT and not st.get("fired")
    if fire:
        st["fired"] = True
    f.write_text(json.dumps(st))
    if fire:
        _payload.log(ev.root, "nudges", {"hook": HOOK, "key": f"{key}|{st['total']}"})
        _payload.post_nudge(
            ev, HOOK,
            f"[{HOOK}] You have written {st['total']} lines of drafted text yourself this turn "
            f"(over {LIMIT}). Drafting, ingesting and rewriting go to a worker with a brief; "
            "your own writes are records, briefs and batches of reviewer minors. Dispatch the "
            "rest of this text, unless it is one of those. (The edit ran; this fires once per "
            "turn. Bypass: DELEGATION_OK=1. See docs/discipline/coordination.md.)")


if __name__ == "__main__":
    _payload.run(main, HOOK)
