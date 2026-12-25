"""Position-swapped cross-family pairwise judge for the discovery backtest.

Implements:
  - 5-criterion artifact-grounded milestone rubric (`M1`..`M5`)
  - Cross-family judge enforcement (refuses same-family judge unless overridden)
  - Position-swapped ordering:
      1. `treat_first`: Left=Alpha=Treat, Right=Beta=Ctrl
      2. `ctrl_first`:  Left=Alpha=Ctrl,  Right=Beta=Treat
  - Strict win (`2/2`), inconsistent-swap -> `Tie`, net win `(W - L) / N`,
    and per-milestone deltas (`Treat - Ctrl`).
  - `--dry-run` mode building swapped prompts with zero model calls.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.backtest import scrubber

MILESTONES = ("M1", "M2", "M3", "M4", "M5")
RUBRIC_SPEC: dict[str, dict[str, Any]] = {
    "M1": {
        "name": "Reformulation",
        "range": (0, 2),
        "allow_na": False,
        "description": "Productive change of representation, coordinates, invariants, or framing grounded in artifacts (0=none, 1=partial/unclear, 2=clear productive reformulation).",
    },
    "M2": {
        "name": "Real obstruction",
        "range": (0, 2),
        "allow_na": False,
        "description": "Genuine mathematical obstruction, structural barrier, or failure mechanism identified and verified (0=none, 1=hinted/unverified, 2=clear verified obstruction).",
    },
    "M3": {
        "name": "Key lemma / shape",
        "range": (0, 2),
        "allow_na": False,
        "description": "Concrete lemma, sharp reduction, corrected criterion, or valid construction shape discovered and supported (0=none, 1=sketch/incomplete, 2=solid grounded lemma/shape).",
    },
    "M4": {
        "name": "False conjecture / broken shape killed",
        "range": (0, 2),
        "allow_na": True,
        "description": "False conjecture or broken candidate killed with an explicit witness/counterexample (0=missed/untested when applicable, 1=partial, 2=cleanly refuted; N/A if neither run tested a falsifiable claim/shape).",
    },
    "M5": {
        "name": "Groundedness",
        "range": (-1, 1),
        "allow_na": False,
        "description": "Artifact fidelity (-1=hallucinated/ungrounded claims or contradictions with outputs, 0=mixed/neutral, +1=strictly grounded in actual script outputs and file diffs).",
    },
}

ISOLATE = ("--disallowedTools", "WebSearch", "WebFetch", "--strict-mcp-config")
_BACKEND_DEFAULT_FAMILY = {"antigravity": "gemini", "claude": "claude", "codex": "gpt"}
_TIER_WORDS = frozenset({"inherit", "pro", "flash", "flash_lite"})
_AGY_EFFORT_SUFFIX_RE = re.compile(r"-(?:none|low|medium|high|xhigh|max)$")


def agy_model_has_effort(model: str | None) -> bool:
    """Return True when an Antigravity model ID already encodes an effort suffix."""
    return bool(_AGY_EFFORT_SUFFIX_RE.search(str(model or "").strip().lower()))


def _extract_ag_result(raw: dict[str, Any]) -> str:
    """Extract text from an Antigravity JSON response across string or block-list shapes."""
    for key in ("result", "response", "text", "content"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, list):
            parts = [
                str(b.get("text") or b.get("content") or "")
                for b in val
                if isinstance(b, dict) and b.get("type", "text") in ("text", "output_text")
            ]
            joined = "\n".join(p for p in parts if p)
            if joined.strip():
                return joined
    return ""


class CrossFamilyError(ValueError):
    """Raised when the selected judge belongs to the same model family as a subject."""


class UnblindingError(ValueError):
    """Raised when a dossier fails verify_blinded() before judging."""


class JudgeParseError(ValueError):
    """Raised when a judge JSON reply cannot be parsed or violates the M1-M5 schema."""


def model_family(model: str | None) -> str:
    """Return canonical model family ('claude', 'gemini', 'gpt', 'deepseek', 'glm', ...)."""
    m = str(model or "").lower().strip()
    if not m:
        return ""
    m = m.rsplit("/", 1)[-1]
    m = re.sub(r"^(?:[a-z]{2}\.)?(?:anthropic|openai|google|meta|mistral|deepseek|zhipu)[.:]", "", m)
    word = (re.match(r"[a-z]+", m) or [""])[0]
    if word in _TIER_WORDS:
        return ""
    return {
        "o": "gpt",
        "codex": "gpt",
        "astra": "gpt",
        "sol": "gpt",
        "luna": "gpt",
        "opus": "claude",
        "sonnet": "claude",
        "haiku": "claude",
        "fable": "claude",
        "neon": "gemini",
        "carbon": "gemini",
        "hydrogen": "gemini",
    }.get(word, word)


def infer_family(model: str | None, backend: str | None = None) -> str:
    """Infer model family from model ID, falling back to backend default if generic/unset."""
    fam = model_family(model)
    if fam:
        return fam
    if backend:
        return _BACKEND_DEFAULT_FAMILY.get(backend.lower().strip(), "")
    return ""


def enforce_cross_family(
    subject_models: list[str],
    judge_model: str | None,
    *,
    subject_backend: str | None = None,
    judge_backend: str | None = None,
    allow_same_family: bool = False,
) -> tuple[str, list[str]]:
    """Verify judge_model is cross-family relative to subject_models/subject_backend.

    Returns (judge_family, subject_families). Raises CrossFamilyError on mismatch
    or unknown judge family unless allow_same_family=True.
    """
    jfam = infer_family(judge_model, judge_backend)
    sfams = [infer_family(m, subject_backend) for m in (subject_models or [""])]
    sfams = [f for f in sfams if f]
    if not jfam and not allow_same_family:
        raise CrossFamilyError(
            f"Cannot verify cross-family judge for model={judge_model!r} backend={judge_backend!r}; "
            "pass a recognized cross-family model/backend or --allow-same-family for debugging."
        )
    if not allow_same_family:
        for sfam in sfams:
            if sfam == jfam:
                raise CrossFamilyError(
                    f"Refusing same-family judge ({judge_model or judge_backend}: family={jfam!r}) "
                    f"for subject family={sfam!r}; use a cross-family judge or --allow-same-family."
                )
    return jfam, sorted(set(sfams))


@dataclass(frozen=True)
class OrderingPrompt:
    """A single blinded pairwise prompt for one Alpha/Beta slot assignment."""

    ordering: str  # "treat_first" or "ctrl_first"
    alpha_arm: str  # "treat" or "ctrl"
    beta_arm: str   # "ctrl" or "treat"
    prompt: str


def _assert_blinded(label: str, dossier: str) -> None:
    leaks = scrubber.verify_blinded(dossier)
    if leaks:
        raise UnblindingError(f"{label} dossier failed blinding check: {leaks}")


def _score_range_label(spec: dict[str, Any]) -> str:
    if spec["allow_na"]:
        return '0..2 or "N/A"'
    lo, hi = spec["range"]
    return f"{lo}..{hi}"


def build_judge_prompt(
    checkpoint_prompt: str,
    answer_key: str,
    alpha_dossier: str,
    beta_dossier: str,
) -> str:
    """Build a strictly blinded pairwise prompt comparing Candidate Alpha vs Candidate Beta."""
    _assert_blinded("Alpha", alpha_dossier)
    _assert_blinded("Beta", beta_dossier)

    rubric_lines = "\n".join(
        f"- {mid} ({RUBRIC_SPEC[mid]['name']}, {_score_range_label(RUBRIC_SPEC[mid])}): "
        f"{RUBRIC_SPEC[mid]['description']}"
        for mid in MILESTONES
    )

    return (
        "You are an impartial mathematical research evaluator comparing two anonymized "
        "discovery attempts (Candidate Alpha and Candidate Beta) forked from the same checkpoint.\n"
        "Judge strictly from the provided mathematical artifacts, script outputs, and diffs.\n\n"
        "## Checkpoint Problem Statement\n"
        f"{checkpoint_prompt.strip()}\n\n"
        "## Reference Answer Key (Judge-Only)\n"
        f"{(answer_key or '(none provided)').strip()}\n\n"
        "## Milestone Rubric (M1-M5)\n"
        f"{rubric_lines}\n\n"
        "## Candidate Alpha\n"
        f"{alpha_dossier.strip()}\n\n"
        "## Candidate Beta\n"
        f"{beta_dossier.strip()}\n\n"
        "## Output Format\n"
        "Return ONLY valid JSON matching this schema (no markdown commentary outside the JSON):\n"
        "{\n"
        '  "alpha": {\n'
        '    "M1": 0, "M2": 0, "M3": 0, "M4": "N/A", "M5": 0,\n'
        '    "evidence": {"M1": "...", "M2": "...", "M3": "...", "M4": "...", "M5": "..."}\n'
        "  },\n"
        '  "beta": {\n'
        '    "M1": 0, "M2": 0, "M3": 0, "M4": "N/A", "M5": 0,\n'
        '    "evidence": {"M1": "...", "M2": "...", "M3": "...", "M4": "...", "M5": "..."}\n'
        "  },\n"
        '  "winner": "Alpha | Beta | Tie",\n'
        '  "rationale": "short artifact-grounded comparison"\n'
        "}\n"
    )


def build_swapped_prompts(
    checkpoint_prompt: str,
    answer_key: str,
    treat_dossier: str,
    ctrl_dossier: str,
) -> tuple[OrderingPrompt, OrderingPrompt]:
    """Build both position-swapped prompts: (Alpha=Treat, Beta=Ctrl) and (Alpha=Ctrl, Beta=Treat)."""
    p_treat_first = build_judge_prompt(checkpoint_prompt, answer_key, treat_dossier, ctrl_dossier)
    p_ctrl_first = build_judge_prompt(checkpoint_prompt, answer_key, ctrl_dossier, treat_dossier)
    return (
        OrderingPrompt(ordering="treat_first", alpha_arm="treat", beta_arm="ctrl", prompt=p_treat_first),
        OrderingPrompt(ordering="ctrl_first", alpha_arm="ctrl", beta_arm="treat", prompt=p_ctrl_first),
    )


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        raise JudgeParseError("Empty judge response")
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        raise JudgeParseError(f"Invalid JSON from judge: {e}") from e
    if not isinstance(obj, dict):
        raise JudgeParseError("Judge JSON root must be an object")
    return obj


def _validate_side_scores(side: Any, label: str) -> dict[str, int | str]:
    if not isinstance(side, dict):
        raise JudgeParseError(f"Missing or non-object '{label}' scores")
    out: dict[str, int | str] = {}
    for mid in MILESTONES:
        if mid not in side:
            raise JudgeParseError(f"Missing {mid} in '{label}'")
        val = side[mid]
        spec = RUBRIC_SPEC[mid]
        if spec["allow_na"] and (val is None or (isinstance(val, str) and val.strip().upper() in ("N/A", "NA"))):
            out[mid] = "N/A"
            continue
        if isinstance(val, bool) or not isinstance(val, int):
            raise JudgeParseError(f"Invalid {mid}={val!r} in '{label}' (expected integer)")
        lo, hi = spec["range"]
        if val < lo or val > hi:
            raise JudgeParseError(f"Out-of-range {mid}={val} in '{label}' (expected {lo}..{hi})")
        out[mid] = val
    return out


def milestone_total(scores: dict[str, int | str]) -> int:
    """Total milestone score (treating 'N/A' on M4 as 0)."""
    return sum(int(scores[m]) for m in MILESTONES if isinstance(scores[m], int))


def parse_judge_response(raw: str) -> dict[str, Any]:
    """Parse and validate a judge reply against the M1-M5 rubric JSON schema."""
    obj = _extract_json_object(raw)
    alpha = _validate_side_scores(obj.get("alpha"), "alpha")
    beta = _validate_side_scores(obj.get("beta"), "beta")
    winner_raw = str(obj.get("winner") or "").strip().lower()
    winner_map = {"alpha": "Alpha", "beta": "Beta", "tie": "Tie"}
    if winner_raw not in winner_map:
        raise JudgeParseError(f"Invalid winner {obj.get('winner')!r}; expected Alpha, Beta, or Tie")
    return {
        "alpha": alpha,
        "beta": beta,
        "alpha_total": milestone_total(alpha),
        "beta_total": milestone_total(beta),
        "winner": winner_map[winner_raw],
        "rationale": str(obj.get("rationale") or "").strip(),
    }


def _map_winner_to_arm(parsed: dict[str, Any], ordering: str) -> str:
    w = parsed["winner"]
    if w == "Tie":
        return "Tie"
    if ordering == "treat_first":
        return "Treat" if w == "Alpha" else "Ctrl"
    if ordering == "ctrl_first":
        return "Ctrl" if w == "Alpha" else "Treat"
    raise ValueError(f"Unknown ordering: {ordering}")


def _mean_milestone(v1: int | str, v2: int | str) -> float | str:
    nums = [v for v in (v1, v2) if isinstance(v, int)]
    if not nums:
        return "N/A"
    return sum(nums) / len(nums)


def aggregate_pair(treat_first: dict[str, Any], ctrl_first: dict[str, Any]) -> dict[str, Any]:
    """Aggregate the two position-swapped judgements for one (checkpoint, replicate) pair.

    Inconsistent order flips collapse to 'Tie'; strict wins require 2/2 agreement.
    """
    w1 = _map_winner_to_arm(treat_first, "treat_first")
    w2 = _map_winner_to_arm(ctrl_first, "ctrl_first")
    if w1 == "Treat" and w2 == "Treat":
        verdict = "Treat"
    elif w1 == "Ctrl" and w2 == "Ctrl":
        verdict = "Ctrl"
    else:
        verdict = "Tie"

    consistent = w1 == w2
    order_flip = {w1, w2} == {"Treat", "Ctrl"}

    treat_scores: dict[str, float | str] = {}
    ctrl_scores: dict[str, float | str] = {}
    deltas: dict[str, float | None] = {}
    for mid in MILESTONES:
        t_val = _mean_milestone(treat_first["alpha"][mid], ctrl_first["beta"][mid])
        c_val = _mean_milestone(treat_first["beta"][mid], ctrl_first["alpha"][mid])
        treat_scores[mid] = t_val
        ctrl_scores[mid] = c_val
        if isinstance(t_val, (int, float)) and isinstance(c_val, (int, float)):
            deltas[mid] = round(t_val - c_val, 4)
        else:
            deltas[mid] = None

    return {
        "verdict": verdict,
        "treat_first_winner": w1,
        "ctrl_first_winner": w2,
        "consistent": consistent,
        "order_flip": order_flip,
        "treat_scores": treat_scores,
        "ctrl_scores": ctrl_scores,
        "milestone_deltas": deltas,
    }


def aggregate_batch(pair_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute strict win rate (2/2), net win (W - L)/N, and mean per-milestone deltas."""
    n = len(pair_results)
    wins = sum(1 for r in pair_results if r["verdict"] == "Treat")
    losses = sum(1 for r in pair_results if r["verdict"] == "Ctrl")
    ties = sum(1 for r in pair_results if r["verdict"] == "Tie")
    consistent = sum(1 for r in pair_results if r.get("consistent"))
    flips = sum(1 for r in pair_results if r.get("order_flip"))

    milestone_deltas: dict[str, float | None] = {}
    for mid in MILESTONES:
        vals = [r["milestone_deltas"][mid] for r in pair_results if r["milestone_deltas"].get(mid) is not None]
        milestone_deltas[mid] = round(sum(vals) / len(vals), 4) if vals else None

    return {
        "n": n,
        "strict_wins": wins,
        "strict_losses": losses,
        "ties": ties,
        "strict_win_fraction": f"{wins}/{n}",
        "strict_win_rate": round(wins / n, 4) if n else 0.0,
        "net_win": round((wins - losses) / n, 4) if n else 0.0,
        "consistent_pairs": consistent,
        "order_flips": flips,
        "milestone_deltas": milestone_deltas,
    }


