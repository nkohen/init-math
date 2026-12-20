#!/usr/bin/env python3
"""stale-scan after an edit (PostToolUse, edit): run bin/stale-status-scan on the wording an
edit removed, with no model call.

Why: a fix that changes a claim usually leaves the old wording elsewhere in the file, and
stale-scan-predispatch refuses a reviewer re-dispatch until a scan has run since the change.
Running the scan here, at the edit, costs nothing and shows the leftovers at once.

What it scans. The old phrases are the word spans the edit removed: old and new text are
compared word by word (split on whitespace and dashes, case ignored, as the scan matches). A
removed span of at least MIN_WORDS words (counting words with a letter or digit) is a phrase as
it is; a shorter one is widened with the unchanged words beside it in the old text until it has
MIN_WORDS ("supported for all n" to "supported for n < 100" removes only "all": the phrase is
"for all n"), unless it holds only common words ("the" for "a"). Markup is trimmed from a
phrase's ends; it is cut to its first MAX_WORDS words; at most MAX_PHRASES per file. A phrase
that occurs as often in the new text as in the old was moved, not removed, and is dropped. Only the edited file
is scanned, and only a .md, .tex or .txt file inside the project (the files the pre-dispatch
hook watches): the other places a claim may live (an index row, a summary in another file) are
the manual scan's. The scan is bin/stale-status-scan's own code, imported, with the new text
as `--keep` so the fix itself is not reported.

Edits it reads: Edit and MultiEdit (old_string/new_string), Write over an existing file
(tool_response.originalFile against the new content, changed line blocks only), and on Codex apply_patch's
`*** Update File:` hunks (`-` lines old, `+` lines new, context in both). A new file has no
old wording and is skipped. Edits made through a shell command or a script are not seen:
the manual scan still applies to them.

The scan time is recorded for the file in logs/state/stale-scan-times.json, as the script
records it, so stale-scan-predispatch stays quiet, when the edit's removed wording was checked
in full: every removed span became a phrase and was scanned, or the edit removed no word (it
only added, or changed punctuation: no old wording is left to find). An edit with a removed
span the hook could not turn into a phrase (common words only), more than MAX_PHRASES phrases,
or texts too long to compare, is not recorded and is remembered as unscanned
(logs/state/stale-scan-after-edit.json): no later automatic scan records that file either
until a manual bin/stale-status-scan runs on it.

Output: silent when nothing unmarked is found; otherwise exit 2 with a short list (file, the
phrase, line numbers) on stderr, which the harness shows to the agent. The edit has already
run; this never refuses anything. Bypass: STALE_AUTO_SCAN_OK=1 or HOOKS_QUIET=1 (nothing is
scanned or recorded). See docs/discipline/scans.md.
"""
from __future__ import annotations

import difflib
import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "stale-scan-after-edit"
MIN_WORDS = 3
MAX_WORDS = 8
MAX_PHRASES = 40  # a whole-file rewrite fixing a claim in several places removes 9-11 (usage routes R4 scenario)
MAX_DIFF_WORDS = 20_000   # longer old + new texts are not compared (counted as unscanned)
MAX_KEEP_CHARS = 2_000    # a longer new text is not passed as --keep (its phrases are dropped anyway)
MAX_LINES_SHOWN = 8
EXTS = {".md", ".tex", ".txt"}
_SPLIT = re.compile(r"[\s\u2010-\u2015-]+")  # as stale-status-scan splits a phrase
_EDGE = "*_~`'\"()[]{}<>.,;:!?|#$\\"
_WORDY = re.compile(r"\w")
_FILE_HDR = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")
_MOVE = re.compile(r"^\*\*\* Move to: (.+)$")


def _trim(span: list[str]) -> list[str]:
    span = list(span)
    while span and not span[0].lstrip(_EDGE):
        span.pop(0)
    while span and not span[-1].rstrip(_EDGE):
        span.pop()
    if span:
        span[0] = span[0].lstrip(_EDGE)
        span[-1] = span[-1].rstrip(_EDGE)
    return span


# Words too common to carry a claim alone: a removed span made only of these ("the" for "a")
# is not widened into a phrase, since every phrase around it would match ordinary text.
_COMMON = frozenset(
    "a an the of to in on at by for from with and or but as is are was were be been it its this "
    "that these those we our which who".split())


def _wordy(span: list[str]) -> int:
    return sum(1 for w in span if _WORDY.search(w))


