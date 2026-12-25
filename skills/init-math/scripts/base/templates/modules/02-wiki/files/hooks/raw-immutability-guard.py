#!/usr/bin/env python3
"""raw-immutability-guard (PreToolUse, edit + shell): prevent modifying or deleting existing
files inside `wiki/raw/` (new deposits into `wiki/raw/` are allowed).

Exception: the catalogue `wiki/raw/_index.md` may be appended to, never rewritten.
  - Edit / edit_file: allowed only when old_string occurs once at the end of the file,
    not replace_all, and new_string starts with old_string unchanged (pure append).
  - Write / write_file: allowed only when content starts with the entire current file.
  - Shell `>>`: allowed onto `wiki/raw/_index.md` (`>`, rm, mv, sed -i, bin/replace remain blocked).

Quoted strings and heredoc bodies are treated as data, not shell syntax.
Also catches `bin/replace` and `python3 -c` writes targeting existing `wiki/raw/` files.

Tamper-evident reminder, not a sandbox. Bypass for the owner: RAW_WIKI_OK=1 or HOOKS_QUIET=1.
"""
from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "raw-immutability-guard"
CATALOGUE = "wiki/raw/_index.md"
_PY_WRITE_RE = re.compile(
    r"\b(?:write_text|write_bytes|unlink|rename|replace|writelines|shutil\.copy|"
    r"shutil\.move|os\.remove|os\.replace)\b|open\s*\([^)]*[\"'](?:w|a|x|r\+|w\+|a\+|wb|ab)",
)


def _norm_rel(root: str, raw: str, cwd: Path | None = None) -> str:
    s = raw.strip().strip("'\"")
    if not s:
        return ""
    p = Path(s)
    base = cwd if cwd is not None else Path(root)
    if not p.is_absolute():
        p = base / p
    try:
        return p.resolve(strict=False).relative_to(Path(root).resolve(strict=False)).as_posix()
    except (ValueError, OSError):
        r = s.replace("\\", "/")
        while r.startswith("./"):
            r = r[2:]
        return r


def _is_existing_raw(root: str, rel: str) -> bool:
    if not rel.startswith("wiki/raw/"):
        return False
    return (Path(root) / rel).exists()


def _is_catalogue_append(ev: _payload.Event, rel: str) -> bool:
    """True only for a pure append to the raw catalogue via Edit/edit_file or Write/write_file."""
    if rel != CATALOGUE or ev.tool_name not in ("Edit", "edit_file", "Write", "write_file"):
        return False
    ti = ev.raw.get("tool_input") if isinstance(ev.raw, dict) else None
    if not isinstance(ti, dict):
        return False
    try:
        cur = (Path(ev.root) / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if ev.tool_name in ("Write", "write_file"):
        content = ti.get("content")
        return isinstance(content, str) and content.startswith(cur) and len(content) > len(cur)
    if ti.get("replace_all"):
        return False
    old, new = ti.get("old_string"), ti.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str) or not old.strip():
        return False
    if cur.count(old) != 1 or not cur.rstrip("\n").endswith(old.rstrip("\n")):
        return False
    return new.startswith(old) and len(new) > len(old)


def _edit_hits(ev: _payload.Event) -> list[str]:
    hits: list[str] = []
    cwd = Path(ev.cwd).resolve(strict=False) if ev.cwd else Path(ev.root).resolve(strict=False)
    if ev.tool_name == "apply_patch":
        for ln in ev.command.splitlines():
            m = re.match(r"^\*\*\* (?:Update|Delete) File:\s*(.+)$", ln)
            if m:
                rel = _norm_rel(ev.root, m.group(1), cwd)
                if _is_existing_raw(ev.root, rel):
                    hits.append(rel)
        return hits
    for p in ev.paths:
        rel = _norm_rel(ev.root, p, cwd)
        if _is_existing_raw(ev.root, rel) and not _is_catalogue_append(ev, rel):
            hits.append(rel)
    return hits


