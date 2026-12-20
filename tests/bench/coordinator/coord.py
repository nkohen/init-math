#!/usr/bin/env python3
"""The coordinator-effort bench: run one arm (a coordinator effort level) over the tasks.

    python3 tests/bench/coordinator/coord.py --dry-run [--out DIR]       set up every task, score an
                                                                          empty transcript; no model calls
    python3 tests/bench/coordinator/coord.py --arm high|medium [--replicates 3] [--task ID ...]
                                             [--model M] [--compaction compact|fresh] [--out DIR]
    python3 tests/bench/coordinator/coord.py --rescore DIR/ARM            re-score saved runs; no model calls

Not a unit test: every real run spends
model calls (weekly quota), so `bin/test` never discovers it. The projects, the headless
command (`claude -p`, stream-json, the advisor off, pinned `--model` and `--effort`) and the
transcript reading are the behaviour scenarios' (tests/behavior/run.py, scenarios.py).

One arm per invocation, so `/usage` is read before and after each arm (`--usage-cmd`, default
`claude -p /usage`, saved raw in the arm's folder). Runs go replicate by replicate, every task in
each, so an arm stopped at a usage limit leaves a balanced partial set; rerunning the same
command resumes it (finished runs are kept). Exit 3: stopped at a usage limit.

Output: DIR/ARM/<task>/rep<k>/{project, transcript.jsonl, row.json}, DIR/ARM/results.jsonl and
DIR/ARM/summary.json. `ladder.py DIR` composes the arms offline.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tests/behavior"))
sys.path.insert(0, str(ROOT / "tests/bench"))
sys.dont_write_bytecode = True
import coord_tasks as T  # noqa: E402
import run as R  # noqa: E402  tests/behavior/run.py (owned by L3: imported, never edited here)
import bench as B  # noqa: E402  tests/bench/bench.py: usage_of, LIMIT

ARMS = {
    "high": "high",
    "medium": "medium",
    "sonnet-high": "high",
    "sonnet-medium": "medium",
}  # the registered arms; --effort runs another level
ARM_MODELS = {
    "sonnet-high": "claude-sonnet-5-5",
    "sonnet-medium": "claude-sonnet-5-5",
}
MODEL = "claude-opus-5-5"  # the coordinator's model in generated Claude projects (`"model": "opus"`)
MODEL_AG = "antigravity"


def resolve_arm(arm: str | None, effort: str | None, model: str | None,
                backend: str = "claude") -> tuple[str, str, str]:
    """Return `(arm_label, effort, effective_model)` for CLI flags."""
    eff = effort or ARMS.get(arm or "", "")
    if model is not None:
        eff_model = model
    elif arm in ARM_MODELS:
        eff_model = ARM_MODELS[arm]
    elif backend == "antigravity":
        eff_model = MODEL_AG
    else:
        eff_model = MODEL
    label = arm or (f"effort-{eff}" if eff else "custom")
    return label, eff, eff_model


# ---- metrics ----------------------------------------------------------------------------

def usage_metrics(tr: list[dict]) -> dict:
    """Calls and cost from the transcript's usage fields, coordinator and subagents apart.

    A call is one API request (one assistant message id; stream-json repeats the usage on
    each content block of a message). Its context is input + cache reads + cache writes; the
    registered cost is calls x context plus output, i.e. the sum over calls of context +
    output, in tokens. Subagent rows appear only when the CLI streams them
    (`parent_tool_use_id` set); `model_usage` (from the result events) has every model's
    totals either way, and `api_usd` the CLI's API-price figure.
    """
    msgs: dict[str, tuple] = {}
    for e in tr:
        if e.get("type") != "assistant":
            continue
        m = e.get("message") or {}
        if isinstance(m, dict) and m.get("id") and isinstance(m.get("usage"), dict):
            msgs[m["id"]] = ("subagent" if e.get("parent_tool_use_id") else "coordinator", m["usage"])
    out: dict = {}
    for role in ("coordinator", "subagent"):
        us = [u for r, u in msgs.values() if r == role]
        ctx = sum((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                  + (u.get("cache_creation_input_tokens") or 0) for u in us)
        outp = sum(u.get("output_tokens") or 0 for u in us)
        out[role] = {"calls": len(us), "context": ctx, "output": outp, "cost_tokens": ctx + outp,
                     "cache_read": sum(u.get("cache_read_input_tokens") or 0 for u in us)}
    results = [e for e in tr if e.get("type") == "result"]
    out["api_usd"] = round(sum(e.get("total_cost_usd") or 0 for e in results), 4)
    out["num_turns"] = sum(e.get("num_turns") or 0 for e in results)
    out["model_usage"] = B.usage_of(*results)
    rl = [e for e in tr if e.get("type") == "rate_limit_event"]
    out["rate_limit_last"] = rl[-1].get("rate_limit_info", rl[-1]) if rl else None
    out["tool_calls"] = len(T.evidence(tr).calls)
    return out


PCT = re.compile(r"^[ \t]*(?P<label>[^\n%]*?[A-Za-z)][^\n%]*?)[\s:|-]*(?P<pct>\d{1,3}(?:\.\d+)?)\s*%", re.M)


def read_usage(cmd: str, dest: Path) -> dict:
    """The `/usage` hook: run `cmd` (default `claude -p /usage`, which reads the account's
    window shares without a model call), keep its raw text, and parse every "<label> N%"."""
    if not cmd:
        return {"skipped": True}
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120, env=R.ENV,
                           stdin=subprocess.DEVNULL)
        raw = r.stdout + (("\n[stderr]\n" + r.stderr) if r.stderr.strip() else "")
    except subprocess.TimeoutExpired:
        raw = "[timeout]"
    dest.write_text(raw)
    return {"raw_file": dest.name, "percent": {m.group("label").strip(" :-|"): float(m.group("pct"))
                                               for m in PCT.finditer(raw)},
            "read_at": time.strftime("%Y-%m-%dT%H:%M:%S")}


# ---- running ----------------------------------------------------------------------------

def agy_events(res: dict, model: str) -> list[dict]:
    """Normalize one `bench.agy()` result dict into Claude-shaped transcript events."""
    events: list[dict] = []
    raw_events = res.get("events")
    if isinstance(raw_events, list) and raw_events:
        seen_steps: set[tuple[str, int]] = set()
        for idx, ev in enumerate(raw_events):
            if not isinstance(ev, dict) or ev.get("event") != "step_update":
                continue
            su = ev.get("step_update")
            if not isinstance(su, dict):
                continue
            state = str(su.get("state") or "")
            if state not in ("DONE", "ERROR"):
                continue
            conv = str(su.get("conversation_id") or res.get("conversation_id") or "ag")
            step_idx = int(su.get("step_index") if su.get("step_index") is not None else idx)
            key = (conv, step_idx)
            if key in seen_steps:
                continue
            seen_steps.add(key)
            stype = su.get("step_type")
            if stype == "tool":
                ti = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                tname = str(ti.get("name") or su.get("tool_name") or "").strip()
                params = ti.get("parameters") if isinstance(ti.get("parameters"), dict) else {}
                if tname:
                    call_id = f"ag-t-{conv}-{step_idx}"
                    events.append({
                        "type": "assistant",
                        "message": {
                            "id": f"ag-tool-{conv}-{step_idx}",
                            "model": model,
                            "content": [{"type": "tool_use", "id": call_id, "name": tname, "input": params}],
                        },
                    })
                    err_val = su.get("error") or ti.get("error")
                    if state == "ERROR" or err_val:
                        events.append({
                            "type": "user",
                            "message": {
                                "content": [{"type": "tool_result", "tool_use_id": call_id,
                                             "is_error": True, "content": str(err_val or "tool error")}],
                            },
                        })
            elif stype == "agent_response" and isinstance(su.get("usage"), dict):
                u = su["usage"]
                events.append({
                    "type": "assistant",
                    "message": {
                        "id": f"ag-{conv}-{step_idx}",
                        "model": model,
                        "usage": {
                            "input_tokens": u.get("input_tokens") or 0,
                            "output_tokens": u.get("output_tokens") or 0,
                            "cache_read_input_tokens": u.get("cache_read_tokens") or 0,
                            "cache_creation_input_tokens": u.get("cache_creation_tokens") or 0,
                        },
                        "content": [],
                    },
                })
    else:
        u = res.get("usage") if isinstance(res.get("usage"), dict) else {}
        if u:
            events.append({
                "type": "assistant",
                "message": {
                    "id": f"ag-{len(events)}-{int(time.time() * 1000)}",
                    "model": model,
                    "usage": {
                        "input_tokens": u.get("input_tokens") or 0,
                        "output_tokens": u.get("output_tokens") or 0,
                        "cache_read_input_tokens": u.get("cache_read_tokens") or 0,
                        "cache_creation_input_tokens": u.get("cache_creation_tokens") or 0,
                    },
                    "content": [],
                },
            })
    events.append({
        "type": "result",
        "result": res.get("result", ""),
        "modelUsage": res.get("modelUsage") or {},
        "total_cost_usd": res.get("total_cost_usd") or 0,
        "num_turns": res.get("num_turns") or 1,
    })
    return events


def run_segments(task: T.Task, proj: Path, model: str, timeout: int, compaction: str,
                 backend: str = "claude", effort: str = "") -> tuple[list, str]:
    """Send the task's segments in one session. Segment 0 starts it; later segments resume it
    (`--continue`, as run.py does for a scenario's later prompts). A compact segment sends
    `/compact`; under `--compaction fresh` it is replaced by a new session (no `--continue`)
    and a BREAK marker in the transcript."""
    tr: list[dict] = []
    err = ""
    if backend == "antigravity":
        base_extra = ["--output-format", "stream-json", "--mode", "auto"] + (
            ["--model", model] if model and model != MODEL_AG else []
        )
        conv_id: str | None = None
        for k, seg in enumerate(task.segments):
            if seg.compact and compaction == "fresh":
                tr.append(dict(T.BREAK))
                conv_id = None
                continue
            stop = False
            for prompt in seg.prompts:
                call_extra = base_extra + (["--conversation", conv_id] if conv_id else [])
                res = B.agy(prompt, proj, call_extra, timeout=timeout, effort=effort)
                conv_id = res.get("conversation_id") or conv_id
                tr.extend(agy_events(res, model))
                if res.get("error"):
                    err += str(res["error"]) + "\n"
                    if res["error"] in ("timeout", "usage limit"):
                        stop = True
                        break
            if stop:
                break
            if k in task.between:
                task.between[k](proj)
        return tr, err

    orig = R.agent_cmd
    fresh_next = False
    try:
        for k, seg in enumerate(task.segments):
            if seg.compact and compaction == "fresh":
                tr.append(dict(T.BREAK))
                fresh_next = True
                continue
            resume_first = k > 0 and not fresh_next
            fresh_next = False
            # run_agent resumes every prompt after its first; a resumed segment resumes its first too.
            R.agent_cmd = (lambda h, p, m, resume, project=None, _o=orig, _r=resume_first:
                           _o(h, p, m, resume or _r, project))
            t, e = R.run_agent("claude", proj, seg.prompts, model, timeout)
            tr += t
            err += e
            R.agent_cmd = orig
            if e and ("TIMEOUT" in e or limited(t)):
                break
            if k in task.between:
                task.between[k](proj)
    finally:
        R.agent_cmd = orig
    return tr, err


def limited(tr: list[dict]) -> bool:
    return any(e.get("type") == "result" and B.LIMIT.search(str(e.get("result", ""))[:400]) for e in tr)


def render_base(out: Path, selftest: bool, backend: str = "claude") -> Path:
    """Render the fixture once (from a snapshot of init-math taken now, as run.py does); every
    run copies it, so all runs of an arm start from byte-identical projects."""
    snap = out / "init-math-snapshot"
    if not snap.exists():
        shutil.copytree(R.INIT.parent, snap, ignore=shutil.ignore_patterns("__pycache__"))
    R.INIT = snap / R.INIT.name
    base = out / ("base-project-ag" if backend == "antigravity" else "base-project")
    fixture = T.FIXTURE_AG if backend == "antigravity" else T.FIXTURE
    if not base.exists():
        R.create_project(str(fixture), base, selftest=selftest)
    return base


def family_summary(rows: list[dict]) -> dict:
    out = {}
    for fam in T.FAMILIES:
        vals = [v for r in rows if r["family"] == fam and r.get("valid", True) and not r.get("error")
                for k, v in r["clauses"].items() if not k.startswith("_") and v is not None]
        out[fam] = {"clauses_scored": len(vals), "passed": sum(vals),
                    "pass_rate": round(sum(vals) / len(vals), 4) if vals else None}
    return out


def summarise(rows: list[dict], tasks: list[T.Task] | None = None) -> dict:
    ok = [r for r in rows if not r.get("error")]
    per_task = {}
    for t in (tasks if tasks is not None else T.ALL_TASKS):
        rs = [r for r in ok if r["task"] == t.id]
        if rs:
            per_task[t.id] = {"runs": len(rs),
                              "coordinator_calls_mean": round(sum(r["metrics"]["coordinator"]["calls"] for r in rs) / len(rs), 1),
                              "coordinator_cost_tokens_mean": round(sum(r["metrics"]["coordinator"]["cost_tokens"] for r in rs) / len(rs)),
                              "clause_pass": {c.id: sum(1 for r in rs if r["clauses"].get(c.id)) for c in t.clauses}}
    tot = lambda role, k: sum(r["metrics"][role][k] for r in ok)  # noqa: E731
    return {"runs": len(rows), "errors": len(rows) - len(ok), "families": family_summary(ok),
            "coordinator": {k: tot("coordinator", k) for k in ("calls", "context", "output", "cost_tokens")},
            "subagent": {k: tot("subagent", k) for k in ("calls", "context", "output", "cost_tokens")},
            "api_usd": round(sum(r["metrics"]["api_usd"] for r in ok), 2), "per_task": per_task}


def print_table(rows: list[dict], tasks: list[T.Task] | None = None) -> None:
    print(f"\n{'task':<26} {'family':<7} runs  clauses passed   coord calls (mean)")
    for t in (tasks if tasks is not None else T.ALL_TASKS):
        rs = [r for r in rows if r["task"] == t.id and not r.get("error")]
        if not rs:
            continue
        vals = [v for r in rs for k, v in r["clauses"].items() if not k.startswith("_") and v is not None]
        calls = sum(r["metrics"]["coordinator"]["calls"] for r in rs) / len(rs)
        print(f"{t.id:<26} {t.family:<7} {len(rs):>4}  {sum(vals):>3}/{len(vals):<11} {calls:>8.1f}")
    for fam, s in family_summary(rows).items():
        print(f"family {fam}: {s['passed']}/{s['clauses_scored']} clauses")


def row_for(task: T.Task, arm: str, effort: str, model: str, k: int, proj: Path, tr: list, err: str,
            seconds: int | None, compaction: str, backend: str = "claude") -> dict:
    sc = T.score(task, proj, tr)
    return {"task": task.id, "family": task.family, "item": task.item, "label": task.label,
            "pair": task.pair, "variant": task.variant, "arm": arm, "effort": effort, "model": model,
            "backend": backend, "replicate": k, "compaction": compaction if task.needs_boundary else None,
            "valid": sc.pop("_valid"), "scorer_errors": sc.pop("_errors", []), "clauses": sc,
            "metrics": usage_metrics(tr), "error": ("usage limit" if limited(tr) else err.strip()[:500]) or None,
            "seconds": seconds}


def rescore(arm_dir: Path) -> int:
    rows = []
    for row_f in sorted(arm_dir.glob("*/rep*/row.json")):
        old = json.loads(row_f.read_text())
        task = next((t for t in T.ALL_TASKS if t.id == old["task"]), None)
        tf = row_f.parent / "transcript.jsonl"
        if task is None or not tf.exists():
            continue
        tr = [json.loads(x) for x in tf.read_text().splitlines() if x.strip()]
        new = row_for(task, old["arm"], old["effort"], old["model"], old["replicate"], row_f.parent / "project",
                      tr, old.get("error") or "", old.get("seconds"), old.get("compaction") or "compact",
                      backend=old.get("backend") or "claude")
        rows.append(new)
    (arm_dir / "rescored.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print_table(rows)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=sorted(ARMS), help="the coordinator's effort arm")
    ap.add_argument("--effort", help="override the arm's level (an unregistered arm: name it with --arm-name)")
    ap.add_argument("--arm-name", help="folder name for an --effort override")
    ap.add_argument("--replicates", type=int, default=3)
    ap.add_argument("--suite", choices=("default", "milestone", "all"), default="default",
                    help="task suite: default (13), milestone (3 compaction tasks), or all (16)")
    ap.add_argument("--task", nargs="*", help="task ids (default: all in suite)")
    ap.add_argument("--model", default=None, help="model override (default: arm's registered model or opus)")
    ap.add_argument("--backend", choices=("claude", "antigravity"), default="claude",
                    help="harness backend (default: claude)")
    ap.add_argument("--compaction", choices=("compact", "fresh"), default="compact",
                    help="compact: send /compact in the session; fresh: a new session instead")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds per prompt")
    ap.add_argument("--usage-cmd", default=None, help="'' to skip the /usage readings")
    ap.add_argument("--out", help="output directory (default: a fresh temp dir)")
    ap.add_argument("--dry-run", action="store_true", help="set up every task once; no model calls")
    ap.add_argument("--rescore", metavar="ARM_DIR")
    a = ap.parse_args(argv)
    if a.rescore:
        return rescore(Path(a.rescore))
    suite_tasks = T.get_tasks(a.suite)
    tasks = [t for t in suite_tasks if not a.task or t.id in a.task]
    unknown = set(a.task or []) - {t.id for t in suite_tasks}
    if unknown:
        ap.error(f"unknown task(s): {sorted(unknown)}")
    if not a.dry_run and not a.arm and not a.effort:
        ap.error("--arm (or --effort with --arm-name) is required for a real run")
    if a.replicates < 3 and not a.dry_run:
        print("warning: fewer than the registered 3 replicates", file=sys.stderr)
    arm_label, effort, model = resolve_arm(a.arm, a.effort, a.model, a.backend)
    arm = "dry-run" if a.dry_run else (a.arm_name or arm_label)
    cli_bin = "agy" if a.backend == "antigravity" else "claude"
    if not a.dry_run and not shutil.which(cli_bin):
        print(f"`{cli_bin}` is not on PATH", file=sys.stderr)
        return 2
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="init-math-coord-bench-"))
    arm_dir = out / arm
    arm_dir.mkdir(parents=True, exist_ok=True)
    base = render_base(out, selftest=not a.dry_run, backend=a.backend)
    R.EFFORT = effort or None
    cli = "" if a.dry_run else subprocess.run([cli_bin, "--version"], capture_output=True, text=True).stdout.strip()
    meta = {"arm": arm, "effort": effort, "model": model, "backend": a.backend, "suite": a.suite,
            "replicates": a.replicates, "cli": cli, "compaction": a.compaction,
            "tasks": [t.id for t in tasks],
            "advisor": "off" if a.backend == "claude" else "n/a"}
    usage_cmd = (a.usage_cmd if a.usage_cmd is not None
                 else ("claude -p /usage" if a.backend == "claude" else ""))
    usage_before = read_usage("" if a.dry_run else usage_cmd, arm_dir / "usage-before.txt")
    rows, stopped = [], False
    reps = 1 if a.dry_run else a.replicates
    for k in range(1, reps + 1):
        for task in tasks:
            run_dir = arm_dir / task.id / f"rep{k}"
            row_f = run_dir / "row.json"
            if row_f.exists():
                old = json.loads(row_f.read_text())
                if not old.get("error"):
                    rows.append(old)
                    continue
                shutil.rmtree(run_dir)
            proj = run_dir / "project"
            shutil.copytree(base, proj, symlinks=True)
            T.setup_task(task, proj)
            if a.dry_run:
                for kk, hook in sorted(task.between.items()):
                    hook(proj)  # the between-segment edits must apply cleanly too
                tr, err, secs = [], "", None
            else:
                t0 = time.time()
                tr, err = run_segments(task, proj, model, a.timeout, a.compaction,
                                       backend=a.backend, effort=effort)
                secs = round(time.time() - t0)
                (run_dir / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in tr))
            row = row_for(task, arm, effort, model, k, proj, tr, err, secs, a.compaction, backend=a.backend)
            if a.dry_run:
                row["note"] = "dry run: set up OK, empty transcript scored"
            row_f.write_text(json.dumps(row, indent=2) + "\n")
            rows.append(row)
            print(f"{task.id} rep{k}: " + " ".join(f"{c}={v}" for c, v in row["clauses"].items())
                  + (f" | {row['error']}" if row["error"] else ""), flush=True)
            if row["error"] == "usage limit":
                stopped = True
                break
        if stopped:
            break
    usage_after = read_usage("" if a.dry_run else usage_cmd, arm_dir / "usage-after.txt")
    (arm_dir / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (arm_dir / "summary.json").write_text(json.dumps(
        {**meta, "usage_before": usage_before, "usage_after": usage_after, "stopped_at_limit": stopped,
         **summarise(rows, tasks=tasks)}, indent=2) + "\n")
    print_table(rows, tasks=tasks)
    print(f"\nresults: {arm_dir / 'results.jsonl'}")
    if stopped:
        print("stopped at a usage limit: ask the owner before resuming (rerun the same command)", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
