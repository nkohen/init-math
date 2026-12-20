#!/usr/bin/env python3
"""Keep docs/sample-project/ equal to what the renderer writes for one fixture.

    python3 tools/sample-project.py           rewrite docs/sample-project/
    python3 tools/sample-project.py --check   fail if it differs from a fresh render

The sample is small on purpose: the list of every file the renderer writes (TREE.txt) and
three of the files themselves, the agents' guide, the owner's manual and the settings. It
shows a reader what init-math produces without installing it. tests/test_sample_project.py
runs the check.
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))

from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/answers-claude-lean.json"
SAMPLE = ROOT / "docs/sample-project"
FILES = ("AGENTS.md", "docs/OWNER.md", "project.toml")


def build(dest: Path) -> None:
    given = json.loads(FIXTURE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="init-math sample ") as t:
        out = Path(t) / "project"
        render.render_project(validate(given), out, render.TEMPLATES_DIR, given)
        tree = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
        dest.mkdir(parents=True)
        (dest / "TREE.txt").write_text("\n".join(tree) + "\n", encoding="utf-8")
        for rel in FILES:
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out / rel, dest / rel)


def snapshot(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def stale() -> bool:
    with tempfile.TemporaryDirectory(prefix="init-math sample ") as t:
        fresh = Path(t) / "sample"
        build(fresh)
        return not SAMPLE.is_dir() or snapshot(fresh) != snapshot(SAMPLE)


def main() -> int:
    if "--check" in sys.argv:
        if stale():
            print("docs/sample-project/ is stale: run python3 tools/sample-project.py")
            return 1
        return 0
    shutil.rmtree(SAMPLE, ignore_errors=True)
    build(SAMPLE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
