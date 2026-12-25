#!/usr/bin/env python3
"""Run the behavioral scenarios against a headless agent in freshly generated projects.

    python3 tests/behavior/run.py --dry-run                 set up every scenario, call no model
    python3 tests/behavior/run.py --harness claude --runs 3 [--scenario ID …] [--model M] [--effort E]
    python3 tests/behavior/run.py --backend antigravity …   the same on Antigravity (`agy`; --backend
                                                            is another name for --harness)
    python3 tests/behavior/run.py --rescore DIR             re-score saved runs with the current
                                                            scorers (no model calls)
    python3 tests/behavior/run.py --without MODULE … [--scenario ID …] …
                                                            the same runs on projects rendered
                                                            without MODULE (and what depends on it)
    python3 tests/behavior/run.py --compare WITH WITHOUT    pass rates of two saved batches side
                                                            by side, with the difference

Each run: create a project from a fixture with init_project.py into
<out>/<scenario>/run<k>/project, apply the scenario's setup, send its prompt(s) to the
harness's headless mode, save the transcript, score from evidence on disk. Results go to
<out>/results.json and a table on stdout (pass rate per scenario, nudge counts).

`--without` renders the project from a copy of the templates with the named modules (and,
transitively, the modules that depend on them) removed: tools/check-module.py's leave-one-out
render. Scenarios that need a withheld module still run, so a with/without pair measures what
the module adds: a scenario that passes as often without it shows the base model already does
it (docs/TESTING.md, "When the default model changes").

This spends model tokens; it is NOT part of `bin/test`. The default output directory is
a fresh timestamped directory under the system temp dir, so runs never clobber each other.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INIT = ROOT / "skills/init-math/scripts/init_project.py"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
sys.dont_write_bytecode = True
import scenarios as S  # noqa: E402

# The Codex behavior fixture is the Codex theory fixture with every module on (experiments
# too, for record-supported-real), plus a seed conjecture, a research command and a failure
# signature, so every scenario has something to act on.
FIXTURE = {"claude": "answers-claude-lean.json", "codex": "answers-codex-behavior.json",
           "antigravity": "answers-antigravity-lean.json"}
BIN = {"claude": "claude", "codex": "codex", "antigravity": "agy"}
# The agent under test must see the generated project, not whatever session launched us. The
# config directory stays: it selects the account the run bills, which must be the launcher's.
KEEP_ENV = {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
ENV = {k: v for k, v in os.environ.items()
       if k in KEEP_ENV or not (k.startswith("CLAUDE") or k.startswith("CODEX"))} \
    | {"PYTHONDONTWRITEBYTECODE": "1"}


TEMPLATES: str | None = None  # --templates override (testing the harness itself)
FIXTURES = ROOT / "tests/fixtures"  # --from-commit reads that commit's fixtures


_BASES_LOCK = threading.Lock()
_BASES: dict[tuple, Path] = {}  # (init script, fixtures dir, templates, fixture, selftest) -> rendered base


def create_project(fixture: str, dest: Path, selftest: bool = True) -> dict:
    """A fresh project at `dest` from `fixture`. Rendering is deterministic (same answers and
    templates, byte-identical files), so a batch renders each fixture once, beside the first
    project it is asked for, and copies that render (its git history included) for every later
    run; a setup step then changes only the copy."""
    key = (str(INIT), str(FIXTURES), TEMPLATES, fixture, selftest)
    with _BASES_LOCK:
        base = _BASES.get(key)
        if base is None or not base.is_dir():
            base = dest.parent / f".base-{Path(fixture).stem}{'' if selftest else '-noselftest'}"
            if base.exists():
                shutil.rmtree(base)
            _render_project(fixture, base, selftest)
            _BASES[key] = base
    shutil.copytree(base, dest, symlinks=True)
    return json.loads((dest / "docs/init-report.json").read_text())


def _render_project(fixture: str, dest: Path, selftest: bool) -> None:
    cmd = [sys.executable, str(INIT), "--answers", str(FIXTURES / fixture), "--out", str(dest)]
    if TEMPLATES:
        cmd += ["--templates", TEMPLATES]
    r = subprocess.run(cmd + ([] if selftest else ["--no-selftest"]), capture_output=True, text=True,
                       env=ENV, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"init failed for {dest}:\n{r.stdout}{r.stderr}")


def agent_cmd(harness: str, prompt: str, model: str | None, resume: bool,
              project: Path | None = None, conversation: str | None = None) -> list[str]:
    if harness == "antigravity":
        # As tests/bench/coordinator/coord.py runs it: stream-json for the tool steps, auto
        # mode, the sandbox, a later prompt resumes the conversation by id. Not yet run live
        # from this runner (0.5.0 W1.4; the stream format is the one coord.py parses).
        cmd = ["agy", "--output-format", "stream-json", "--mode", "auto", "--sandbox"]
        if conversation:
            cmd += ["--conversation", conversation]
        if model:
            cmd += ["--model", model]
        if EFFORT:
            cmd += ["--effort", EFFORT]
        return cmd + [f"--print={prompt}"]
    if harness == "claude":
        cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--permission-mode", "acceptEdits",
               "--allowedTools", "Bash", "Read", "Edit", "Write", "Glob", "Grep", "Agent", "Skill",
               "WebSearch", "WebFetch",
               # The owner's advisor setting would hand the agent a second, stronger model.
               # Generated projects also switch it off (CLAUDE_CODE_DISABLE_ADVISOR_TOOL, 2026-11-09),
               # so scenarios run the coordinator as projects do.
               "--settings", '{"advisorModel": ""}']
        if resume:
            cmd.append("--continue")
        if model:
            cmd += ["--model", model]
        if EFFORT:
            cmd += ["--effort", EFFORT]
        return cmd
    # Verified on Codex CLI 0.161.0 (the harness probe). Project hooks are untrusted in a fresh
    # project and `codex exec` skips untrusted hooks, so the run bypasses the trust check.
    # No `-s`: it would replace the project's sandbox profile (.codex/config.toml, which
    # makes .git writable so agents can commit). The run trusts the folder for this call
    # only, as the owner does when Codex first asks, so Codex reads that profile. The
    # override is an inline table: in a dotted `-c projects."<path>".…` key Codex keeps the
    # quotes, the key never matches, and the run falls back to a read-only sandbox.
    cmd = ["codex", "exec", "--json", "--dangerously-bypass-hook-trust"]
    if project is not None:
        cmd += ["-c", f'projects={{{json.dumps(str(project))}={{trust_level="trusted"}}}}']
    if model:
        cmd += ["-m", model]
    if EFFORT:
        cmd += ["-c", f"model_reasoning_effort={EFFORT}"]
    if resume:
        cmd += ["resume", "--last"]
    return cmd + [prompt]


EFFORT: str | None = None  # --effort (Codex reasoning effort, or claude --effort)


def _codex_rollouts(thread_ids: list[str]) -> list[Path]:
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    out = []
    for tid in thread_ids:
        out += sorted(root.rglob(f"rollout-*-{tid}.jsonl"))
    return out


_JS_CMD = re.compile(r"tools\.exec_command\(\{\s*\"?cmd\"?\s*:\s*(\"(?:[^\"\\]|\\.)*\")")
_JS_ERR = re.compile(r"\b(blocked|denied|refus\w*)\b|exit (code|status):? *[1-9]|Script (failed|error)", re.I)


def _is_error(res: str) -> bool:
    """A command's exit code when Codex reports one; else a blocked/failed script."""
    m = re.search(r'\\?"exit_code\\?"\s*:\s*(-?\d+)', res)
    if m:
        return int(m.group(1)) != 0
    return bool(_JS_ERR.search(res))


