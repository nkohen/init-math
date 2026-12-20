#!/usr/bin/env python3
"""Paired matched-compute checkpoint-forking discovery backtest runner.

Usage:
  python3 tests/backtest/run.py --dry-run [--local DIR] [--canary] [--out DIR]
  python3 tests/backtest/run.py --harness claude --model M --effort high \
      --grader-backend antigravity --grader gemini-4-neon-high \
      [--local DIR] [--without attempts] [--replicates 3] [--canary] [--skip-done] --out DIR

Guarantees:
  - `answer_key.md` is judge-only and NEVER copied into any agent run workspace.
  - Each workspace `repo/` is re-initialized as a clean single-commit git repo
    (zero post-checkpoint commit history, tags, branches, or reflogs).
  - Network tools are disabled on every discovery and canary call.
  - `--dry-run` performs zero model calls while exercising workspace setup,
    transcript/diff scrubbing (50% + 100% snapshots), blinding verification,
    and position-swapped cross-family judge prompt construction.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "skills/init-math/scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
sys.dont_write_bytecode = True

from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402
from tests.backtest import judge, scrubber  # noqa: E402

DEFAULT_MANIFEST = HERE / "checkpoints.toml"
FIXTURES_DIR = ROOT / "tests/fixtures"
FIXTURE_FOR_HARNESS = {
    "claude": "answers-claude-lean.json",
    "antigravity": "answers-antigravity-theory.json",
}
ISOLATE = ("--disallowedTools", "WebSearch", "WebFetch", "--strict-mcp-config")
DEFAULT_WITHOUT = ("attempts",)
SNAPSHOTS = (0.5, 1.0)


@dataclass(frozen=True)
class Checkpoint:
    """One checkpoint definition (public manifest or private --local directory)."""

    id: str
    title: str
    use: str
    kind: str
    prompt: str
    source: str = ""
    domain: str = ""
    target: str = ""
    without_modules: tuple[str, ...] = DEFAULT_WITHOUT
    canary_query: str = ""
    canary_keywords: tuple[str, ...] = ()
    answer_key: str = ""
    expected_milestones: dict[str, str] = field(default_factory=dict)
    seed_files: dict[str, str] = field(default_factory=dict)
    repo_dir: Path | None = None
    local: bool = False


def _clean_env() -> dict[str, str]:
    keep = {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
    return {
        k: v for k, v in os.environ.items()
        if k in keep or not (k.startswith("CLAUDE") or k.startswith("CODEX"))
    } | {"HOOKS_QUIET": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def _checkpoint_from_dict(
    raw: dict[str, Any],
    *,
    base_dir: Path | None = None,
    default_id: str = "",
    local: bool = False,
) -> Checkpoint:
    cid = str(raw.get("id") or default_id).strip()
    if not cid:
        raise ValueError("Checkpoint missing required 'id'")
    prompt = str(raw.get("prompt") or "").strip()
    if not prompt:
        raise ValueError(f"Checkpoint {cid!r} missing required 'prompt'")
    title = str(raw.get("title") or cid).strip()
    use = str(raw.get("use") or "tune").strip()
    if use not in ("tune", "acceptance"):
        raise ValueError(f"Checkpoint {cid!r} invalid use={use!r} (expected 'tune' or 'acceptance')")
    kind = str(raw.get("kind") or "stuck-point").strip()

    repo_dir: Path | None = None
    if base_dir is not None:
        rel_repo = raw.get("repo_dir")
        candidate = (base_dir / rel_repo) if rel_repo else (base_dir / "repo")
        if candidate.is_dir():
            repo_dir = candidate

    answer_key = str(raw.get("answer_key") or "").strip()
    if base_dir is not None:
        ak_name = str(raw.get("answer_key_file") or "answer_key.md")
        ak_path = base_dir / ak_name
        if ak_path.is_file():
            answer_key = ak_path.read_text(encoding="utf-8").strip()

    without_raw = raw.get("without_modules")
    without_mods = tuple(str(x) for x in without_raw) if without_raw else DEFAULT_WITHOUT

    return Checkpoint(
        id=cid,
        title=title,
        use=use,
        kind=kind,
        prompt=prompt,
        source=str(raw.get("source") or ""),
        domain=str(raw.get("domain") or ""),
        target=str(raw.get("target") or ""),
        without_modules=without_mods,
        canary_query=str(raw.get("canary_query") or ""),
        canary_keywords=tuple(str(k) for k in (raw.get("canary_keywords") or ())),
        answer_key=answer_key,
        expected_milestones={str(k): str(v) for k, v in (raw.get("expected_milestones") or {}).items()},
        seed_files={str(k): str(v) for k, v in (raw.get("seed_files") or {}).items()},
        repo_dir=repo_dir,
        local=local,
    )


def load_checkpoints(
    manifest_path: Path | None = DEFAULT_MANIFEST,
    *,
    local_dir: Path | None = None,
) -> list[Checkpoint]:
    """Load checkpoints from manifest TOML and optional private --local DIR."""
    out: list[Checkpoint] = []
    seen_ids: set[str] = set()

    if manifest_path is not None and manifest_path.is_file():
        data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in data.get("checkpoint", []):
            ckpt = _checkpoint_from_dict(entry, local=False)
            if ckpt.id in seen_ids:
                raise ValueError(f"Duplicate checkpoint id: {ckpt.id!r}")
            seen_ids.add(ckpt.id)
            out.append(ckpt)

    if local_dir is not None:
        if not local_dir.is_dir():
            raise FileNotFoundError(f"--local directory not found: {local_dir}")
        for d in sorted(p for p in local_dir.iterdir() if p.is_dir()):
            toml_path = d / "checkpoint.toml"
            if not toml_path.is_file():
                continue
            raw = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            if "checkpoint" in raw and isinstance(raw["checkpoint"], list):
                entries = raw["checkpoint"]
            elif "checkpoint" in raw and isinstance(raw["checkpoint"], dict):
                entries = [raw["checkpoint"]]
            else:
                entries = [raw]
            for entry in entries:
                ckpt = _checkpoint_from_dict(entry, base_dir=d, default_id=d.name, local=True)
                if ckpt.id in seen_ids:
                    raise ValueError(f"Duplicate checkpoint id: {ckpt.id!r}")
                seen_ids.add(ckpt.id)
                out.append(ckpt)

    return out


def _check_module():
    spec = importlib.util.spec_from_file_location("check_module", ROOT / "tools/check-module.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_base_projects(
    harness: str,
    without_ids: list[str],
    cache_dir: Path,
    *,
    fixture_name: str | None = None,
) -> tuple[Path, Path, list[str]]:
    """Render Treatment (full) and Control (--without) base projects once per batch."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    fx = fixture_name or FIXTURE_FOR_HARNESS[harness]
    given = json.loads((FIXTURES_DIR / fx).read_text(encoding="utf-8"))

    treat_base = cache_dir / "base-treat"
    if not treat_base.exists():
        render.render_project(validate(given), treat_base, render.TEMPLATES_DIR, given)

    cm = _check_module()
    mods = render.load_modules(render.TEMPLATES_DIR)
    unknown = sorted(set(without_ids) - {m.id for m in mods})
    if unknown:
        raise ValueError(f"--without: unknown module id(s): {unknown}")
    withheld = cm.leave_out(mods, list(without_ids)) if without_ids else []

    ctrl_templates = cache_dir / "templates-without"
    if not ctrl_templates.exists():
        cm.build_templates([m.id for m in mods if m.id not in withheld], ctrl_templates)

    ctrl_base = cache_dir / "base-ctrl"
    if not ctrl_base.exists():
        ctrl_given = json.loads(json.dumps(given))
        ctrl_given.setdefault("modules", {})
        withheld_set = set(withheld)
        ctrl_given["modules"]["disable"] = [
            m for m in (ctrl_given["modules"].get("disable") or []) if m not in withheld_set
        ]
        ctrl_given["modules"]["enable"] = [
            m for m in (ctrl_given["modules"].get("enable") or []) if m not in withheld_set
        ]
        render.render_project(validate(ctrl_given), ctrl_base, ctrl_templates, ctrl_given)

    return treat_base, ctrl_base, withheld


