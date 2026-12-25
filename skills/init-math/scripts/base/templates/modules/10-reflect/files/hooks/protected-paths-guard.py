#!/usr/bin/env python3
"""protected-paths-guard (PreToolUse, edit + shell): tamper-evident guard over Hard-ASK
protected paths on EVERY agent edit — not only during "AUTO passes".

Protected paths are a code constant (project.toml [reflect] extra_protected_paths may ADD
paths, never remove them):
  - AGENTS.md, CLAUDE.md, COORDINATOR.md
  - .claude/settings.json, .claude/settings.local.json
  - .codex/config.toml, .codex/hooks.json, .agents/hooks.json
  - project.toml, notes/procedures.md, notes/reflect-autonomy-heuristics.md
  - .claude/agents/, .codex/agents/, .agents/plugins/
  - .githooks/, bin/, hooks/ (including new hooks/selftest/test_*.py files)

Behaviour:
  - Dispatched agents/workers (ev.agent_type set): hard-refused (block).
  - Main session: requires an unnegated message in the last 5 owner messages naming the
    exact relative path (or root-level filename like AGENTS.md / project.toml). Bare words
    like "journal", "status", "heuristic", or "procedure" do NOT unlock protected paths.
    Every allowed protected edit (owner-approved or bypass) is logged to
    logs/protected-edits.jsonl.
  - Parses direct edit tool paths AND shell write targets (redirects, tee, sed -i,
    cp/mv [both src & dst]/install, git apply, git checkout --, bin/replace, python3 -c),
    starting from ev.cwd and tracking `cd <dir> &&`.

Honest scope: this is a tamper-evident reminder, NOT a sandbox.
Bypass for the owner: PROTECTED_PATHS_OK=1 (or HOOKS_QUIET=1).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "protected-paths-guard"
TAIL_BYTES = 4_000_000

PROTECTED_EXACT = frozenset({
    "AGENTS.md",
    "CLAUDE.md",
    "COORDINATOR.md",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".codex/config.toml",
    ".codex/hooks.json",
    ".agents/hooks.json",
    "project.toml",
    "notes/procedures.md",
    "notes/reflect-autonomy-heuristics.md",
})

PROTECTED_PREFIXES = (
    ".claude/agents/",
    ".codex/agents/",
    ".agents/plugins/",
    ".githooks/",
    "bin/",
    "hooks/",
)

_APPROVAL_WINDOW = 5
_NEGATED_RE = re.compile(
    r"\b(?:do not|don't|don t|never|stop|cancel|avoid|skip)\s+(?:\w+\s+){0,3}$",
    re.I,
)
_PY_WRITE_RE = re.compile(
    r"\b(?:write_text|write_bytes|unlink|rename|replace|writelines|shutil\.copy|"
    r"shutil\.move|os\.remove|os\.replace)\b|open\s*\([^)]*[\"'](?:w|a|x|r\+|w\+|a\+|wb|ab)",
)
_CHAIN_SPLIT_RE = re.compile(r"(&&|\|\||;|\n)")


def extra_protected(root: str) -> tuple[set[str], tuple[str, ...]]:
    """Additive-only extra protected paths from project.toml [reflect] extra_protected_paths."""
    exact: set[str] = set()
    prefixes: list[str] = []
    cfg: dict = {}
    try:
        import tomllib
        with open(Path(root) / "project.toml", "rb") as f:
            cfg = tomllib.load(f)
    except (ImportError, OSError, ValueError):
        return exact, tuple(prefixes)
    raw = cfg.get("reflect", {}).get("extra_protected_paths")
    if isinstance(raw, list):
        for item in raw:
            p = str(item or "").strip()
            while p.startswith("./"):
                p = p[2:]
            if not p:
                continue
            if p.endswith("/"):
                prefixes.append(p)
            else:
                exact.add(p)
    return exact, tuple(prefixes)


def _norm_rel(root: str, path: str, cwd: Path | None = None) -> str:
    if not path:
        return ""
    p = Path(path.strip().strip("'\""))
    base = cwd if cwd is not None else Path(root)
    if not p.is_absolute():
        p = base / p
    try:
        return p.resolve(strict=False).relative_to(Path(root).resolve(strict=False)).as_posix()
    except (ValueError, OSError):
        s = path.replace("\\", "/")
        while s.startswith("./"):
            s = s[2:]
        return s


def is_protected(rel: str, root: str, *, is_new_file: bool = False) -> bool:
    """True if `rel` is a Hard-ASK protected path (including new hooks/selftest/test_*.py)."""
    del is_new_file
    r = rel.replace("\\", "/")
    while r.startswith("./"):
        r = r[2:]
    if not r:
        return False
    if r in PROTECTED_EXACT:
        return True
    if any(r.startswith(pfx) for pfx in PROTECTED_PREFIXES):
        return True
    ex_exact, ex_prefixes = extra_protected(root)
    return r in ex_exact or any(r.startswith(pfx) for pfx in ex_prefixes)


def _edit_targets(ev: _payload.Event) -> list[tuple[str, bool]]:
    """Return [(relpath, is_new_file)] for edit tool calls."""
    ti = ev.raw.get("tool_input") or {}
    if not isinstance(ti, dict):
        return []
    out: list[tuple[str, bool]] = []
    if ev.tool_name == "apply_patch":
        for ln in ev.command.splitlines():
            m_add = re.match(r"^\*\*\* Add File:\s*(.+)$", ln)
            m_mod = re.match(r"^\*\*\* (?:Update|Delete) File:\s*(.+)$", ln)
            if m_add:
                out.append((_norm_rel(ev.root, m_add.group(1)), True))
            elif m_mod:
                out.append((_norm_rel(ev.root, m_mod.group(1)), False))
        return out
    path = ti.get("file_path") or ti.get("path")
    if path:
        rel = _norm_rel(ev.root, str(path))
        is_new = ("content" in ti) and not (Path(ev.root) / rel).exists()
        out.append((rel, is_new))
    if ev.paths:
        for p in ev.paths:
            rel = _norm_rel(ev.root, str(p))
            if rel and all(existing != rel for existing, _ in out):
                out.append((rel, not (Path(ev.root) / rel).exists()))
    return out


def _strip_quotes(tok: str) -> str:
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
        return tok[1:-1]
    return tok


def _shell_write_targets(ev: _payload.Event) -> list[str]:
    """Best-effort parsed shell write target extraction, tracking `cd <dir> &&`."""
    cmd = ev.command or ""
    if not cmd.strip():
        return []
    # Strip heredoc bodies so prose inside commit messages or docs is not misread as commands.
    cmd_lines = cmd.splitlines()
    filtered_lines: list[str] = []
    heredoc_end: str | None = None
    for line in cmd_lines:
        if heredoc_end is not None:
            if line.strip() == heredoc_end:
                heredoc_end = None
            continue
        m_hd = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line)
        filtered_lines.append(line)
        if m_hd:
            heredoc_end = m_hd.group(1)
    cleaned = "\n".join(filtered_lines)

    root_path = Path(ev.root).resolve(strict=False)
    cwd = Path(ev.cwd).resolve(strict=False) if ev.cwd else root_path
    targets: list[str] = []

    def _add(raw_target: str) -> None:
        t = _strip_quotes(raw_target)
        if not t or t.startswith("-") or t in ("/dev/null", "/dev/stdout", "/dev/stderr"):
            return
        targets.append(_norm_rel(ev.root, t, cwd))

    segments = _CHAIN_SPLIT_RE.split(cleaned)
    for seg in segments:
        seg = seg.strip()
        if not seg or seg in ("&&", "||", ";"):
            continue
        # Detect shell redirections: >, >>, 1>, 2> (skip >&2)
        for m in re.finditer(r"(?<![0-9&])(?:[12]?>>?|&>)\s*([^\s;|&]+)", seg):
            dest = m.group(1)
            if not dest.startswith("&"):
                _add(dest)
        # Split pipelines inside the segment.
        for part in seg.split("|"):
            part = part.strip()
            if not part:
                continue
            try:
                toks = shlex.split(part, posix=True)
            except ValueError:
                toks = part.split()
            if not toks:
                continue
            # Drop leading VAR=val assignments.
            while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
                toks = toks[1:]
            if not toks:
                continue
            prog = os.path.basename(toks[0])
            args = toks[1:]
            if prog == "cd" and args:
                dest = Path(args[0])
                cwd = dest if dest.is_absolute() else (cwd / dest)
                continue
            if prog == "tee":
                for a in args:
                    if not a.startswith("-"):
                        _add(a)
            elif prog == "sed" and any(a == "-i" or a.startswith("-i") or a == "--in-place" for a in args):
                pos = [a for a in args if not a.startswith("-")]
                # Skip the expression arg if no -e/-f was given.
                has_expr = any(a in ("-e", "-f") or a.startswith("-e") for a in args)
                file_args = pos if has_expr else pos[1:]
                for a in file_args:
                    _add(a)
            elif prog == "mv":
                pos = [a for a in args if not a.startswith("-")]
                for a in pos:
                    _add(a)
            elif prog in ("cp", "install"):
                pos = [a for a in args if not a.startswith("-")]
                if len(pos) >= 2:
                    _add(pos[-1])
            elif prog == "rm":
                for a in args:
                    if not a.startswith("-"):
                        _add(a)
            elif prog == "replace" or toks[0].endswith("bin/replace"):
                pos = [a for a in args if not a.startswith("-")]
                if pos:
                    _add(pos[0])
            elif prog == "git" and args:
                sub = args[0]
                if sub == "checkout" and "--" in args:
                    for a in args[args.index("--") + 1:]:
                        _add(a)
                elif sub == "restore":
                    pos = [a for a in args[1:] if not a.startswith("-") and a != "--"]
                    for a in pos:
                        _add(a)
                elif sub == "apply":
                    targets.append(".githooks/.git-apply-flag")
            elif prog in ("python", "python3") and "-c" in args:
                idx = args.index("-c")
                code = args[idx + 1] if idx + 1 < len(args) else ""
                if _PY_WRITE_RE.search(code):
                    ex_exact, ex_prefixes = extra_protected(ev.root)
                    for cand in sorted(PROTECTED_EXACT | ex_exact):
                        if cand in code or os.path.basename(cand) in code:
                            targets.append(cand)
                    for pfx in PROTECTED_PREFIXES + ex_prefixes:
                        if pfx in code:
                            targets.append(pfx + "<python>")
    return targets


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


def _owner_messages(path: str | None) -> list[str] | None:
    if not path or not Path(path).is_file():
        return None
    try:
        recs = _tail(path)
    except OSError:
        return None
    out = []
    for r in recs:
        if (r.get("type") == "user" and not r.get("isSidechain")
                and not r.get("isMeta") and not r.get("isCompactSummary")):
            c = (r.get("message") or {}).get("content")
            if isinstance(c, str):
                texts = [c]
            elif isinstance(c, list):
                texts = [str(b.get("text") or "") for b in c
                         if isinstance(b, dict) and b.get("type") == "text"]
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


def _unnegated_match(text: str, rx: re.Pattern[str]) -> bool:
    for m in rx.finditer(text):
        clause = max(text.rfind("\n", 0, m.start()), text.rfind(";", 0, m.start()),
                     text.rfind(".", 0, m.start())) + 1
        if not _NEGATED_RE.search(text[clause:m.start()]):
            return True
    return False


def _owner_approved(msgs: list[str], rels: list[str]) -> bool:
    """Every targeted protected path must be explicitly named (relative path, or root-level
    exact filename) in an unnegated message among the last `_APPROVAL_WINDOW` owner messages.
    Generic prose words ("journal", "status", "heuristic", "procedure") never unlock paths."""
    recent = msgs[-_APPROVAL_WINDOW:]
    if not recent:
        return False
    for rel in rels:
        if rel.startswith("git apply"):
            return False
        pat_rel = re.compile(rf"(?<!\w){re.escape(rel)}(?!\w)", re.I)
        if not any(_unnegated_match(m, pat_rel) for m in recent):
            return False
    return True


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse" or ev.action not in ("edit", "shell"):
        return
    hits: list[str] = []
    if ev.action == "edit":
        for rel, is_new in _edit_targets(ev):
            if is_protected(rel, ev.root, is_new_file=is_new):
                hits.append(rel)
    else:
        for rel in _shell_write_targets(ev):
            if rel == ".githooks/.git-apply-flag":
                hits.append("git apply (may modify protected paths)")
            elif is_protected(rel, ev.root, is_new_file=False):
                hits.append(rel)

    if not hits:
        return
    hits = sorted(set(hits))
    if os.environ.get("PROTECTED_PATHS_OK") == "1":
        _payload.log(ev.root, "protected-edits", {
            "paths": hits, "reason": "bypass", "action": ev.action, "agent": ev.agent_type,
        })
        return
    if ev.agent_type:
        _payload.block(
            f"[{HOOK}] Refused: dispatched agent ({ev.agent_type}) may not modify protected "
            f"path(s): {', '.join(hits)}. Report the proposed change to the coordinator instead. "
            "(Tamper-evident reminder, not a sandbox.)"
        )
    msgs = _owner_messages(ev.transcript_path)
    if msgs is not None and _owner_approved(msgs, hits):
        _payload.log(ev.root, "protected-edits", {
            "paths": hits, "reason": "owner-approved", "action": ev.action,
        })
        return
    reason_src = (
        "no session transcript available to verify owner approval"
        if msgs is None
        else f"last {_APPROVAL_WINDOW} owner messages do not explicitly name these exact protected path(s)"
    )
    key = "\n".join([ev.session_id or "default", *hits])
    _payload.nudge_once(
        ev, HOOK, key,
        f"protected path(s) targeted: {', '.join(hits)} ({reason_src}). "
        "Hard-ASK paths require explicit owner approval before editing. "
        "(Tamper-evident reminder, not a sandbox; bypass for the owner: PROTECTED_PATHS_OK=1.)",
    )


if __name__ == "__main__":
    _payload.run(main, HOOK)