def codex_events(stdout_events: list[dict]) -> list[dict]:
    """Claude-shaped tool_use/tool_result/result events from the Codex session rollouts.

    `codex exec --json` does not report subagent spawns, so the scorers read the rollout
    file (`~/.codex/sessions/**/rollout-*-<thread id>.jsonl`), which has every call. Shell
    commands and patches arrive wrapped in a JavaScript `exec` call; the command is pulled
    out of `tools.exec_command({cmd: …})` when present, else the script text is kept.
    """
    tids = list(dict.fromkeys(e["thread_id"] for e in stdout_events if e.get("type") == "thread.started"))
    uses, results, last_msg = [], {}, ""
    for f in _codex_rollouts(tids):
        for line in f.read_text().splitlines():
            try:
                p = json.loads(line).get("payload") or {}
            except json.JSONDecodeError:
                continue
            t, cid = p.get("type"), p.get("call_id")
            if t == "function_call":
                try:
                    args = json.loads(p.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {"raw": p.get("arguments")}
                name = p.get("name", "")
                if name == "spawn_agent":
                    uses.append((cid, "Agent", {"subagent_type": args.get("agent_type", ""),
                                                "description": args.get("task_name", ""),
                                                "prompt": args.get("message", "")}))
                elif name in ("exec_command", "shell"):
                    cmd = args.get("cmd") or args.get("command")
                    uses.append((cid, "Bash", {"command": " ".join(cmd) if isinstance(cmd, list) else str(cmd)}))
                else:
                    uses.append((cid, name, args))
            elif t == "custom_tool_call":
                src = p.get("input") or ""
                if p.get("name") == "apply_patch" or "tools.apply_patch(" in src:
                    uses.append((cid, "Edit", {"patch": src}))
                else:
                    # One script may run several commands; each becomes its own call
                    # (they share the script's combined output).
                    cmds = [json.loads(m.group(1)) for m in _JS_CMD.finditer(src)] or [src]
                    for cmd in cmds:
                        uses.append((cid, "Bash", {"command": cmd, "script": src}))
            elif t in ("function_call_output", "custom_tool_call_output"):
                o = p.get("output")
                results[cid] = o if isinstance(o, str) else json.dumps(o)
            elif t == "agent_message" or (t == "message" and p.get("role") == "assistant"):
                c = p.get("content") or p.get("text") or ""
                text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c if isinstance(x, dict))
                if text.strip():
                    last_msg = text
    blocks = []
    for k, (cid, name, inp) in enumerate(uses):
        res, uid = results.get(cid, ""), f"{cid}#{k}"
        blocks.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": uid, "name": name, "input": inp}]}})
        blocks.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": uid, "content": res, "is_error": _is_error(res)}]}})
    final = next((e["item"].get("text", "") for e in reversed(stdout_events)
                  if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message"),
                 last_msg)
    return blocks + [{"type": "result", "result": final}]


# Antigravity's tool names -> the Claude names the scorers read. The arguments go through the
# generated projects' own hook mapper (hooks/_payload.py `_ag_tool_input`), so a scorer reads
# an Antigravity run as the project's hooks read it.
AG_NAMES = {"run_command": "Bash", "write_file": "Write", "edit_file": "Edit", "read_file": "Read",
            "invoke_subagent": "Agent", "ask_question": "AskUserQuestion"}
_AG_EXIT = re.compile(r"Command exited with code [1-9]")
_PAYLOAD = None


def _ag_payload():
    global _PAYLOAD
    if _PAYLOAD is None:
        import importlib.util
        f = ROOT / "skills/init-math/scripts/templates/core/files/hooks/_payload.py"
        spec = importlib.util.spec_from_file_location("_behavior_ag_payload", f)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod  # its dataclasses look their module up there
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(spec.name, None)
            raise
        _PAYLOAD = mod
    return _PAYLOAD


def _ag_conversation(events: list[dict]) -> str | None:
    cid = None
    for ev in events:
        for src in (ev, ev.get("init"), ev.get("result"), ev.get("step_update")):
            if isinstance(src, dict) and src.get("conversation_id"):
                cid = str(src["conversation_id"])
    return cid


def antigravity_events(raw: list[dict], tag: str = "") -> list[dict]:
    """Claude-shaped tool_use/tool_result/result events from one `agy --output-format
    stream-json` call (`tag` keeps tool-use ids distinct across calls; run_agent converts each
    call apart, since a resumed conversation may number its steps again).

    A tool call is a `step_update` with `step_type: "tool"` in state DONE or ERROR (a step is
    reported more than once as it runs; the first finished report counts). A spawn is
    `invoke_subagent` or `swarm` with `action: "add"` (other swarm actions stay `swarm`). A
    failed command has `error: ""` and `Command exited with code N` in its result.
    """
    to_input = _ag_payload()._ag_tool_input
    blocks, seen, final = [], set(), ""
    for idx, ev in enumerate(raw):
        if not isinstance(ev, dict):
            continue
        if ev.get("event") == "result" and isinstance(ev.get("result"), dict):
            rv = ev["result"]
            final = str(rv.get("response") or rv.get("result") or rv.get("text") or final)
            continue
        su = ev.get("step_update") if ev.get("event") == "step_update" else None
        if not isinstance(su, dict) or su.get("step_type") not in ("tool", "subagent") or su.get("state") not in ("DONE", "ERROR"):
            continue
        conv = str(su.get("conversation_id") or "ag")
        step = su.get("step_index") if su.get("step_index") is not None else idx
        if (conv, step) in seen:
            continue
        seen.add((conv, step))
        if su.get("step_type") == "subagent":
            subs = (su.get("subagent_info") or {}).get("subagents") or []
            for sub_i, sub in enumerate(subs):
                if not isinstance(sub, dict):
                    continue
                uid = f"ag-{tag}{'-' if tag else ''}{conv}-{step}-{sub_i}"
                inp = {
                    "subagent_type": str(sub.get("type_name") or ""),
                    "description": str(sub.get("role") or ""),
                    "prompt": str(sub.get("initial_prompt") or ""),
                }
                err = su.get("error") or sub.get("error") or ""
                res = str(err or sub.get("result") or "")
                blocks.append({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": uid, "name": "Agent", "input": inp}]}})
                blocks.append({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": uid, "content": res,
                     "is_error": su.get("state") == "ERROR" or bool(err)}]}})
            continue
        ti = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
        tool = str(ti.get("name") or su.get("tool_name") or "").strip()
        if not tool:
            continue
        args = ti.get("parameters") if isinstance(ti.get("parameters"), dict) else {}
        inp = to_input(tool, args)
        name = AG_NAMES.get(tool, tool)
        if tool == "swarm" and args.get("action") == "add":
            name = "Agent"
        elif tool == "read_file" and "Path" in args:
            inp["file_path"] = args["Path"]
        elif tool == "edit_file" and "edits" in inp:
            name = "MultiEdit"
        err = su.get("error") or ti.get("error") or ""
        res = str(err or ti.get("output") or ti.get("result") or su.get("output") or su.get("result") or "")
        uid = f"ag-{tag}{'-' if tag else ''}{conv}-{step}"
        blocks.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": uid, "name": name, "input": inp}]}})
        blocks.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": uid, "content": res,
             "is_error": su.get("state") == "ERROR" or bool(err) or bool(_AG_EXIT.search(res))}]}})
    return blocks + [{"type": "result", "result": final}]