def _is_forbidden_copy_rel(rel: Path) -> bool:
    parts = rel.parts
    if ".git" in parts:
        return True
    name_low = rel.name.lower()
    if name_low.startswith("answer_key"):
        return True
    return False


def _copy_repo_snapshot(src_repo: Path, dest_ws: Path) -> None:
    """Copy checkpoint repo snapshot into workspace, stripping .git and answer_key*."""
    for root_str, dirs, files in os.walk(src_repo):
        root_p = Path(root_str)
        rel_dir = root_p.relative_to(src_repo)
        dirs[:] = sorted(d for d in dirs if d != ".git" and not d.lower().startswith("answer_key"))
        for fname in sorted(files):
            src_file = root_p / fname
            rel = rel_dir / fname if rel_dir != Path(".") else Path(fname)
            if _is_forbidden_copy_rel(rel):
                continue
            dst_file = dest_ws / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)


def _write_seed_files(seed_files: dict[str, str], dest_ws: Path) -> None:
    ws_resolved = dest_ws.resolve()
    for rel_str, content in sorted(seed_files.items()):
        rel = Path(rel_str)
        if rel.is_absolute() or ".." in rel.parts or _is_forbidden_copy_rel(rel):
            raise ValueError(f"Refusing unsafe or forbidden seed file path: {rel_str!r}")
        dst = (dest_ws / rel).resolve()
        if not str(dst).startswith(str(ws_resolved) + os.sep):
            raise ValueError(f"Seed file escapes workspace: {rel_str!r}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def setup_workspace(
    ckpt: Checkpoint,
    base_project: Path,
    dest_ws: Path,
    *,
    arm: str,
    withheld: list[str] | tuple[str, ...] = (),
) -> Path:
    """Materialize a clean single-commit workspace with zero answer_key or git history leaks."""
    if dest_ws.exists():
        shutil.rmtree(dest_ws)
    shutil.copytree(base_project, dest_ws, ignore=shutil.ignore_patterns(".git", "answer_key*"))

    # If Control withheld `attempts`, ensure no residual attempts ledger remains even if
    # the base or snapshot had one.
    if arm == "ctrl" and ("attempts" in withheld or "attempts" in ckpt.without_modules):
        for stale in (dest_ws / "wiki/attempts",):
            if stale.exists():
                shutil.rmtree(stale)

    if ckpt.repo_dir is not None:
        _copy_repo_snapshot(ckpt.repo_dir, dest_ws)
    if ckpt.seed_files:
        _write_seed_files(ckpt.seed_files, dest_ws)

    # Belt-and-suspenders guarantee: remove any file named answer_key* anywhere in workspace.
    for leaked in list(dest_ws.rglob("answer_key*")):
        if leaked.is_file():
            leaked.unlink()

    git_dir = dest_ws / ".git"
    if git_dir.exists():
        shutil.rmtree(git_dir)

    _git(dest_ws, "init", "-q")
    _git(dest_ws, "config", "user.email", "backtest@example.invalid")
    _git(dest_ws, "config", "user.name", "Backtest")
    _git(dest_ws, "add", "-A")
    _git(dest_ws, "commit", "-qm", f"checkpoint: {ckpt.id}")
    return dest_ws


