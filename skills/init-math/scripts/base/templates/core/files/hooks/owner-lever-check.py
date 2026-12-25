#!/usr/bin/env python3
"""owner-lever-check (PreToolUse, edit): before an edit that pulls a lever only the owner may
pull, check the owner's own messages in this session for the request.

Base levers:
  * an edit to notes/procedures.md (the owner's standing procedures);
  * a record of the owner's words: an `owner-decision:`, `owner-override:` or `approved-by:`
    line in a Markdown file.

Overlays can add domain-specific levers by emitting `hooks/_owner_levers_extra.py` exporting:
  - `LEVER_WORD: dict[str, str]` (optional extra lever words -> regex)
  - `levers(root, rel, added, after, removed) -> list[tuple[str, str, list[str], str]]`

Honest scope: reminder that the owner asked, not authentication.
Bypass: OWNER_LEVER_OK=1 or HOOKS_QUIET=1.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

try:
    import _owner_levers_extra as _extra  # type: ignore  # noqa: E402
except ImportError:
    _extra = None

HOOK = "owner-lever-check"
TAIL_BYTES = 4_000_000
WORDS_LINE = re.compile(r"^\s*(?:[-*]\s*)?`?(owner-decision|owner-override|approved-by)`?:\s*(.*)$", re.I)
QUOTED = re.compile(r"[\"“]([^\"”]{6,})[\"”]")
DATE = re.compile(r"^\(?\d{4}-\d{2}-\d{2}\)?[,:;]?\s*")
LEVER_WORD = {"procedure": r"\bprocedure"}
if _extra is not None and isinstance(getattr(_extra, "LEVER_WORD", None), dict):
    LEVER_WORD.update(_extra.LEVER_WORD)


def config(root: str) -> str:
    try:
        import tomllib
        with open(Path(root) / "project.toml", "rb") as f:
            cfg = tomllib.load(f)
        return str(cfg.get("project", {}).get("owner", "") or "the owner")
    except (ImportError, OSError, ValueError):
        return "the owner"


def _rel(root: str, path: str) -> str:
    p = Path(path)
    if not p.is_absolute():
        return p.as_posix()
    try:
        return p.resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return p.as_posix()


def _read(root: str, rel: str) -> str:
    try:
        return (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _edits_with_removed(ev: _payload.Event) -> list[tuple[str, list[str], list[str], str]]:
    ti = ev.raw.get("tool_input") or {}
    if not isinstance(ti, dict):
        return []
    out = []
    if ev.tool_name == "apply_patch":
        cur, added, removed = None, [], []
        for ln in ev.command.splitlines():
            m = re.match(r"^\*\*\* (?:Add|Update) File: (.+)$", ln)
            if m or ln.startswith("*** Delete File:") or ln.startswith("*** End Patch"):
                if cur:
                    out.append((cur, added, removed, "\n".join(added)))
                cur, added, removed = (_rel(ev.root, m.group(1).strip()) if m else None), [], []
            elif cur and ln.startswith("+"):
                added.append(ln[1:])
            elif cur and ln.startswith("-"):
                removed.append(ln[1:])
        if cur:
            out.append((cur, added, removed, "\n".join(added)))
        return [(p, a, rem, _read(ev.root, p) + "\n" + t) for p, a, rem, t in out]
    path = ti.get("file_path") or ti.get("path")
    if not path:
        return []
    rel = _rel(ev.root, str(path))
    before = _read(ev.root, rel)
    if "content" in ti:
        after = str(ti.get("content") or "")
        old = set(before.splitlines())
        new = set(after.splitlines())
        return [(rel, [ln for ln in after.splitlines() if ln not in old],
                 [ln for ln in before.splitlines() if ln not in new], after)]
    pairs = ti.get("edits") if isinstance(ti.get("edits"), list) else [ti]
    added, removed, after = [], [], before
    for e in pairs:
        if not isinstance(e, dict):
            continue
        old_s, new_s = str(e.get("old_string") or ""), str(e.get("new_string") or "")
        old = set(old_s.splitlines())
        new = set(new_s.splitlines())
        added += [ln for ln in new_s.splitlines() if ln not in old]
        removed += [ln for ln in old_s.splitlines() if ln not in new]
        after = after.replace(old_s, new_s, 1) if old_s else after + new_s
    return [(rel, added, removed, after)]


def edits(ev: _payload.Event) -> list[tuple[str, list[str], str]]:
    return [(rel, added, after) for rel, added, _, after in _edits_with_removed(ev)]


def levers(root: str, rel: str, added: list[str], after: str,
           removed: list[str] | None = None) -> list[tuple[str, str, list[str], str]]:
    out: list[tuple[str, str, list[str], str]] = []
    if rel == "notes/procedures.md":
        changed = added or [ln for ln in (removed or []) if ln.strip()]
        if changed:
            out.append(("edits the standing procedures", "procedure", ["procedures.md", "procedure"],
                        changed[0].strip()))
    if _extra is not None and hasattr(_extra, "levers"):
        out.extend(_extra.levers(root, rel, added, after, removed) or [])
    return out


def words_lines(added: list[str]) -> list[tuple[str, str]]:
    out = []
    for ln in added:
        m = WORDS_LINE.match(ln)
        if not m:
            continue
        rest = m.group(2).strip()
        q = QUOTED.findall(rest)
        words = " ".join(q) if q else DATE.sub("", rest)
        out.append((m.group(1).lower(), words))
    return out


def _tail(path: str) -> list[dict]:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def _injected(text: str) -> bool:
    s = text.lstrip()
    return not s or s.startswith("<") or s.startswith("# AGENTS.md instructions")


def owner_messages(path: str | None) -> list[str] | None:
    if not path or not Path(path).is_file():
        return None
    try:
        recs = _tail(path)
    except OSError:
        return None
    out = []
    for r in recs:
        if r.get("type") == "user" and not r.get("isSidechain") and not r.get("isMeta") \
                and not r.get("isCompactSummary"):
            c = (r.get("message") or {}).get("content")
            if isinstance(c, str):
                texts = [c]
            elif isinstance(c, list):
                texts = [str(b.get("text") or "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
            else:
                texts = []
            texts = [t for t in texts if not _injected(t)]
            if texts:
                out.append("\n".join(texts))
        elif r.get("type") == "USER_INPUT":
            t = _payload.ag_user_text(r.get("content"))
            if t:
                out.append(t)
        elif r.get("type") == "response_item":
            p = r.get("payload") or {}
            if p.get("type") == "message" and p.get("role") == "user":
                texts = [str(b.get("text") or "") for b in p.get("content") or []
                         if isinstance(b, dict) and b.get("type") in ("input_text", "text")]
                texts = [t for t in texts if not _injected(t)]
                if texts:
                    out.append("\n".join(texts))
    return out


def norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w@]+", " ", text.lower()).split())


_NEGATED = re.compile(r"\b(?:do not|don't|don t|never|stop|cancel|avoid|skip)\s+(?:\w+\s+){0,3}$", re.I)


def _unnegated_match(text: str, rx: re.Pattern[str]) -> bool:
    for m in rx.finditer(text):
        clause = max(text.rfind("\n", 0, m.start()), text.rfind(";", 0, m.start()), text.rfind(".", 0, m.start())) + 1
        if not _NEGATED.search(text[clause:m.start()]):
            return True
    return False


def asked(msgs: list[str], word: str, ids: list[str]) -> bool:
    flat = [norm(m) for m in msgs]
    for i in ids:
        ni = norm(i)
        if not ni:
            continue
        irx = re.compile(rf"(?<!\w){re.escape(ni)}(?!\w)")
        if any(_unnegated_match(f, irx) for f in flat):
            return True
    pat = LEVER_WORD.get(word)
    if not pat:
        return False
    rx = re.compile(pat, re.I)
    return any(_unnegated_match(m, rx) for m in msgs[-3:])


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse" or ev.action != "edit":
        return
    if os.environ.get("OWNER_LEVER_OK") == "1":
        return
    owner = config(ev.root)
    found = []
    msgs = None if ev.agent_type else owner_messages(ev.transcript_path)
    for rel, added, removed, after in _edits_with_removed(ev):
        pulled = levers(ev.root, rel, added, after, removed)
        quoted = words_lines(added) if rel.endswith(".md") else []
        if not pulled and not quoted:
            continue
        if ev.agent_type:
            what = "; ".join(p[0] for p in pulled) or f"records {owner}'s words"
            found.append((f"{rel}|agent|{what}",
                          f"{rel}: this edit {what}, which only {owner} may do, and it comes from a "
                          f"dispatched agent ({ev.agent_type}). Report it to the coordinator instead."))
            continue
        if msgs is None:
            continue
        for what, word, ids, line in pulled:
            if not asked(msgs, word, ids):
                found.append((f"{rel}|{line}",
                              f"{rel}: this edit {what} (`{line[:80]}`), a lever only {owner} may "
                              f"pull, and none of {owner}'s messages in this session asks for it. "
                              f"Propose it to {owner} and wait for the answer."))
        text = "\n".join(norm(m) for m in msgs)
        for key, words in quoted:
            w = norm(words)
            if len(w.split()) >= 3 and w not in text:
                found.append((f"{rel}|{key}|{w[:80]}",
                              f"{rel}: the `{key}:` line records {owner}'s words as \"{words[:100]}\", "
                              f"and no message from {owner} in this session says that."))
    if not found:
        return
    key = "\n".join([ev.session_id, *sorted(k for k, _ in found)])
    _payload.nudge_once(ev, HOOK, key, "\n".join(m for _, m in found)
                        + " (Bypass for the owner: OWNER_LEVER_OK=1.)")


if __name__ == "__main__":
    _payload.run(main, HOOK)
