#!/usr/bin/env python3
"""file-home nudge (PreToolUse, edit): a NEW file under notes/ probably belongs elsewhere,
a NEW manuscript in a scratch/ folder would be in no commit, and a paper under writeups/
keeps one folder, no copies, and its owner's goals.

notes/ holds a few standing notes on how the project works. Working files dropped there
pile up into a flat folder nobody can navigate (a long trial run left over a thousand). So
the first time an agent creates a given file under notes/, this refuses once and says where
working files go: the line of work's folder work/<slug>/, or its git-ignored scratch/.
Likewise the first time an agent creates a .tex or .bib file in a scratch/ folder, which
git ignores (a trial run kept every paper draft there, in no commit). Under writeups/: a new
.tex or .bib file outside a paper's folder (each paper has writeups/<paper-slug>/), and a new
file named like a versioned copy or a dated baseline (paper-v3.tex: git holds the versions;
a trial run piled up such copies beside the paper). And the first edit to a paper whose
README has no Goals or Motivation in the owner's words yet: ask the owner once before writing
the abstract or introduction (a guessed motivation can cost a rewrite); once per paper.
Re-issuing the same edit proceeds. Edits to existing files are touched only by the last check.
Bypass: HOOKS_QUIET=1. See docs/discipline/work-folders.md.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "file-home-nudge"
WRITEUPS = "writeups"
# a versioned or dated copy: paper-v3.tex, intro_old.tex, baseline-2026-11-10.tex, main.copy.tex
COPY_RE = re.compile(r"(?:^|[-_. ])(?:v\d+|rev\d+|old|copy|backup|bak|baseline|orig|\d{4}-?\d{2}-?\d{2})"
                     r"(?=$|[-_. ])", re.I)
SOURCE = (".tex", ".md", ".bib")


def owner_sections_empty(readme: Path) -> list[str]:
    """Which of Goals and Motivation the README leaves empty (all, when there is no README)."""
    try:
        text = readme.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ["Goals", "Motivation"]
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    body: dict[str, list[str]] = {}
    cur, level = None, 0
    for ln in text.splitlines():
        m = re.match(r"(#{1,6})\s*(.*?)\s*#*\s*$", ln)
        if m:
            name = re.sub(r"[^a-z ]", "", m.group(2).lower()).strip()
            if cur and len(m.group(1)) <= level:
                cur = None
            if name in ("goals", "motivation"):
                cur, level = name, len(m.group(1))
                body.setdefault(name, [])
                continue
        if cur:
            body[cur].append(ln)
    return [n.capitalize() for n in ("goals", "motivation") if not "".join(body.get(n, [])).strip()]


def writeup_nudges(ev, rel: Path, exists: bool) -> None:
    parts = rel.parts
    if len(parts) < 2 or parts[0] != WRITEUPS or rel.suffix not in SOURCE + (".pdf",):
        return
    if len(parts) == 2:
        if not exists and rel.suffix in (".tex", ".bib"):
            _payload.nudge_once(
                ev, HOOK, "writeups-root|" + rel.as_posix(),
                f"New file {rel.as_posix()} directly in writeups/. Each paper has its own folder, "
                "writeups/<paper-slug>/, with a README naming its root file, status, Goals and "
                "Motivation (copy writeups/TEMPLATE/ and add a row to writeups/_index.md). If this "
                "really belongs here, re-issue the edit. See docs/discipline/writeups.md.")
        return
    slug = parts[1]
    if slug.startswith(("_", ".")) or slug == "TEMPLATE" or parts[2] in ("cut", "build"):
        return
    if not exists and COPY_RE.search(rel.stem):
        _payload.nudge_once(
            ev, HOOK, "writeups-copy|" + rel.as_posix(),
            f"New file {rel.as_posix()} looks like a versioned or dated copy. Papers keep no "
            "copies: edit the paper's own file and commit, and git holds every earlier version "
            "(compare with git diff <commit> -- <file>). Edit notes go in the commit message or "
            "the line of work's folder, never beside the paper. If this is not a copy, re-issue "
            "the edit. See docs/discipline/writeups.md.")
    if rel.name == "README.md" or rel.suffix not in (".tex", ".md"):
        return
    empty = owner_sections_empty(Path(ev.root).resolve() / WRITEUPS / slug / "README.md")
    if empty:
        _payload.nudge_once(
            ev, HOOK, f"writeups-goals|{slug}",
            f"{WRITEUPS}/{slug}/README.md has no {' or '.join(empty)} in the owner's words yet. "
            "The abstract and introduction are written from them. Before you write or cut either, "
            "ask the owner once, in one question, and write the answer there verbatim (copy "
            "writeups/TEMPLATE/README.md if the paper has no README). If this edit touches "
            "neither, re-issue it. Asked once per paper. See docs/discipline/writeups.md.")


def main(ev):
    if ev.action != "edit":
        return
    root = Path(ev.root).resolve()
    notes = root / "notes"
    new, drafts = [], []
    for p in ev.paths:
        f = Path(p) if Path(p).is_absolute() else Path(ev.cwd or ev.root) / p
        f = f.resolve()
        if not f.is_relative_to(root):
            continue
        rel = f.relative_to(root)
        writeup_nudges(ev, rel, f.exists())
        if f.exists():
            continue
        if f.is_relative_to(notes):
            new.append(rel.as_posix())
        elif "scratch" in rel.parts and f.suffix in (".tex", ".bib"):
            drafts.append(rel.as_posix())
    if drafts:
        _payload.nudge_once(
            ev, HOOK, "scratch|" + "|".join(sorted(drafts)),
            f"New manuscript in a scratch/ folder: {', '.join(drafts)}. git ignores scratch/, so "
            "this file would be in no commit and could be lost. A paper belongs in its "
            "own folder, writeups/<paper-slug>/. If it really is "
            "throwaway, re-issue the edit. See docs/discipline/work-folders.md.")
    if not new:
        return
    _payload.nudge_once(
        ev, HOOK, "|".join(sorted(new)),
        f"New file under notes/: {', '.join(new)}. notes/ is for standing notes on how the "
        "project works (the workflow journal and the like). A working document, proof in "
        "progress, plan or check belongs in its line of work's folder, work/<slug>/ (start one "
        "by copying work/TEMPLATE/ and adding a row to work/_index.md); a brief or throwaway "
        "file in work/<slug>/scratch/, which git ignores. If this really is a "
        "standing note, re-issue the edit. See docs/discipline/work-folders.md.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