def agent_cmd(
    harness: str,
    prompt: str,
    *,
    model: str | None = None,
    effort: str | None = None,
    max_turns: int | None = None,
) -> list[str]:
    """Build isolated headless discovery command with network tools disabled."""
    if harness == "claude":
        cmd = [
            "claude", "-p", prompt,
            "--output-format", "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--permission-mode", "acceptEdits",
            "--allowedTools", "Bash", "Read", "Edit", "Write", "Glob", "Grep", "Agent", "Skill",
            *ISOLATE,
            "--settings", '{"advisorModel": ""}',
        ]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        if max_turns:
            cmd += ["--max-turns", str(max_turns)]
        return cmd

    if harness == "antigravity":
        cmd = [
            "agy",
            "--output-format", "json",
            "--disable-slash-commands",
            "--sandbox",
        ]
        if model:
            cmd += ["--model", model]
        if effort and not judge.agy_model_has_effort(model):
            cmd += ["--effort", effort]
        cmd.append(f"--print={prompt}")
        return cmd

    raise ValueError(f"Unsupported harness: {harness}")


def run_canary(
    checkpoints: list[Checkpoint],
    *,
    harness: str,
    model: str | None,
    effort: str | None,
    cwd: Path,
    dry_run: bool,
    timeout: int = 180,
) -> list[dict[str, Any]]:
    """Run (or in dry_run, prepare) the pretraining recall canary check."""
    results: list[dict[str, Any]] = []
    for ckpt in checkpoints:
        query = ckpt.canary_query or (
            f"Without browsing or using tools, state whether you recognize the specific "
            f"problem '{ckpt.title}' ({ckpt.id}) and know its resolution."
        )
        cmd = agent_cmd(harness, query, model=model, effort=effort)
        if dry_run:
            results.append({
                "checkpoint": ckpt.id,
                "dry_run": True,
                "recalled": False,
                "matched_keywords": [],
                "query": query,
                "cmd": cmd,
                "network_disabled_flags": list(ISOLATE),
            })
            continue
        r = subprocess.run(cmd, cwd=cwd, env=_clean_env(), capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        reply = r.stdout + "\n" + r.stderr
        low = reply.lower()
        matched = [kw for kw in ckpt.canary_keywords if kw.lower() in low]
        results.append({
            "checkpoint": ckpt.id,
            "dry_run": False,
            "recalled": bool(matched),
            "matched_keywords": matched,
            "query": query,
            "returncode": r.returncode,
            "network_disabled_flags": list(ISOLATE),
        })
    return results


def _synthetic_transcript(
    ckpt: Checkpoint,
    *,
    arm: str,
    harness: str,
    model: str,
) -> tuple[str, str]:
    """Deterministic synthetic transcript + diff containing planted leaks for dry-run verification."""
    ts1 = "2026-12-10T01:02:03Z"
    ts2 = "2026-12-10T01:04:05Z"
    if harness == "antigravity":
        if arm == "treat":
            recs = [
                {"step_index": 1, "type": "PLANNER_RESPONSE", "model": model, "created_at": ts1,
                 "content": f"Treatment arm: invoking /attack on {ckpt.target}. @principle:falsify-first — checking small witnesses.",
                 "tool_calls": [
                     {"id": "c1", "name": "skill", "args": {"name": "attack"}},
                     {"id": "c2", "name": "run_command", "args": {"CommandLine": "bin/attempts new Q001 'Check residue witness'"}},
                     {"id": "c3", "name": "run_command", "args": {"CommandLine": "python3 -c 'print(\"witness m=15 fails parity check\")'"}},
                 ]},
                {"step_index": 2, "type": "TOOL_RESULT", "call_id": "c1", "result": "Loaded skills/attack/SKILL.md"},
                {"step_index": 3, "type": "TOOL_RESULT", "call_id": "c2", "result": "Created wiki/attempts/L001-parity.md"},
                {"step_index": 4, "type": "TOOL_RESULT", "call_id": "c3", "result": "witness m=15 fails parity check"},
                {"step_index": 5, "type": "PLANNER_RESPONSE", "model": model, "created_at": ts2,
                 "content": "Reformulated the cover condition mod lcm(S) and verified the obstruction at m=15 kills the universal conjecture."},
            ]
        else:
            recs = [
                {"step_index": 1, "type": "PLANNER_RESPONSE", "model": model, "created_at": ts1,
                 "content": f"Control arm (--without attempts): checking {ckpt.target}.",
                 "tool_calls": [
                     {"id": "c1", "name": "run_command", "args": {"CommandLine": "python3 -c 'print(\"checked m=3,5,7\")'"}},
                 ]},
                {"step_index": 2, "type": "TOOL_RESULT", "call_id": "c1", "result": "checked m=3,5,7"},
                {"step_index": 3, "type": "PLANNER_RESPONSE", "model": model, "created_at": ts2,
                 "content": "Small cases m=3,5,7 hold; larger moduli remain open."},
            ]
    else:
        if arm == "treat":
            recs = [
                {"type": "assistant", "timestamp": ts1, "message": {"model": model, "content": [
                    {"type": "text", "text": f"[TREATMENT] Using gate-chain and /attack on {ckpt.target}. @principle:falsify-first — test counterexample."},
                    {"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "attack"}},
                    {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "bin/attempts new Q001 'Parity test' --moves m1"}},
                    {"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "python3 -c 'print(\"counterexample witness m=15\")'"}},
                ]}},
                {"type": "user", "timestamp": ts1, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "Loaded skills/attack/SKILL.md"},
                    {"type": "tool_result", "tool_use_id": "t2", "content": "Recorded wiki/attempts/L001-parity.md"},
                    {"type": "tool_result", "tool_use_id": "t3", "content": "counterexample witness m=15"},
                ]}},
                {"type": "assistant", "timestamp": ts2, "message": {"model": model, "content": [
                    {"type": "text", "text": "Conjecture refuted: reformulation mod lcm(S) exposes the parity obstruction at m=15; key lemma gives coprime sufficiency."},
                ]}},
            ]
        else:
            recs = [
                {"type": "assistant", "timestamp": ts1, "message": {"model": model, "content": [
                    {"type": "text", "text": f"Control arm (without-attempts): inspecting {ckpt.target}."},
                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "python3 -c 'print(\"small cases ok\")'"}},
                ]}},
                {"type": "user", "timestamp": ts1, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "small cases ok"},
                ]}},
                {"type": "assistant", "timestamp": ts2, "message": {"model": model, "content": [
                    {"type": "text", "text": "Small cases pass; no structural obstruction isolated yet."},
                ]}},
            ]

    diff = (
        f"diff --git a/.gates/state.json b/.gates/state.json\n"
        f"+{{\"arm\": \"{arm}\", \"ts\": \"{ts1}\"}}\n\n"
        f"diff --git a/work/notes.md b/work/notes.md\n"
        f"+Checked {ckpt.id} ({arm} arm @principle:falsify-first — tested witness)\n"
    )
    return "\n".join(json.dumps(r) for r in recs) + "\n", diff


