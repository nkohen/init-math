"""lit-search-gate: nudge a commit that adds a status change or an attribution to a durable
document when no literature search has been recorded since the file last changed.

Event: PreToolUse, action `shell` (a `git commit` command).

Durable documents: wiki/conjectures/*.md, wiki/known-results/*.md, any *.tex, and any
*writeup*.md (templates, checklists and guides excluded). The commit's files are its
pathspec (the paths after `--`, or the commit's own path arguments), else (with -a) the
modified tracked files, else the staged files: a file left staged but not named in a
pathspec commit is not part of it.

Fires when a changed line of such a file contains `status:` or an attribution marker
(\\cite, "due to", "attributed to", "theorem of", "corollary of", "classical(ly)",
"well-known", "special case of"), and no literature search is recorded after the file's
last commit (or in the last 24 hours, for a new file). A line that only moves text already
committed (the same line exists in HEAD, as when a chapter is assembled from committed drafts),
or whose only marker is a \\cite of keys already cited in HEAD, adds no new attribution and
does not count. A search counts when the `lit-search-predispatch` hook recorded one
(logs/state/lit-searches.log) or, when a transcript is available, a web search or fetch ran
(a review agent's dispatch is not a search). See docs/discipline/firsthand-checks.md.

Nudge, not a ban: once per set of files. Bypass: LIT_SEARCH_OK=1 in the environment or as
an inline prefix (logged as a bypass in logs/feedback.jsonl).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "lit-search-gate"
DAY = 24 * 3600
COMMIT = re.compile(r"(?:^|[;&|(]\s*|\s)git\s+(?:-C\s+\S+\s+)?commit\b")
DURABLE = [re.compile(p) for p in (
    r"(?:^|/)wiki/conjectures/[^/]+\.md$",
    r"(?:^|/)wiki/known-results/[^/]+\.md$",
    r"\.tex$",
    r"writeup[^/]*\.md$",
)]
EXCLUDE = re.compile(r"(?:^|/)TEMPLATE|template|checklist|guide", re.I)
MARKER = re.compile(
    r"\bstatus\s*:|\\cite|\bdue to\b|\battributed to\b|\btheorem of\b|\bcorollary of\b"
    r"|\bclassical(?:ly)?\b|\bwell[- ]known\b|\bspecial case of\b", re.I)
STATUS = re.compile(r"\bstatus\s*:", re.I)
CITE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}")
WEB_TOOLS = {"WebSearch", "WebFetch", "web_search", "web_fetch", "search_web", "read_url_content"}
REVIEWERS = {"claim-auditor", "tie-auditor", "proof-referee", "red-team", "cold-reader",
             "expositor", "provenance", "structure-editor"}
# git commit options that take a value as the next word (the rest are flags or --opt=value)
VALUE_OPTS = {"-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message",
              "--author", "--date", "--fixup", "--squash", "-t", "--template", "--cleanup",
              "--trailer", "--pathspec-from-file"}
LIT_INTENT = re.compile(r"lit(?:erature)?[- ]?search|prior[- ]art|is (?:this|it) (?:already )?known"
                        r"|already known|search the literature|arxiv|web ?search", re.I)


def git(root: str, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def commit_segment(cmd: str) -> str | None:
    m = COMMIT.search(cmd)
    if not m:
        return None
    seg = cmd[m.start():]
    cut = re.search(r"\n|<<|&&|\|\||;|\|", seg)
    return seg[:cut.start()] if cut else seg


def target_files(root: str, seg: str) -> tuple[list[str], bool]:
    """(the commit's files, whether only the staged copy is committed)."""
    try:
        words = shlex.split(seg)
    except ValueError:
        words = seg.split()
    try:
        words = words[words.index("commit") + 1:]
    except ValueError:
        words = words[2:]
    if "--" in words:
        return [w for w in words[words.index("--") + 1:] if w], False
    paths, skip = [], False
    for w in words:
        if skip:
            skip = False
        elif w in VALUE_OPTS or (re.fullmatch(r"-[a-zA-Z]*[mFCct]", w) and not w.startswith("--")):
            skip = True
        elif not w.startswith("-"):
            paths.append(w)
    if paths:
        return paths, False
    if any(w == "--all" or (re.fullmatch(r"-[a-zA-Z]*a[a-zA-Z]*", w) and not w.startswith("--"))
           for w in words):
        return git(root, "diff", "--name-only", "HEAD").split(), False
    return git(root, "diff", "--cached", "--name-only").split(), True


def durable(path: str) -> bool:
    p = path.replace(os.sep, "/")
    return any(r.search(p) for r in DURABLE) and not EXCLUDE.search(p)


def changed_lines(root: str, path: str, staged: bool = False) -> list[str]:
    diff = (git(root, "diff", "--cached", "--", path) if staged
            else git(root, "diff", "HEAD", "--", path) or git(root, "diff", "--cached", "--", path))
    if diff:
        return [l[1:] for l in diff.splitlines()
                if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    f = Path(root) / path
    if f.is_file() and not git(root, "log", "-1", "--format=%ct", "--", path).strip():
        return f.read_text(encoding="utf-8", errors="replace").splitlines()  # new file: all added
    return []


def in_head(root: str, needles: list[str], whole_line: bool = False) -> bool:
    """Whether any of `needles` occurs in a committed file (HEAD), as a whole line if asked."""
    args = ["grep", "-h", "-F"] + [x for n in needles for x in ("-e", n)] + ["HEAD", "--"]
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode != 0:
        return False
    return not whole_line or any(ln in needles for ln in r.stdout.splitlines())


def allow_words(root: str) -> set[str]:
    try:
        with open(Path(root) / "project.toml", "rb") as f:
            words = tomllib.load(f).get("scans", {}).get("allow_words", [])
        return {str(w).strip().lower() for w in words if str(w).strip()}
    except (OSError, tomllib.TOMLDecodeError):
        return set()


def new_attribution(root: str, line: str, allow: set[str] | None = None) -> bool:
    """A changed line with a marker that is not just committed text moved, nor a \\cite of
    keys already cited in HEAD, nor exclusively words in [scans] allow_words."""
    if not MARKER.search(line):
        return False
    if allow:
        disallowed = [m for m in MARKER.finditer(line)
                      if m.group(0).strip().lower() not in allow]
        if not disallowed:
            return False
    if line.strip() and not STATUS.search(line) and in_head(root, [line], whole_line=True):
        return False  # committed text moved here (a status line is too short to tell)
    rest = CITE.sub("", line)
    keys = [k.strip() for m in CITE.finditer(line) for k in m.group(1).split(",") if k.strip()]
    if keys and not MARKER.search(rest):
        return not all(in_head(root, [a + k + b for a in ("{", ",", ", ") for b in ("}", ",")])
                       for k in keys)
    return True


def threshold(root: str, path: str) -> float:
    ct = git(root, "log", "-1", "--format=%ct", "--", path).strip()
    return float(ct) if ct.isdigit() else time.time() - DAY


def logged_searches(root: str) -> list[float]:
    f = Path(root) / "logs" / "state" / "lit-searches.log"
    try:
        return [float(x) for x in f.read_text().split() if x.replace(".", "", 1).isdigit()]
    except FileNotFoundError:
        return []


def transcript_searches(path: str | None, reviewers: set = frozenset(REVIEWERS)) -> list[float]:
    out: list[float] = []
    if not path or not Path(path).is_file():
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"tool_use"' not in line:
                continue
            try:
                rec = json.loads(line)
                ts = datetime.fromisoformat(str(rec.get("timestamp"))).timestamp()
            except (ValueError, TypeError):
                continue
            for b in (rec.get("message") or {}).get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                inp = b.get("input") or {}
                if inp.get("subagent_type") in reviewers:
                    continue
                if b.get("name") in WEB_TOOLS or inp.get("subagent_type") == "lit-search" \
                        or LIT_INTENT.search(str(inp.get("prompt") or "")):
                    out.append(ts)
    return out


def main(ev: _payload.Event) -> None:
    if ev.action != "shell" or not ev.command:
        return
    seg = commit_segment(ev.command)
    if seg is None:
        return
    if os.environ.get("LIT_SEARCH_OK") == "1" or re.search(r"(^|[\s;&|])LIT_SEARCH_OK=1\b", ev.command):
        _payload.log(ev.root, "feedback", {"kind": "bypass", "text": f"{HOOK}: LIT_SEARCH_OK=1"})
        return
    paths, staged = target_files(ev.root, seg)
    files = [f for f in paths if durable(f)]
    allow = allow_words(ev.root)
    flagged = [f for f in files
               if any(new_attribution(ev.root, l, allow) for l in changed_lines(ev.root, f, staged))]
    if not flagged:
        return
    searches = logged_searches(ev.root) + transcript_searches(ev.transcript_path, _payload.reviewer_names(ev.root, REVIEWERS))
    unsearched = [f for f in flagged if not any(t >= threshold(ev.root, f) for t in searches)]
    if not unsearched:
        return
    _payload.nudge_once(ev, HOOK, "\n".join(sorted(unsearched)), (
        "This commit adds a status change or an attribution ('due to', 'classical', a citation, "
        "...) to " + ", ".join(sorted(unsearched)) + ", and no literature search is recorded "
        "since the file last changed. If the claim rests on 'is this known?', dispatch the "
        "lit-search agent first, and check any theorem number it reports yourself before citing "
        "it. See docs/discipline/firsthand-checks.md. Bypass: LIT_SEARCH_OK=1."))


if __name__ == "__main__":
    _payload.run(main, HOOK)
