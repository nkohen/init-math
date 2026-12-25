"""antigravity-drain: deliver queued PostToolUse nudges before the next model call.

Event: PreInvocation (Antigravity only).

Antigravity's PostToolUse hooks cannot surface stderr or exit-2 messages to the model
(their stdout accepts only `{}` or `overwriteResult`). So PostToolUse nudges append to
logs/state/pending/<conversationId>.jsonl via _payload.post_nudge(), and this hook
atomically drains that queue on the next PreInvocation via injectSteps.systemMessage.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "antigravity-drain"


def drain_pending(root: str, cid: str) -> list[str]:
    if not cid:
        return []
    pending_dir = _payload.state_dir(root) / "pending"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in cid)
    p = pending_dir / f"{safe}.jsonl"
    if not p.is_file():
        return []
    tmp = pending_dir / f"{safe}.draining.{os.getpid()}"
    try:
        p.replace(tmp)
    except OSError:
        return []
    msgs: list[str] = []
    try:
        for line in tmp.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                hook = str(rec.get("hook") or "")
                msg = str(rec.get("message") or "")
                if msg:
                    msgs.append(f"[{hook}] {msg}" if hook and not msg.startswith(f"[{hook}]") else msg)
            except ValueError:
                continue
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return msgs


def main(ev: _payload.Event) -> None:
    if ev.harness != "antigravity":
        return
    msgs = drain_pending(ev.root, ev.session_id)
    if msgs:
        print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(msgs)}}]}))
        sys.exit(0)
    _payload.allow()


if __name__ == "__main__":
    _payload.run(main, HOOK)