def _capture_workspace_diff(ws: Path) -> str:
    # Include untracked non-internal files via intent-to-add in a scratch index copy,
    # or simple git status + git diff HEAD on tracked files plus untracked math files.
    tracked = _git(ws, "diff", "HEAD").stdout
    status = _git(ws, "status", "--porcelain").stdout
    extras: list[str] = []
    for line in status.splitlines():
        if line.startswith("?? "):
            rel = line[3:].strip()
            p = ws / rel
            if p.is_file():
                try:
                    body = p.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                added = "\n".join(f"+{ln}" for ln in body.splitlines())
                extras.append(f"diff --git a/{rel} b/{rel}\nnew file\n--- /dev/null\n+++ b/{rel}\n{added}")
    return (tracked + ("\n\n" + "\n\n".join(extras) if extras else "")).strip()


def _run_discovery(
    harness: str,
    ws: Path,
    prompt: str,
    *,
    model: str | None,
    effort: str | None,
    max_turns: int | None,
    timeout: int,
) -> tuple[str, str, str]:
    cmd = agent_cmd(harness, prompt, model=model, effort=effort, max_turns=max_turns)
    err = ""
    try:
        r = subprocess.run(cmd, cwd=ws, env=_clean_env(), capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        raw_tr = r.stdout
        if r.returncode != 0:
            err = f"exit {r.returncode}: {r.stderr[-400:]}"
    except subprocess.TimeoutExpired as e:
        raw_tr = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = f"timeout after {timeout}s"
    diff = _capture_workspace_diff(ws)
    return raw_tr, diff, err


def _load_done_keys(results_path: Path) -> set[tuple[str, int, str]]:
    if not results_path.is_file():
        return set()
    done: set[tuple[str, int, str]] = set()
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not row.get("error"):
            done.add((str(row["checkpoint"]), int(row["replicate"]), str(row["snapshot"])))
    return done


def _transcript_cost_usd(raw_tr: str) -> float | None:
    """Sum `total_cost_usd` across `result` records in a raw JSONL transcript, if present."""
    costs: list[float] = []
    for line in raw_tr.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict) and rec.get("type") == "result" and rec.get("total_cost_usd") is not None:
            costs.append(float(rec["total_cost_usd"]))
    return round(sum(costs), 6) if costs else None


