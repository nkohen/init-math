"""worker-model-guard: block unjustified strong-model worker overrides and nudge generic dispatches.

Event: PreToolUse, action `spawn` (Claude `Agent`/`Task`, Antigravity `swarm(action="add")` /
`invoke_subagent`). Shipped to Claude Code and Antigravity projects (`@claude+antigravity/`).

1. Named worker agents (from `project.toml` `[tiers] worker_agents`):
   If the dispatch specifies `model` requesting a strong/frontier model (matching `strong`,
   containing `opus`, `pro`, `astra`, `fable`, `neon`, or `inherit`, or differing from the
   configured worker model/tier), block unless the brief has `strong-override: <reason>`
   (>= 8 chars) or `WORKER_MODEL_OK=1` is set in the environment (logged to `logs/feedback.jsonl`
   with `category: "worker-model-override"`).

2. Generic / unset agent types (`""`, `"general-purpose"`, `"general"`, `"default"`):
   If `model` is unset or strong, and the brief is neither a Rule 9 adjudicator brief
   (`adjudicat` / `standing disagreement` / `RULE 9`) nor carries `strong-agent-reason: <reason>`
   (>= 8 chars), refuse once (`nudge_once`) asking to dispatch a named worker or state
   `strong-agent-reason:`.

Bypass: WORKER_MODEL_OK=1 (logged for worker overrides; allows generic dispatches).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "worker-model-guard"

DEFAULT_WORKERS = frozenset({
    "worker", "fix-worker", "exp-worker", "lean-worker", "lit-search", "writer", "simplifier",
})
GENERIC = frozenset({"", "general-purpose", "general", "default"})
STRONG_TOKENS = ("opus", "pro", "astra", "fable", "neon", "inherit")

STRONG_OVERRIDE_RE = re.compile(
    r"^[ \t>*_-]*`?strong[- ]override[`*_]*\s*:[*_ \t]*(.*)$", re.I | re.M
)
STRONG_AGENT_REASON_RE = re.compile(
    r"^[ \t>*_-]*`?strong[- ]agent[- ]reason[`*_]*\s*:[*_ \t]*(.*)$", re.I | re.M
)
RULE9_RE = re.compile(r"adjudicat|standing disagreement|\bRULE\s*9\b", re.I)

MIN_REASON_LEN = 8


def load_tiers(root: str, harness: str) -> tuple[set[str], str, str]:
    """Return `(worker_agents, strong_model, worker_model)` from project.toml `[tiers]`."""
    cfg: dict = {}
    try:
        import tomllib
        with open(Path(root) / "project.toml", "rb") as fh:
            cfg = tomllib.load(fh)
    except (ImportError, OSError, ValueError):
        pass
    tiers = cfg.get("tiers")
    if not isinstance(tiers, dict):
        tiers = {}
    workers_raw = tiers.get("worker_agents")
    if isinstance(workers_raw, list):
        workers = {str(w).strip() for w in workers_raw if str(w).strip()}
    else:
        workers = set(DEFAULT_WORKERS)
    h_tiers = tiers.get(harness)
    if not isinstance(h_tiers, dict):
        h_tiers = {}
    strong = str(h_tiers.get("strong") or tiers.get("strong") or "").strip().lower()
    worker = str(h_tiers.get("worker") or tiers.get("worker") or "").strip().lower()
    return workers, strong, worker


def _clean_reason(raw: str) -> str:
    return raw.strip().strip("`*_ ").strip()


def _extract_reason(pattern: re.Pattern[str], text: str) -> str:
    for m in pattern.finditer(text):
        reason = _clean_reason(m.group(1))
        if len(reason) >= MIN_REASON_LEN:
            return reason
    return ""


def _is_worker_model(req_low: str, worker_model: str) -> bool:
    if not worker_model:
        return False
    if req_low == worker_model:
        return True
    if len(worker_model) >= 4 and worker_model in req_low and not any(t in req_low for t in STRONG_TOKENS):
        return True
    if len(req_low) >= 4 and req_low in worker_model.split("-"):
        return True
    return False


def is_strong_or_nonworker(req_model: str, strong_model: str, worker_model: str) -> bool:
    """Return True when an explicit `model` asks for a strong/frontier model or differs from `worker`."""
    req_low = req_model.strip().lower()
    if not req_low:
        return False
    if strong_model and (req_low == strong_model or (len(strong_model) >= 3 and strong_model in req_low)):
        return True
    if any(tok in req_low for tok in STRONG_TOKENS):
        return True
    if worker_model and not _is_worker_model(req_low, worker_model):
        return True
    return False


def _close_dispatch(ev: _payload.Event) -> None:
    """Close a foreground `sent` row written in parallel by dispatch-record.py when refused."""
    tid = str(ev.raw.get("tool_use_id") or "")
    if not tid or ev.raw.get("agent_id"):
        return
    try:
        import _dispatch_state as ds  # noqa: E402
        ds.record(ev.root, {"ev": "returned", "id": tid, "blocked": True})
    except (ImportError, OSError):
        pass


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse" or ev.action != "spawn":
        return
    ti = ev.raw.get("tool_input")
    if not isinstance(ti, dict):
        ti = {}
    req_model = str(ti.get("model") or "").strip()
    agent = (ev.agent_type or "").strip()
    agent_low = agent.lower()
    workers, strong_model, worker_model = load_tiers(ev.root, ev.harness)
    brief = _payload.brief_text(ev.prompt, ev.root) if ev.prompt else ""
    env_ok = os.environ.get("WORKER_MODEL_OK") == "1"

    if agent in workers or agent_low in workers:
        if not req_model or not is_strong_or_nonworker(req_model, strong_model, worker_model):
            return
        reason = _extract_reason(STRONG_OVERRIDE_RE, brief)
        if reason or env_ok:
            _payload.log(
                ev.root,
                "feedback",
                {
                    "category": "worker-model-override",
                    "kind": "override",
                    "hook": HOOK,
                    "harness": ev.harness,
                    "agent_type": agent,
                    "requested_model": req_model,
                    "configured_worker": worker_model,
                    "via": "brief" if reason else "env",
                    "reason": reason or "WORKER_MODEL_OK=1",
                },
            )
            return
        _close_dispatch(ev)
        _payload.block(
            f"[{HOOK}] Worker agent {agent!r} cannot run with strong/non-worker model {req_model!r} "
            f"(configured worker model: {worker_model or 'agent default'}). Omit `model` to use the "
            "worker charter's model, or justify the escalation in the brief with "
            "`strong-override: <reason>` (at least 8 characters)."
        )
        return

    if agent_low in GENERIC:
        if env_ok:
            return
        if req_model and not is_strong_or_nonworker(req_model, strong_model, worker_model):
            return
        if RULE9_RE.search(brief) or _extract_reason(STRONG_AGENT_REASON_RE, brief):
            return
        key = "|".join(["generic", agent_low, req_model.lower(), ev.session_id or brief[:200]])
        _payload.nudge_once(
            ev,
            HOOK,
            key,
            f"Dispatching `{agent or 'unset'}` without a worker model runs on the strong/session tier. "
            "Prefer a named worker (`worker`, `fix-worker`, `exp-worker`, `lean-worker`, `lit-search`), "
            "pass a worker model, or state `strong-agent-reason: <why a named worker cannot do this>` "
            "in the brief (Rule 9 adjudicator briefs are exempt).",
        )


if __name__ == "__main__":
    _payload.run(main, HOOK)