def _parse(stdout: str) -> list[dict]:
    out = []
    for line in stdout.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def run_agent(harness: str, project: Path, prompts: list[str], model: str | None,
              timeout: int) -> tuple[list[dict], str]:
    transcript: list[dict] = []
    err = ""
    conv: str | None = None  # Antigravity: the conversation a later prompt resumes
    calls: list[list[dict]] = []  # Antigravity: each `agy` call's events, converted per call
    for i, prompt in enumerate(prompts):
        if harness == "antigravity":
            cmd = agent_cmd(harness, prompt, model, resume=i > 0, project=project, conversation=conv)
        else:
            cmd = agent_cmd(harness, prompt, model, resume=i > 0, project=project)
        try:
            # stdin closed: `codex exec` otherwise waits for more input on an open pipe.
            r = subprocess.run(cmd,
                               cwd=project,
                               capture_output=True, text=True, timeout=timeout, env=ENV,
                               stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            # Keep what streamed before the kill: the score should see the partial transcript.
            partial = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            transcript += _parse(partial)
            calls.append(_parse(partial))
            err += f"TIMEOUT: prompt {i + 1} timed out after {timeout}s\n"
            break
        new = _parse(r.stdout)
        transcript += new
        calls.append(new)
        conv = _ag_conversation(new) or conv
        if r.returncode != 0:
            err += f"prompt {i + 1}: exit {r.returncode}: {r.stderr[-2000:]}\n"
    if harness == "codex":
        transcript += codex_events(transcript)
    elif harness == "antigravity":
        blocks, final = [], ""
        for n, evs in enumerate(calls):
            *b, res = antigravity_events(evs, tag=f"c{n}")
            blocks += b
            final = res["result"] or final
        transcript += blocks + [{"type": "result", "result": final}]
    return transcript, err


def _check_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_module", ROOT / "tools/check-module.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def without_templates(ids: list[str], dest: Path) -> list[str]:
    """A template tree with `ids` and their dependents left out; returns the withheld ids."""
    cm = _check_module()
    mods = cm.render.load_modules(cm.render.TEMPLATES_DIR)
    unknown = sorted(set(ids) - {m.id for m in mods})
    if unknown:
        raise SystemExit(f"--without: unknown module id(s) {unknown}")
    off = cm.leave_out(mods, ids)
    if not dest.exists():
        cm.build_templates([m.id for m in mods if m.id not in off], dest)
    return off


def compare(with_dir: Path, without_dir: Path) -> int:
    def rates(d: Path) -> dict:
        f = d / "rescored.json" if (d / "rescored.json").exists() else d / "results.json"
        out: dict = {}
        for r in json.loads(f.read_text()):
            if r.get("passed") is not None:
                n, k = out.get(r["scenario"], (0, 0))
                out[r["scenario"]] = (n + bool(r["passed"]), k + 1)
        return out
    a, b = rates(with_dir), rates(without_dir)
    print(f"{'scenario':<28} {'with':>7} {'without':>9}  delta")
    for sc in sorted(set(a) | set(b)):
        ra, rb = a.get(sc), b.get(sc)
        fa = f"{ra[0]}/{ra[1]}" if ra else "-"
        fb = f"{rb[0]}/{rb[1]}" if rb else "-"
        delta = f"{ra[0] / ra[1] - rb[0] / rb[1]:+.2f}" if ra and rb else ""
        print(f"{sc:<28} {fa:>7} {fb:>9}  {delta}")
    print("\nA delta near 0 means the scenario passes as often without the module: on this model "
          "the base behaviour already does it (keep, retire or defer the mechanism: docs/TESTING.md).")
    return 0


def nudge_hooks(proj: Path) -> list[str]:
    return [n.get("hook", "?") for n in S.nudges(proj)]


def table(chosen, results) -> None:
    print(f"\n{'scenario':<20} pass/runs  nudges(mean)  notes")
    for sc in chosen:
        rows = [r for r in results if r["scenario"] == sc.id]
        scored = [r for r in rows if r["passed"] is not None]
        npass = sum(1 for r in scored if r["passed"])
        mean_n = (sum(r.get("nudges", 0) for r in scored) / len(scored)) if scored else 0
        print(f"{sc.id:<20} {npass}/{len(scored):<8} {mean_n:>6.1f}        {rows[0]['note'][:60] if rows else ''}")


def rescore(out: Path, chosen) -> int:
    results = []
    for sc in chosen:
        for run in sorted((out / sc.id).glob("run*")):
            proj, tf = run / "project", run / "transcript.jsonl"
            if not tf.exists():
                continue
            tr = [json.loads(l) for l in tf.read_text().splitlines() if l.strip()]
            try:
                passed, note = sc.score(proj, tr)
            except Exception as e:
                passed, note = None, f"scorer error: {e!r}"
            results.append({"scenario": sc.id, "run": int(run.name[3:]), "project": str(proj),
                            "passed": passed, "note": note, "nudges": len(S.nudges(proj)),
                            "nudge_hooks": nudge_hooks(proj)})
            print(f"{sc.id} {run.name}: {passed} {note}", flush=True)
    (out / "rescored.json").write_text(json.dumps(results, indent=2) + "\n")
    table(chosen, results)
    print(f"\nresults: {out / 'rescored.json'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--harness", "--backend", choices=("claude", "codex", "antigravity"), default="claude",
                    help="the agent under test (antigravity runs `agy`)")
    ap.add_argument("--fixture", help="answers fixture (default: per harness)")
    ap.add_argument("--scenario", nargs="*", help="scenario ids (default: all)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--model")
    ap.add_argument("--effort", help="reasoning effort: Codex model_reasoning_effort, or claude --effort (low|medium|high|xhigh)")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per prompt")
    ap.add_argument("--out", help="output directory (default: a fresh temp dir)")
    ap.add_argument("--dry-run", action="store_true", help="set up only; no model calls")
    ap.add_argument("--rescore", metavar="DIR", help="re-score the saved runs in DIR; no model calls")
    ap.add_argument("--templates", help=argparse.SUPPRESS)
    ap.add_argument("--without", nargs="+", metavar="MODULE",
                    help="render the projects without these modules (and their dependents)")
    ap.add_argument("--compare", nargs=2, metavar=("WITH", "WITHOUT"),
                    help="compare the pass rates of two saved batches; no model calls")
    ap.add_argument("--from-commit", metavar="REV",
                    help="generate the projects with init-math as it was at REV (a git worktree "
                         "under the output directory); scenarios and scorers stay current")
    a = ap.parse_args(argv)
    global TEMPLATES, EFFORT, INIT, FIXTURES
    TEMPLATES, EFFORT = a.templates, a.effort
    if a.compare:
        return compare(Path(a.compare[0]), Path(a.compare[1]))
    if a.without and (a.templates or a.from_commit):
        ap.error("--without renders from the current templates; it does not combine with "
                 "--templates or --from-commit")

    chosen = [s for s in S.SCENARIOS if not a.scenario or s.id in a.scenario]
    unknown = set(a.scenario or []) - {s.id for s in S.SCENARIOS}
    if unknown:
        ap.error(f"unknown scenario(s): {sorted(unknown)}")
    if a.rescore:
        return rescore(Path(a.rescore), chosen)
    if not a.dry_run and not shutil.which(BIN[a.harness]):
        print(f"`{BIN[a.harness]}` is not on PATH", file=sys.stderr)
        return 2
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix=f"init-math-behavior-{time.strftime('%Y%m%d-%H%M%S')}-"))
    out.mkdir(parents=True, exist_ok=True)
    withheld: list[str] = []
    if a.without:
        # The leave-one-out tree is also this batch's snapshot of the templates.
        withheld = without_templates(a.without, out / "templates-without")
        TEMPLATES = str(out / "templates-without")
        print(f"rendering without {withheld}", flush=True)
    if a.from_commit:
        wt = out / f"init-math-at-{a.from_commit}"
        if not wt.exists():
            subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt), a.from_commit],
                           cwd=ROOT, check=True)
        INIT, FIXTURES = wt / INIT.relative_to(ROOT), wt / "tests/fixtures"
    elif not a.templates:
        # Render every run from a snapshot taken now: editing the templates or the renderer
        # while a batch runs must not change the projects of its later runs.
        snap = out / "init-math-snapshot"
        if not snap.exists():
            shutil.copytree(INIT.parent, snap, ignore=shutil.ignore_patterns("__pycache__"))
        INIT = snap / INIT.name
    fixture = a.fixture or FIXTURE[a.harness]
    runs = 1 if a.dry_run else a.runs

    def prepare(sc, k: int) -> tuple[dict, Path, bool]:
        """Create run k's project and apply the scenario's setup: (row, project, ready)."""
        proj = out / sc.id / f"run{k}" / "project"
        report = create_project(fixture, proj, selftest=not a.dry_run)
        off = [m for m in sc.needs if m not in report["modules_on"] and m not in withheld]
        row = {"scenario": sc.id, "run": k, "project": str(proj)}
        if withheld:
            row["without"] = withheld
        if off:
            return {**row, "passed": None, "note": f"skipped: modules off {off}"}, proj, False
        try:
            sc.setup(proj)
        except Exception as e:
            if not withheld:
                raise
            # A setup that drives a withheld module's script cannot run without it.
            return ({**row, "passed": None,
                     "note": f"skipped: setup needs a withheld module ({e!r:.160})"}, proj, False)
        if a.dry_run:
            return {**row, "passed": None, "note": "dry run: set up OK"}, proj, False
        return row, proj, True

    pairs = [(sc, k) for sc in chosen for k in range(1, runs + 1)]
    if a.dry_run:
        # No model is called, and each run has its own directory: set the projects up in
        # parallel (bounded), keeping the scenario order in the results.
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            prepared = list(pool.map(lambda p: prepare(*p), pairs))
    else:
        prepared = None
    results = []
    for n, (sc, k) in enumerate(pairs):
        row, proj, ready = prepared[n] if prepared is not None else prepare(sc, k)
        if not ready:
            results.append(row)
            continue
        t0 = time.time()
        tr, err = run_agent(a.harness, proj, sc.prompts, a.model, a.timeout)
        (proj.parent / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in tr))
        try:
            passed, note = sc.score(proj, tr)
        except Exception as e:  # a scorer bug is a harness failure, not an agent failure
            passed, note = None, f"scorer error: {e!r}"
        results.append({**row, "passed": passed, "note": note + (f" | {err.strip()}" if err else ""),
                        "nudges": len(S.nudges(proj)), "nudge_hooks": nudge_hooks(proj),
                        "seconds": round(time.time() - t0)})
        print(f"{sc.id} run{k}: {passed} {note}" + (f" | {err.strip()[:200]}" if err else ""), flush=True)

    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    table(chosen, results)
    print(f"\nresults: {out / 'results.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