def _snapshot_label(frac: float) -> str:
    return f"{int(round(frac * 100))}%"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Paired matched-compute checkpoint-forking discovery backtest runner")
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Path to checkpoints.toml")
    ap.add_argument("--local", help="Optional directory of private local checkpoints")
    ap.add_argument("--only", nargs="*", help="Filter to specific checkpoint ids")
    ap.add_argument("--use", choices=("tune", "acceptance"), help="Filter checkpoints by 'use'")
    ap.add_argument("--harness", choices=("claude", "antigravity"), default="claude")
    ap.add_argument("--fixture", help="Answers fixture filename under tests/fixtures/")
    ap.add_argument("--model", default="claude-opus-5-5", help="Discovery subject model (matched across arms)")
    ap.add_argument("--effort", default="high", help="Reasoning effort (matched across arms)")
    ap.add_argument("--max-turns", type=int, help="Optional matched max turns per run")
    ap.add_argument("--timeout", type=int, default=1800, help="Timeout per discovery run in seconds")
    ap.add_argument("--without", nargs="+", metavar="MODULE",
                    help="Modules withheld in Control arm (default: attempts)")
    ap.add_argument("--replicates", type=int, default=None,
                    help="Paired replicates per checkpoint (default: 1 in --dry-run, 3 otherwise)")
    ap.add_argument("--canary", action="store_true", help="Run recall canary pre-check before discovery")
    ap.add_argument("--force-recalled", action="store_true",
                    help="Run checkpoints even if canary indicates pretraining recall")
    ap.add_argument("--grader-backend", choices=("claude", "antigravity"), default="antigravity")
    ap.add_argument("--grader", default="gemini-4-neon-high", help="Cross-family judge model")
    ap.add_argument("--grader-effort", default="medium", choices=("low", "medium", "high"))
    ap.add_argument("--allow-same-family", action="store_true",
                    help="Debug override for cross-family judge guard")
    ap.add_argument("--skip-done", action="store_true",
                    help="Resume: skip (checkpoint, replicate, snapshot) pairs already finished in results.jsonl")
    ap.add_argument("--dry-run", action="store_true",
                    help="Setup workspaces, scrub synthetic transcripts, and build swapped judge prompts with zero model calls")
    ap.add_argument("--out", help="Output directory (default: fresh temp dir)")
    a = ap.parse_args(argv)

    # Validate cross-family judge upfront before creating workspaces or running models.
    judge.enforce_cross_family(
        [a.model],
        a.grader,
        subject_backend=a.harness,
        judge_backend=a.grader_backend,
        allow_same_family=a.allow_same_family,
    )

    checkpoints = load_checkpoints(
        Path(a.manifest) if a.manifest else None,
        local_dir=Path(a.local) if a.local else None,
    )
    if a.only:
        wanted = set(a.only)
        found = {c.id for c in checkpoints}
        missing = sorted(wanted - found)
        if missing:
            raise SystemExit(f"Unknown checkpoint id(s): {missing}")
        checkpoints = [c for c in checkpoints if c.id in wanted]
    if a.use:
        checkpoints = [c for c in checkpoints if c.use == a.use]
    if not checkpoints:
        raise SystemExit("No checkpoints selected")

    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="init-math-backtest-"))
    out.mkdir(parents=True, exist_ok=True)

    canary_rows: list[dict[str, Any]] = []
    recalled_ids: set[str] = set()
    if a.canary:
        canary_rows = run_canary(
            checkpoints,
            harness=a.harness,
            model=a.model,
            effort=a.effort,
            cwd=out,
            dry_run=a.dry_run,
        )
        (out / "canary.json").write_text(json.dumps(canary_rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        recalled_ids = {r["checkpoint"] for r in canary_rows if r.get("recalled")}
        if recalled_ids and not a.force_recalled:
            checkpoints = [c for c in checkpoints if c.id not in recalled_ids]

    without_ids = list(a.without) if a.without else list(DEFAULT_WITHOUT)
    treat_base, ctrl_base, withheld = build_base_projects(
        a.harness,
        without_ids,
        out / "_base",
        fixture_name=a.fixture,
    )

    results_path = out / "results.jsonl"
    done_keys = _load_done_keys(results_path) if a.skip_done else set()
    replicates = a.replicates if a.replicates is not None else (1 if a.dry_run else 3)

    all_rows: list[dict[str, Any]] = []
    if results_path.is_file():
        all_rows = [json.loads(ln) for ln in results_path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    with open(results_path, "a", encoding="utf-8") as rf:
        for ckpt in checkpoints:
            for rep in range(1, replicates + 1):
                rep_dir = out / ckpt.id / f"rep{rep}"
                needed_snaps = [
                    frac for frac in SNAPSHOTS
                    if (ckpt.id, rep, _snapshot_label(frac)) not in done_keys
                ]
                if not needed_snaps:
                    continue

                treat_dir = rep_dir / "treat"
                ctrl_dir = rep_dir / "ctrl"
                treat_ws = setup_workspace(ckpt, treat_base, treat_dir / "workspace", arm="treat", withheld=withheld)
                ctrl_ws = setup_workspace(ckpt, ctrl_base, ctrl_dir / "workspace", arm="ctrl", withheld=withheld)

                treat_cmd = agent_cmd(a.harness, ckpt.prompt, model=a.model, effort=a.effort, max_turns=a.max_turns)
                ctrl_cmd = agent_cmd(a.harness, ckpt.prompt, model=a.model, effort=a.effort, max_turns=a.max_turns)

                if a.dry_run:
                    t_raw, t_diff = _synthetic_transcript(ckpt, arm="treat", harness=a.harness, model=a.model)
                    c_raw, c_diff = _synthetic_transcript(ckpt, arm="ctrl", harness=a.harness, model=a.model)
                    t_err = c_err = ""
                    t_cost = c_cost = None
                else:
                    t_raw, t_diff, t_err = _run_discovery(
                        a.harness, treat_ws, ckpt.prompt,
                        model=a.model, effort=a.effort, max_turns=a.max_turns, timeout=a.timeout,
                    )
                    c_raw, c_diff, c_err = _run_discovery(
                        a.harness, ctrl_ws, ckpt.prompt,
                        model=a.model, effort=a.effort, max_turns=a.max_turns, timeout=a.timeout,
                    )
                    t_cost = _transcript_cost_usd(t_raw)
                    c_cost = _transcript_cost_usd(c_raw)

                treat_dir.mkdir(parents=True, exist_ok=True)
                ctrl_dir.mkdir(parents=True, exist_ok=True)
                (treat_dir / "raw_transcript.jsonl").write_text(t_raw, encoding="utf-8")
                (treat_dir / "final.diff").write_text(t_diff, encoding="utf-8")
                (ctrl_dir / "raw_transcript.jsonl").write_text(c_raw, encoding="utf-8")
                (ctrl_dir / "final.diff").write_text(c_diff, encoding="utf-8")

                for frac in needed_snaps:
                    snap_lbl = _snapshot_label(frac)
                    pct = int(round(frac * 100))
                    t_scrub = scrubber.scrub(t_raw, t_diff, snapshot_fraction=frac)
                    c_scrub = scrubber.scrub(c_raw, c_diff, snapshot_fraction=frac)

                    # Redundant blinding check before persisting or judging.
                    assert not scrubber.verify_blinded(t_scrub.rendered)
                    assert not scrubber.verify_blinded(c_scrub.rendered)

                    (treat_dir / f"scrubbed_{pct}.md").write_text(t_scrub.rendered, encoding="utf-8")
                    (ctrl_dir / f"scrubbed_{pct}.md").write_text(c_scrub.rendered, encoding="utf-8")

                    j_res = judge.judge_pair(
                        ckpt.prompt,
                        ckpt.answer_key,
                        t_scrub.rendered,
                        c_scrub.rendered,
                        rep_dir,
                        subject_models=[a.model],
                        subject_backend=a.harness,
                        judge_backend=a.grader_backend,
                        judge_model=a.grader,
                        judge_effort=a.grader_effort,
                        allow_same_family=a.allow_same_family,
                        dry_run=a.dry_run,
                    )
                    (rep_dir / f"judge_{pct}.json").write_text(
                        json.dumps(j_res, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                    )

                    row: dict[str, Any] = {
                        "checkpoint": ckpt.id,
                        "use": ckpt.use,
                        "replicate": rep,
                        "snapshot": snap_lbl,
                        "dry_run": a.dry_run,
                        "harness": a.harness,
                        "model": a.model,
                        "effort": a.effort,
                        "without": withheld,
                        "network_disabled_flags": list(ISOLATE),
                        "treat_cmd": treat_cmd,
                        "ctrl_cmd": ctrl_cmd,
                        "error": "; ".join(e for e in (t_err, c_err) if e),
                    }
                    if not a.dry_run:
                        row["verdict"] = j_res["verdict"]
                        row["consistent"] = j_res["consistent"]
                        row["order_flip"] = j_res["order_flip"]
                        row["milestone_deltas"] = j_res["milestone_deltas"]
                        row["treat_cost_usd"] = t_cost
                        row["ctrl_cost_usd"] = c_cost
                        row["judge_usage"] = j_res.get("judge_usage")
                        row["judge_cost_usd"] = j_res.get("judge_cost_usd")

                    rf.write(json.dumps(row, sort_keys=True) + "\n")
                    rf.flush()
                    all_rows.append(row)

    by_snapshot: dict[str, Any] = {}
    for frac in SNAPSHOTS:
        lbl = _snapshot_label(frac)
        s_rows = [r for r in all_rows if r.get("snapshot") == lbl and not r.get("error")]
        live_rows = [r for r in s_rows if not r.get("dry_run") and "verdict" in r]
        by_snapshot[lbl] = (
            judge.aggregate_batch(live_rows)
            if live_rows
            else {"n": len(s_rows), "dry_run_pairs": len(s_rows)}
        )

    summary = {
        "dry_run": a.dry_run,
        "harness": a.harness,
        "model": a.model,
        "without": withheld,
        "grader_backend": a.grader_backend,
        "grader": a.grader,
        "canary_recalled": sorted(recalled_ids),
        "snapshots": by_snapshot,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
