"""dispatch-record: write each live dispatch of the main session to a state file.

Events: PreToolUse and PostToolUse, action `spawn`; SubagentStop.

A background agent can be lost to a usage limit, an outage or a closed session, and after a
summary the coordinator no longer remembers what it sent. So every dispatch the main session
makes is written to logs/state/dispatches-live.jsonl (hooks/_dispatch_state.py): a `sent` row
(its description, type, whether it runs in the background, the brief files the prompt
names), before a foreground agent runs or once a background one has started (with its agent
id); then `returned` when a foreground agent returns and `finished` when a subagent stops. The
session-start context (hooks/coordinator-context.py --dispatch), the per-message check
(--prompt) and bin/status read it back: an open dispatch whose agent is not running was lost.

Records only, never refuses. A dispatch made by a subagent (its payload carries agent_id) is
not the coordinator's and is skipped; SubagentStop rows are written for every agent, since a
`finished` row closes only the dispatch that launched that agent. Codex hides the brief and
has no background agents in the same sense, so this is registered on Claude Code and
Antigravity (`@claude+antigravity/`).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dispatch_state as ds  # noqa: E402
import _payload  # noqa: E402

HOOK = "dispatch-record"
_AGENT_ID = re.compile(r"(?:agent|conversation)[_ ]?id[\"'\\]*\s*[:=]\s*[\"'\\]*([A-Za-z0-9_-]{6,})", re.I)


def dispatch_id(ev) -> str:
    tid = str(ev.raw.get("tool_use_id") or "")
    if tid:
        return tid
    ti = ev.raw.get("tool_input") or {}
    return "h" + hashlib.sha256(json.dumps(ti, sort_keys=True).encode()).hexdigest()[:16]


def background(ev) -> bool:
    ti = ev.raw.get("tool_input") or {}
    return (
        (isinstance(ti, dict) and ti.get("run_in_background") is True)
        or ev.tool_name == "invoke_subagent"
        or (ev.tool_name == "swarm" and ev.action == "spawn")
    )


def mentions(prompt: str) -> list[str]:
    return sorted({Path(m).name for m in _payload._PATHISH.findall(prompt)})[:40]


def sent_row(ev, did: str) -> dict:
    ti = ev.raw.get("tool_input") or {}
    briefs = []
    for b in _payload.brief_files(ev.prompt, ev.root):
        try:
            briefs.append(b.resolve().relative_to(Path(ev.root).resolve()).as_posix())
        except ValueError:
            briefs.append(str(b))
    return {"ev": "sent", "id": did, "session": ev.session_id,
            "desc": str(ti.get("description") or "")[:200], "type": ev.agent_type,
            "bg": background(ev), "briefs": briefs, "mentions": mentions(ev.prompt)}


def main(ev):
    if ev.event == "SubagentStop":
        aid = str(ev.raw.get("agent_id") or "")
        if aid:
            ds.record(ev.root, {"ev": "finished", "agent": aid, "session": ev.session_id})
        return
    if ev.action != "spawn" or ev.raw.get("agent_id"):
        return
    did = dispatch_id(ev)
    if ev.event == "PreToolUse":
        # A foreground dispatch is written before it runs, since its PostToolUse comes only
        # when it returns. A background one is written at PostToolUse, once it has started:
        # another PreToolUse hook may still refuse the call.
        if not background(ev):
            ds.record(ev.root, sent_row(ev, did))
        ds.note_session(ev.root, ev.session_id)
    elif ev.event == "PostToolUse":
        if background(ev):
            m = _AGENT_ID.search(json.dumps(ev.raw.get("tool_response") or ""))
            ds.record(ev.root, dict(sent_row(ev, did), agent=m.group(1) if m else ""))
        else:
            ds.record(ev.root, {"ev": "returned", "id": did})


if __name__ == "__main__":
    _payload.run(main, HOOK)