def removed_spans(old: str, new: str) -> tuple[list[str], bool, bool]:
    """(phrases, removed_any, complete) for an edit from `old` to `new`.

    Each word span the edit removed becomes one phrase: as it is when it has MIN_WORDS words,
    else widened with the unchanged words around it in the old text until it has (a changed
    number or quantifier: "supported for all n" to "supported for n < 100" removes only "all",
    and the phrase is "for all n"). A span of punctuation alone is ignored. A short span made
    only of common words, or one that cannot be widened, makes the edit incomplete: it may change
    a claim this hook cannot scan for. `removed_any` says whether any word was removed."""
    ow, nw = [w for w in _SPLIT.split(old) if w], [w for w in _SPLIT.split(new) if w]
    if len(ow) + len(nw) > MAX_DIFF_WORDS:
        return [], bool(ow), False
    sm = difflib.SequenceMatcher(None, [w.lower() for w in ow], [w.lower() for w in nw], autojunk=False)
    phrases, removed_any, complete = [], False, True
    for tag, i1, i2, _, _ in sm.get_opcodes():
        if tag not in ("replace", "delete"):
            continue
        removed_any = True
        core = _trim(ow[i1:i2])
        if not _wordy(core):
            continue
        lo, hi = i1, i2
        if _wordy(core) < MIN_WORDS:
            if all(w.strip(_EDGE).lower() in _COMMON for w in core if _WORDY.search(w)):
                complete = False
                continue
            before = True
            while _wordy(_trim(ow[lo:hi])) < MIN_WORDS and (lo > 0 or hi < len(ow)):
                if (before and lo > 0) or hi >= len(ow):
                    lo -= 1
                else:
                    hi += 1
                before = not before
        span = _trim(ow[lo:hi])
        if _wordy(span) < MIN_WORDS:
            complete = False
            continue
        phrases.append(" ".join(_trim(span[:MAX_WORDS])))
    return phrases, removed_any, complete


def patch_edits(patch: str) -> list[tuple[str, str, str]]:
    """(path, old, new) per hunk of each `*** Update File:` in an apply_patch text."""
    files, cur = [], None
    for line in patch.splitlines():
        if line.startswith("*** "):
            m = _FILE_HDR.match(line)
            if m:
                cur = {"path": m.group(2).strip(), "kind": m.group(1), "hunks": [([], [])]}
                files.append(cur)
            elif _MOVE.match(line) and cur is not None:
                cur["path"] = _MOVE.match(line).group(1).strip()
            elif not line.startswith("*** End of File"):
                cur = None
            continue
        if cur is None or cur["kind"] != "Update":
            continue
        if line.startswith("@@"):
            cur["hunks"].append(([], []))
            continue
        old, new = cur["hunks"][-1]
        if line.startswith("-"):
            old.append(line[1:])
        elif line.startswith("+"):
            new.append(line[1:])
        else:
            body = line[1:] if line.startswith(" ") else line
            old.append(body)
            new.append(body)
    return [(f["path"], "\n".join(o), "\n".join(n)) for f in files if f["kind"] == "Update"
            for o, n in f["hunks"] if o != n]


def line_hunks(old: str, new: str) -> list[tuple[str, str]]:
    """A whole-file rewrite as (old, new) pairs of the changed line blocks, so the word-level
    comparison runs on the change and not on the whole file."""
    a, b = old.splitlines(), new.splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [("\n".join(a[i1:i2]), "\n".join(b[j1:j2]))
            for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag in ("replace", "delete")]


def edits_of(ev) -> list[tuple[str, str, str]]:
    ti = ev.raw.get("tool_input") or {}
    if not isinstance(ti, dict):
        return []
    if ev.tool_name == "apply_patch":
        resp = ev.raw.get("tool_response")
        m = re.search(r"Exit code: (\d+)", resp) if isinstance(resp, str) else None
        if m and m.group(1) != "0":
            return []
        return patch_edits(ev.command)
    fp = str(ti.get("file_path") or "")
    if not fp:
        return []
    if ev.tool_name in ("Edit", "edit_file"):
        if isinstance(ti.get("edits"), list):
            return [(fp, str(e.get("old_string") or ""), str(e.get("new_string") or ""))
                    for e in ti.get("edits") or [] if isinstance(e, dict)]
        return [(fp, str(ti.get("old_string") or ""), str(ti.get("new_string") or ""))]
    if ev.tool_name == "MultiEdit":
        return [(fp, str(e.get("old_string") or ""), str(e.get("new_string") or ""))
                for e in ti.get("edits") or [] if isinstance(e, dict)]
    if ev.tool_name in ("Write", "write_file"):
        resp = ev.raw.get("tool_response")
        orig = resp.get("originalFile") if isinstance(resp, dict) else None
        if isinstance(orig, str):
            return [(fp, o, n) for o, n in line_hunks(orig, str(ti.get("content") or ""))] \
                or [(fp, "", "")]  # only lines added: nothing removed
        if ev.harness == "antigravity" and ti.get("Overwrite") is True:
            return [(fp, None, None)]  # overwritten without originalFile: mark unscanned
    return []