def _mask(cmd: str) -> tuple[str, list[str]]:
    """Replace quoted strings with placeholders and drop heredoc bodies."""
    out: list[str] = []
    quoted: list[str] = []
    pending: list[tuple[str, bool]] = []  # (delimiter, <<- strips leading tabs)
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c in ("'", '"'):
            j = i + 1
            while j < n and cmd[j] != c:
                j += 2 if (c == '"' and cmd[j] == "\\") else 1
            quoted.append(cmd[i:j + 1])
            out.append(f"\x00{len(quoted) - 1}\x00")
            i = j + 1
            continue
        if c == "\\" and i + 1 < n:
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            m = re.match(r"<<(-?)\s*(['\"]?)([A-Za-z0-9_]+)\2", cmd[i:])
            if m:
                pending.append((m.group(3), m.group(1) == "-"))
                out.append("<<" + m.group(3))
                i += m.end()
                continue
        if c == "\n" and pending:
            out.append("\n")
            i += 1
            for delim, tabs in pending:
                while i < n:
                    e = cmd.find("\n", i)
                    line = cmd[i:] if e < 0 else cmd[i:e]
                    i = n if e < 0 else e + 1
                    if (line.lstrip("\t") if tabs else line) == delim:
                        break
            pending = []
            continue
        out.append(c)
        i += 1
    return "".join(out), quoted


def _unmask(s: str, quoted: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda m: quoted[int(m.group(1))], s)


def _shell_hits(ev: _payload.Event) -> list[str]:
    cmd, quoted = _mask(ev.command or "")
    cwd = Path(ev.cwd).resolve(strict=False) if ev.cwd else Path(ev.root).resolve(strict=False)
    hits: list[str] = []

    def _check(raw: str, append: bool = False) -> None:
        rel = _norm_rel(ev.root, raw, cwd)
        if append and rel == CATALOGUE:
            return
        if _is_existing_raw(ev.root, rel):
            hits.append(rel)

    for seg in re.split(r"&&|\|\||;|\n", cmd):
        seg = seg.strip()
        if not seg:
            continue
        for m in re.finditer(r"(?<![0-9&])([12]?>>?|&>)\s*([^\s;|&]+)", seg):
            _check(_unmask(m.group(2), quoted), append=m.group(1).endswith(">>"))
        for part in seg.split("|"):
            part = _unmask(part.strip(), quoted)
            if not part:
                continue
            try:
                toks = shlex.split(part, posix=True)
            except ValueError:
                toks = part.split()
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
            if prog in ("rm", "mv", "truncate", "tee"):
                for a in args:
                    if not a.startswith("-"):
                        _check(a)
            elif prog == "sed" and any(a == "-i" or a.startswith("-i") or a == "--in-place" for a in args):
                pos = [a for a in args if not a.startswith("-")]
                has_expr = any(a in ("-e", "-f") or a.startswith("-e") for a in args)
                for a in (pos if has_expr else pos[1:]):
                    _check(a)
            elif prog in ("cp", "install"):
                pos = [a for a in args if not a.startswith("-")]
                if len(pos) >= 2:
                    _check(pos[-1])
            elif prog == "replace" or toks[0].endswith("bin/replace"):
                pos = [a for a in args if not a.startswith("-")]
                if pos:
                    _check(pos[0])
            elif prog in ("python", "python3") and "-c" in args:
                idx = args.index("-c")
                code = args[idx + 1] if idx + 1 < len(args) else ""
                if _PY_WRITE_RE.search(code) and "wiki/raw" in code:
                    hits.append("wiki/raw/ (python3 -c write)")
            elif prog == "git" and args:
                sub = args[0]
                if sub in ("rm", "mv"):
                    for a in args[1:]:
                        if not a.startswith("-") and a != "--":
                            _check(a)
                elif sub == "checkout" and "--" in args:
                    for a in args[args.index("--") + 1:]:
                        _check(a)
    return hits


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse" or ev.action not in ("edit", "shell"):
        return
    if os.environ.get("RAW_WIKI_OK") == "1" or os.environ.get("HOOKS_QUIET") == "1":
        return
    hits = _edit_hits(ev) if ev.action == "edit" else _shell_hits(ev)
    if not hits:
        return
    _payload.block(
        f"[{HOOK}] Refused: `wiki/raw/` is immutable once deposited. "
        f"Attempted change to existing file(s): {', '.join(sorted(set(hits)))}. "
        "Add a new raw file instead, or record corrections in `wiki/sources/` or `wiki/log.md`. "
        "(Catalogue `wiki/raw/_index.md` accepts pure appends only; bypass for the owner: RAW_WIKI_OK=1.)"
    )


if __name__ == "__main__":
    _payload.run(main, HOOK)