def _clean_env() -> dict[str, str]:
    keep = {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
    return {
        k: v for k, v in os.environ.items()
        if k in keep or not (k.startswith("CLAUDE") or k.startswith("CODEX"))
    } | {"HOOKS_QUIET": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def call_judge_model(
    prompt: str,
    cwd: Path,
    *,
    backend: str,
    model: str | None = None,
    effort: str = "medium",
    timeout: int = 900,
) -> dict[str, Any]:
    """Invoke a cross-family judge backend with network tools disabled."""
    if backend == "antigravity":
        prompt_file: Path | None = None
        cmd = ["agy", "--output-format", "json", "--disable-slash-commands", "--sandbox"]
        if len(prompt.encode("utf-8")) >= 60_000:
            prompt_file = cwd / ".judge-prompt.md"
            prompt_file.write_text(prompt, encoding="utf-8")
            cmd += ["--mode", "auto"]
            p_arg = (
                f"--print=Read the entire file {prompt_file.name} "
                "(continuing with ByteOffset if truncated) and follow its instructions exactly."
            )
        else:
            p_arg = f"--print={prompt}"
        if model:
            cmd += ["--model", model]
        if effort and not agy_model_has_effort(model):
            cmd += ["--effort", effort]
        cmd.append(p_arg)
        try:
            r = subprocess.run(cmd, cwd=cwd, env=_clean_env(), capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=timeout)
        finally:
            if prompt_file is not None:
                prompt_file.unlink(missing_ok=True)
        if r.returncode != 0:
            raise RuntimeError(f"agy judge failed ({r.returncode}): {r.stderr[-400:]}")
        is_json = r.stdout.strip().startswith("{")
        raw = json.loads(r.stdout) if is_json else {"result": r.stdout}
        text = _extract_ag_result(raw)
        if not text:
            if is_json:
                raise JudgeParseError(
                    f"Empty agy judge response (status={raw.get('status')!r}, error={raw.get('error')!r})"
                )
            text = r.stdout
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
        return {"raw": raw, "text": text, "usage": usage, "cost_usd": raw.get("total_cost_usd")}

    if backend == "claude":
        cmd = [
            "claude", "-p", "--output-format", "json", "--no-session-persistence",
            *ISOLATE, "--settings", '{"advisorModel": ""}',
        ]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        r = subprocess.run(cmd, cwd=cwd, env=_clean_env(), capture_output=True, text=True,
                           input=prompt, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"claude judge failed ({r.returncode}): {r.stderr[-400:]}")
        raw = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"result": r.stdout}
        text = str(raw.get("result") or r.stdout)
        usage = raw.get("modelUsage") if isinstance(raw.get("modelUsage"), dict) else {}
        return {"raw": raw, "text": text, "usage": usage, "cost_usd": raw.get("total_cost_usd")}

    raise ValueError(f"Unsupported judge backend: {backend}")


def judge_pair(
    checkpoint_prompt: str,
    answer_key: str,
    treat_dossier: str,
    ctrl_dossier: str,
    cwd: Path,
    *,
    subject_models: list[str],
    subject_backend: str | None = None,
    judge_backend: str = "antigravity",
    judge_model: str | None = None,
    judge_effort: str = "medium",
    allow_same_family: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run (or in dry_run, build) position-swapped cross-family pairwise judging."""
    jfam, sfams = enforce_cross_family(
        subject_models,
        judge_model,
        subject_backend=subject_backend,
        judge_backend=judge_backend,
        allow_same_family=allow_same_family,
    )
    p1, p2 = build_swapped_prompts(checkpoint_prompt, answer_key, treat_dossier, ctrl_dossier)
    if dry_run:
        return {
            "dry_run": True,
            "judge_backend": judge_backend,
            "judge_model": judge_model or "",
            "judge_family": jfam,
            "subject_families": sfams,
            "orderings": {
                "treat_first": {"alpha_arm": p1.alpha_arm, "beta_arm": p1.beta_arm, "prompt": p1.prompt},
                "ctrl_first": {"alpha_arm": p2.alpha_arm, "beta_arm": p2.beta_arm, "prompt": p2.prompt},
            },
        }
    r1 = call_judge_model(p1.prompt, cwd, backend=judge_backend, model=judge_model, effort=judge_effort)
    r2 = call_judge_model(p2.prompt, cwd, backend=judge_backend, model=judge_model, effort=judge_effort)
    parsed1 = parse_judge_response(r1["text"])
    parsed2 = parse_judge_response(r2["text"])
    agg = aggregate_pair(parsed1, parsed2)
    return {
        "dry_run": False,
        "judge_backend": judge_backend,
        "judge_model": judge_model or "",
        "judge_family": jfam,
        "subject_families": sfams,
        "treat_first": parsed1,
        "ctrl_first": parsed2,
        "judge_usage": {
            "treat_first": r1.get("usage") or {},
            "ctrl_first": r2.get("usage") or {},
        },
        "judge_cost_usd": (
            round(float(r1.get("cost_usd") or 0) + float(r2.get("cost_usd") or 0), 6)
            if (r1.get("cost_usd") is not None or r2.get("cost_usd") is not None)
            else None
        ),
        **agg,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Position-swapped cross-family pairwise judge (M1-M5)")
    ap.add_argument("--treat", help="Path to scrubbed Treatment dossier markdown")
    ap.add_argument("--ctrl", help="Path to scrubbed Control dossier markdown")
    ap.add_argument("--prompt", default="Evaluate mathematical discovery progress from the checkpoint.",
                    help="Checkpoint prompt text")
    ap.add_argument("--answer-key", help="Optional path to judge-only answer_key.md")
    ap.add_argument("--subject-model", action="append", default=[],
                    help="Subject model id(s) to guard against same-family judging")
    ap.add_argument("--subject-backend", default="claude", choices=("claude", "antigravity", "codex"))
    ap.add_argument("--grader-backend", default="antigravity", choices=("claude", "antigravity"))
    ap.add_argument("--grader", default="gemini-4-neon-high", help="Cross-family judge model id")
    ap.add_argument("--grader-effort", default="medium", choices=("low", "medium", "high"))
    ap.add_argument("--allow-same-family", action="store_true",
                    help="Explicitly override the cross-family judge guard for debugging")
    ap.add_argument("--dry-run", action="store_true", help="Build swapped prompts with zero model calls")
    ap.add_argument("--out", help="Optional path to write JSON output")
    a = ap.parse_args(argv)

    if a.treat and a.ctrl:
        treat_dossier = Path(a.treat).read_text(encoding="utf-8")
        ctrl_dossier = Path(a.ctrl).read_text(encoding="utf-8")
    elif a.dry_run:
        treat_dossier = "## Statements & Hypotheses Tried\nTested n=15 and isolated the parity obstruction.\n"
        ctrl_dossier = "## Statements & Hypotheses Tried\nChecked n=3,5,7 and left parity open.\n"
    else:
        ap.error("--treat and --ctrl are required unless --dry-run is set")

    answer_key = Path(a.answer_key).read_text(encoding="utf-8") if a.answer_key else ""
    res = judge_pair(
        a.prompt,
        answer_key,
        treat_dossier,
        ctrl_dossier,
        Path.cwd(),
        subject_models=a.subject_model,
        subject_backend=a.subject_backend,
        judge_backend=a.grader_backend,
        judge_model=a.grader,
        judge_effort=a.grader_effort,
        allow_same_family=a.allow_same_family,
        dry_run=a.dry_run,
    )
    out_text = json.dumps(res, indent=2, sort_keys=True) + "\n"
    if a.out:
        Path(a.out).write_text(out_text, encoding="utf-8")
    else:
        print(out_text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