def load_scanner(path: Path):
    loader = importlib.machinery.SourceFileLoader("_stale_status_scan", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _load(p: Path) -> dict:
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def main(ev):
    if ev.event != "PostToolUse" or ev.action != "edit":
        return
    if os.environ.get("HOOKS_QUIET") == "1" or os.environ.get("STALE_AUTO_SCAN_OK") == "1":
        return
    root = Path(ev.root).resolve()
    script = root / "bin" / "stale-status-scan"
    edits = edits_of(ev)
    if not edits or not script.is_file():
        return
    per_file: dict[Path, list[tuple[str, str]]] = {}
    base = Path(ev.cwd or root)
    for fp, old, new in edits:
        p = Path(fp)
        p = (p if p.is_absolute() else base / p).resolve()
        if root in p.parents and p.suffix in EXTS and p.is_file():
            per_file.setdefault(p, []).append((old, new))
    if not per_file:
        return
    scanner = load_scanner(script)
    try:
        window = max(0, int(os.environ.get("STALE_WINDOW", "3")))
    except ValueError:
        window = 3
    state = _payload.state_dir(str(root))
    own_f = state / "stale-scan-after-edit.json"
    own = _load(own_f)
    unscanned = own.get("unscanned") if isinstance(own.get("unscanned"), dict) else {}
    scans = _load(state / "stale-scan-times.json")
    now, report, recorded, near_total = time.time(), [], [], 0
    for p in sorted(per_file):
        rel = p.relative_to(root).as_posix()
        phrases, keep, complete = [], [], True
        for old, new in per_file[p]:
            if old is None or new is None:
                complete = False
                continue
            ph, _, comp = removed_spans(old, new)
            complete = complete and comp
            for q in ph:
                pat = scanner.phrase_re(q)
                if (len(pat.findall(new)) >= len(pat.findall(old))
                        or any(q.lower() == x.lower() for x in phrases)):
                    continue
                phrases.append(q)
            if new.strip() and len(new) <= MAX_KEEP_CHARS:
                keep.append(new)
        if len(phrases) > MAX_PHRASES:
            phrases, complete = phrases[:MAX_PHRASES], False
        if not complete:
            unscanned[rel] = now
        if phrases:
            text = p.read_text(encoding="utf-8", errors="replace")
            clean, near = scanner.scan(text, phrases, window, keep)
            near_total += len(near)
            by_phrase: dict[str, list[int]] = {}
            for ln, s in clean:
                for q in scanner.hit_phrases(s, phrases, keep):
                    by_phrase.setdefault(q, []).append(ln)
            for q in phrases:
                if q in by_phrase:
                    lines = by_phrase[q]
                    shown = ", ".join(f"L{n}" for n in lines[:MAX_LINES_SHOWN])
                    more = f" (+{len(lines) - MAX_LINES_SHOWN} more)" if len(lines) > MAX_LINES_SHOWN else ""
                    report.append(f"  {rel}: \"{q}\" at {shown}{more}")
        if float(unscanned.get(rel, 0)) <= float(scans.get(rel, 0)):
            unscanned.pop(rel, None)
            recorded.append(p)
    if recorded:
        scanner.record(root, recorded)
    own_f.write_text(json.dumps({"unscanned": unscanned}, indent=1, sort_keys=True))
    if not report:
        return
    _payload.log(str(root), "nudges", {"hook": HOOK, "key": "|".join(report)[:200]})
    near = f" {near_total} more sit near a correction marker (check those with the script)." if near_total else ""
    rec = (" The scan time is recorded, so a reviewer re-dispatch is not refused for it."
           if recorded else "")
    _payload.post_nudge(
        ev, HOOK,
        f"[{HOOK}] This edit removed wording that still appears in the file with no correction "
        "marker nearby:\n" + "\n".join(report) + "\n"
        f"Update these or confirm they are meant to stay.{near}{rec} (The edit ran; this is "
        "information, not a refusal. Bypass: STALE_AUTO_SCAN_OK=1. See docs/discipline/scans.md.)")


if __name__ == "__main__":
    _payload.run(main, HOOK)
