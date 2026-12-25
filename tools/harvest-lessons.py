#!/usr/bin/env python3
"""Merge lesson bundles exported by generated projects, for the maintainer's review.

    python3 tools/harvest-lessons.py BUNDLE.jsonl ... [--format md|jsonl] [--out FILE] [--allow-unredacted]

A bundle is the output of a project's `bin/journal --export-lessons` (JSON lines: a header
record `{"kind": "lessons-export", "version": 1, ...}`, then one record per rule with an
effect verdict). This tool runs on the maintainer's machine, with no model call:

  * it refuses a file that is not such a bundle, refuses a non-private (`"redacted": false`)
    bundle unless `--allow-unredacted` is passed, and for redacted bundles (including older
    v1 bundles that omit `"redacted"`) always refuses one whose text still holds an absolute
    path, an e-mail address or a URL even when `--allow-unredacted` is passed;
  * it groups records that state the same lesson for the same target (text compared after
    case and spacing are folded), and counts per group how many bundles reported it and the
    verdicts they gave (a lesson that helped in three projects and hurt in one shows 3/1);
  * it names no bundle in the output: a group lists counts, not sources.

The output is deterministic: same bundles, in any order, give the same bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ABS_PATH = re.compile(r"(?:(?<![\w.~/])~[\w.-]*/|(?<![\w])[A-Za-z]:\\|(?<![\w.~/-])/[\w.-]+/)[^\s\"'`)\]]*")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(r"\bhttps?://\S+")
VERDICTS = ("helped", "hurt", "no observed effect", "confounded")


def _fold(s: str) -> str:
    return " ".join(str(s).lower().split())


def load(path: Path, allow_unredacted: bool = False) -> list[dict]:
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    try:
        recs = [json.loads(l) for l in lines]
    except ValueError as e:
        raise SystemExit(f"{path.name}: not JSON lines ({e})")
    head = recs[0] if recs else {}
    if not isinstance(head, dict) or head.get("kind") != "lessons-export" or head.get("version") != 1:
        raise SystemExit(f"{path.name}: not a lessons export (bin/journal --export-lessons, version 1)")
    redacted = head.get("redacted", True)
    if not isinstance(redacted, bool):
        raise SystemExit(f"{path.name}: invalid header 'redacted' field")
    body = recs[1:]
    if head.get("count") != len(body) or not all(isinstance(r, dict) and r.get("lesson") for r in body):
        raise SystemExit(f"{path.name}: the header's count does not match its records")
    if not redacted:
        if not allow_unredacted:
            raise SystemExit(f"{path.name}: refused, unredacted (non-private) bundle; "
                             "pass --allow-unredacted to include bundles from trusted senders")
        return body
    text = " ".join(str(v) for r in body for v in r.values())
    found = [m.group(0) for rx in (ABS_PATH, EMAIL, URL) for m in rx.finditer(text)]
    if found:
        raise SystemExit(f"{path.name}: refused, it still holds {len(found)} path(s), address(es) or "
                         "URL(s); re-export it from the project")
    return body


def harvest(bundles: list[list[dict]]) -> list[dict]:
    groups: dict[tuple[str, str], dict] = {}
    for recs in bundles:
        seen: set[tuple[str, str]] = set()
        for r in recs:
            key = (_fold(r.get("lesson", "")), _fold(r.get("targets", "")))
            g = groups.setdefault(key, {"lesson": " ".join(str(r["lesson"]).split()),
                                        "targets": " ".join(str(r.get("targets", "")).split()),
                                        "verdicts": {}, "projects": 0, "scopes": set(),
                                        "checks": set(), "tested_under": set(), "retired": 0})
            v = str(r.get("verdict", ""))
            g["verdicts"][v] = g["verdicts"].get(v, 0) + 1
            g["scopes"].add(str(r.get("scope", "")))
            g["checks"].add(str(r.get("check", "")))
            g["tested_under"].add(f"{r.get('model', 'unknown')} / {r.get('effort', 'unknown')}")
            g["retired"] += bool(r.get("retired"))
            if key not in seen:
                seen.add(key)
                g["projects"] += 1
    out = []
    for key in sorted(groups):
        g = groups[key]
        out.append({"lesson": g["lesson"], "targets": g["targets"], "projects": g["projects"],
                    "verdicts": {v: g["verdicts"][v] for v in sorted(g["verdicts"])},
                    "scopes": sorted(s for s in g["scopes"] if s),
                    "checks": sorted(c for c in g["checks"] if c),
                    "tested_under": sorted(g["tested_under"]), "retired": g["retired"]})
    out.sort(key=lambda g: (-g["projects"], -g["verdicts"].get("helped", 0), g["lesson"], g["targets"]))
    return out


def render(groups: list[dict], n_bundles: int, fmt: str) -> str:
    if fmt == "jsonl":
        head = {"kind": "lessons-harvest", "version": 1, "bundles": n_bundles, "groups": len(groups)}
        return "".join(json.dumps(x, sort_keys=True, ensure_ascii=False) + "\n" for x in [head] + groups)
    cell = lambda s: str(s).replace("|", "/")  # noqa: E731
    lines = ["# Harvested lessons", "", f"{len(groups)} lesson(s) from {n_bundles} bundle(s). "
             "Verdicts are the projects' own effect audits (bin/journal --rules); a lesson "
             "reported by one project is an anecdote.", "",
             "| Lesson | Targets | Projects | Verdicts | Scope | Tested under |", "|---|---|---|---|---|---|"]
    for g in groups:
        vs = ", ".join(f"{v} {n}" for v, n in g["verdicts"].items())
        lines.append(f"| {cell(g['lesson'])} | {cell(g['targets'])} | {g['projects']} | {vs}"
                     f"{' (retired ' + str(g['retired']) + ')' if g['retired'] else ''} | "
                     f"{cell('; '.join(g['scopes']))} | {cell('; '.join(g['tested_under']))} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/harvest-lessons.py", description=__doc__.splitlines()[0])
    ap.add_argument("bundles", nargs="+", type=Path)
    ap.add_argument("--format", choices=("md", "jsonl"), default="md")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--allow-unredacted", action="store_true",
                    help="also accept non-private (--no-redact) bundles from trusted senders")
    a = ap.parse_args(argv)
    loaded = [load(p, allow_unredacted=a.allow_unredacted) for p in a.bundles]
    # The same bundle given twice counts once (bundles are compared by content).
    uniq = {hashlib.sha256(json.dumps(b, sort_keys=True).encode()).hexdigest(): b for b in loaded}
    text = render(harvest([uniq[k] for k in sorted(uniq)]), len(uniq), a.format)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
        print(f"[harvest: {len(uniq)} bundle(s) -> {a.out}]")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
