#!/usr/bin/env python3
"""init-project: create a domain-agnostic (or overlay-extended) project from an answers file.

    python3 init_project.py --preflight
    python3 init_project.py --list-modules [--json] [--overlay DIR]
    python3 init_project.py --check-answers A.json [--overlay DIR]
    python3 init_project.py --check-target DIR
    python3 init_project.py --answers A.json --out DIR [--overlay DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

MIN_PY = (3, 11)
TEMPLATES = None  # override with --templates (tests)
WINDOWS_DRIVE = re.compile(r"^/mnt/[a-zA-Z](/|$)")


def on_wsl() -> bool:
    if os.environ.get("INIT_PROJECT_WSL") in ("0", "1"):
        return os.environ["INIT_PROJECT_WSL"] == "1"
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def preflight(need_git: bool = True) -> list[str]:
    problems = []
    if sys.version_info < MIN_PY:
        problems.append(f"this interpreter is Python {sys.version.split()[0]}; init-project needs >= 3.11")
    py = shutil.which("python3")
    if not py:
        problems.append("no `python3` on PATH (the project's hooks and scripts run `python3`)")
    else:
        r = subprocess.run([py, "-c", "import sys; print(sys.version_info >= (3, 11))"],
                           capture_output=True, text=True)
        if r.stdout.strip() != "True":
            problems.append(f"`python3` on PATH ({py}) is older than 3.11; hooks need 3.11+")
    if need_git and not shutil.which("git"):
        problems.append("git is not installed")
    return problems


def _templates() -> Path:
    from renderer import render
    return Path(TEMPLATES) if TEMPLATES else render.TEMPLATES_DIR


def _overlay_templates(overlay: str | None) -> Path | None:
    if not overlay:
        return None
    from renderer.overlay import load_overlay_meta
    return load_overlay_meta(overlay).templates_dir


def list_modules(as_json: bool, overlay: str | None = None) -> int:
    from renderer import render
    try:
        mods = render.load_modules(_templates(), _overlay_templates(overlay))
    except (render.RenderError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    rows = [{
        "id": m.id, "number": m.number, "title": m.title, "group": m.group,
        "layer": m.layer,
        "default": "always on" if m.core else {"included": "on", "opt-in": "off",
                                               "deferred": "not available"}[m.status],
        "depends": m.depends, "off_in_presets": m.off_in_presets, "requires": m.requires,
        "summary": m.summary,
    } for m in sorted(mods, key=lambda m: (m.number, m.id)) if m.id != "core"]
    if as_json:
        print(json.dumps({"modules": rows}, indent=2))
        return 0
    for r in rows:
        extra = []
        if r["depends"]:
            extra.append("needs " + ", ".join(r["depends"]))
        if r["off_in_presets"]:
            extra.append("off in " + ", ".join(r["off_in_presets"]))
        if r["layer"] != "base":
            extra.append(f"layer={r['layer']}")
        tail = f"  [{'; '.join(extra)}]" if extra else ""
        print(f"{r['group']} {r['number']:>2} {r['id']:<16} {r['default']:<10} {r['summary']}{tail}")
    return 0


def target_problem(out: Path) -> str | None:
    from renderer.render import is_empty_or_bare_git_dir
    out = Path(out)
    if on_wsl() and WINDOWS_DRIVE.match(out.as_posix()):
        return (f"{out} is on the Windows drive. On Windows, an init-project project lives "
                "in the Linux home folder (for example ~/projects/<slug>).")
    if out.exists():
        if not out.is_dir():
            return f"{out} exists and is not a directory"
        if not is_empty_or_bare_git_dir(out):
            return f"{out} is not empty; init-project only writes into a new, empty, or bare-.git directory"
    probe = out
    while not probe.exists():
        if probe.parent == probe:
            break
        probe = probe.parent
    if not os.access(probe, os.W_OK | os.X_OK):
        return f"{out} is not writable (no write permission on {probe})"
    return None


def check_target(path: str) -> int:
    msg = target_problem(Path(path).expanduser().resolve())
    if msg:
        print(f"error: {msg}", file=sys.stderr)
        return 1
    print(f"OK: {Path(path).expanduser().resolve()} is new, empty (or bare .git), and writable")
    return 0


def _why_off(m, ans: dict) -> str:
    sel = ans["modules"]
    if m.status == "deferred":
        return "not available in this version"
    if m.id in sel["disable"]:
        return "listed in modules.disable"
    if sel["preset"] and sel["preset"] in m.off_in_presets:
        return f"preset {sel['preset']}"
    return "opt-in module, not enabled"


def check_answers(path: str, out: str | None = None, overlay: str | None = None) -> int:
    from renderer import render
    from renderer.answers import AnswersError, load_answers, warnings_for
    try:
        ans = load_answers(path, overlay_dir=overlay)
        if ans.get("overlay") and not overlay:
            raise render.RenderError(
                f"answers specify overlay {ans['overlay']!r}; pass --overlay to validate/render with it"
            )
        mods = render.load_modules(_templates(), _overlay_templates(overlay))
        on = render.resolve_enabled(mods, ans)
    except (AnswersError, render.RenderError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    by_id = {m.id: m for m in mods}
    ans_dir = Path(path).expanduser().resolve().parent
    print(json.dumps({
        "harness": ans["harness"],
        "harnesses": ans["harnesses"],
        "tiers": ans["tiers"],
        "tiers_by_harness": ans["tiers_by_harness"],
        "modules_on": sorted(i for i, v in on.items() if v and i != "core"),
        "modules_off": sorted(i for i, v in on.items() if not v),
        "modules_off_why": {i: _why_off(by_id[i], ans) for i, v in sorted(on.items()) if not v},
        "design_docs": len(ans["design_docs"]),
        "assumptions": len(ans["assumptions"]),
        "goals": len(ans["goals"]),
        "overlay": overlay or ans.get("overlay") or None,
        "warnings": warnings_for(ans, ans_dir, overlay_dir=overlay),
    }, indent=2))
    return 0


def _git(out: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(out), *args], capture_output=True, text=True, check=check)


def generator_version(root: Path | None = None, content_hash: str = "") -> str:
    from renderer.stamp import plugin_version
    root = (root or HERE.parents[2]).resolve()
    version = plugin_version(root)
    sha = ""
    try:
        top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True)
        if top.returncode == 0 and Path(top.stdout.strip()).resolve() == root:
            sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                                 capture_output=True, text=True).stdout.strip()
    except OSError:
        pass
    stamp = ", ".join(x for x in (f"content {content_hash[:12]}" if content_hash else "",
                                  f"commit {sha[:7]}" if sha else "") if x)
    return f"{version} ({stamp})" if stamp else version


def create(answers: str, out: Path, run_selftest: bool = True, overlay: str | None = None) -> int:
    from renderer import render
    from renderer.answers import AnswersError, read_answers, validate, warnings_for
    problems = preflight()
    if problems:
        for p in problems:
            print(f"preflight: {p}", file=sys.stderr)
        return 2
    msg = target_problem(out)
    if msg:
        print(f"error: {msg}", file=sys.stderr)
        return 1
    try:
        ans_path = Path(answers).expanduser().resolve()
        given = read_answers(ans_path)
        ans = validate(given, overlay_dir=overlay)
        if ans.get("overlay") and not overlay:
            raise render.RenderError(
                f"answers specify overlay {ans['overlay']!r}; refusing base-only render without --overlay"
            )
        for w in warnings_for(ans, ans_path.parent, overlay_dir=overlay):
            print(f"warning: {w}", file=sys.stderr)
        report = render.render_project(
            ans, out, _templates(), given,
            overlay_dir=overlay, design_doc_base=ans_path.parent,
        )
    except (AnswersError, render.RenderError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    base_stamp = report["generator"]["content_hash"].partition(":")[2]
    ov = report.get("overlay")
    if ov:
        commit_tag = ov["commit_tag"]
        ov_stamp = ov["content_hash"].partition(":")[2]
        trailers = [
            "-m", f"{ov['version_trailer']}: {ov['version']} (content {ov_stamp[:12]})",
            "-m", f"init-project version: {generator_version(content_hash=base_stamp)}",
        ]
    else:
        commit_tag = "init-project"
        trailers = ["-m", f"init-project version: {generator_version(content_hash=base_stamp)}"]

    if not (out / ".git").exists():
        _git(out, "init", "-q")
    _git(out, "add", "-A")
    ident = []
    if not _git(out, "config", "user.email", check=False).stdout.strip():
        ident = ["-c", f"user.name={ans['project']['owner']}", "-c", "user.email=owner@localhost"]
    r = subprocess.run(
        ["git", "-C", str(out), *ident, "commit", "-q", "-m",
         f"init: {ans['project']['name']} (generated by {commit_tag})", *trailers],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print(f"error: initial commit failed:\n{r.stderr}", file=sys.stderr)
        return 1

    if (out / "bin/setup-hooks").exists():
        r = subprocess.run([sys.executable, str(out / "bin/setup-hooks")], cwd=out,
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(f"warning: bin/setup-hooks failed:\n{r.stdout}{r.stderr}", file=sys.stderr)

    ok = True
    if run_selftest and (out / "bin/selftest").exists():
        r = subprocess.run([sys.executable, str(out / "bin/selftest")], cwd=out,
                           capture_output=True, text=True)
        print(r.stdout.rstrip())
        ok = r.returncode == 0
        if not ok:
            print(f"\nbin/selftest FAILED. Details: {out}/bin/selftest -v", file=sys.stderr)

    print(next_steps(ans, report, out))
    return 0 if ok else 1


def next_steps(ans: dict, report: dict, out: Path) -> str:
    harnesses = ans.get("harnesses") or [ans["harness"]]
    qout = shlex.quote(str(out))
    s = [f"\nCreated {ans['project']['name']} in {out}", "", "Next steps:"]
    if harnesses == ["codex"]:
        s.append(f"1. Start Codex inside the new project:\n       cd {qout} && codex")
        s.append("2. Trust the folder and run /hooks to trust the project's hooks.")
        ask = "type $getting-started"
    elif harnesses == ["antigravity"]:
        s.append(f"1. Open {out} in Google Antigravity or run:\n       cd {qout} && agy")
        s.append("2. Choose your strongest model (reviewers use `model: inherit`).")
        ask = 'say "run the getting-started skill"'
    elif len(harnesses) > 1:
        s.append(f"1. Start your agent inside {out} (Claude Code: `cd {qout} && claude`, Antigravity: `cd {qout} && agy`).")
        s.append("2. Trust the folder; in Antigravity choose your strongest model.")
        ask = 'type /getting-started (Claude Code) or say "run the getting-started skill" (Antigravity)'
    else:
        s.append(f"1. Start Claude Code inside the new project:\n       cd {qout} && claude")
        s.append("2. Trust the folder when prompted.")
        ask = "type /getting-started"
    s.append(f"3. Run {ask} to verify the session with bin/doctor and review docs/OWNER.md.")
    if report["hooks_skipped"]:
        s.append(f"\n{len(report['hooks_skipped'])} hook registration(s) skipped; see docs/init-report.json.")
    return "\n".join(s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list-modules", action="store_true")
    g.add_argument("--check-answers", metavar="ANSWERS")
    g.add_argument("--check-target", metavar="DIR")
    g.add_argument("--answers", metavar="ANSWERS")
    g.add_argument("--preflight", action="store_true")
    ap.add_argument("--json", action="store_true", help="with --list-modules")
    ap.add_argument("--out", help="with --answers (or --check-answers)")
    ap.add_argument("--overlay", help="optional domain overlay directory")
    ap.add_argument("--no-selftest", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--templates", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    global TEMPLATES
    TEMPLATES = a.templates
    if sys.version_info < MIN_PY:
        print(f"init-project needs Python >= 3.11 (this is {sys.version.split()[0]})", file=sys.stderr)
        return 2
    if a.preflight:
        problems = preflight()
        for p in problems:
            print(f"FAIL {p}")
        if not problems:
            print("PASS python3 >= 3.11 on PATH, git present")
        return 1 if problems else 0
    if a.list_modules:
        return list_modules(a.json, a.overlay)
    if a.check_answers:
        return check_answers(a.check_answers, a.out, a.overlay)
    if a.check_target:
        return check_target(a.check_target)
    if not a.out:
        ap.error("--answers needs --out")
    return create(a.answers, Path(a.out).expanduser().resolve(), not a.no_selftest, a.overlay)


if __name__ == "__main__":
    sys.exit(main())
