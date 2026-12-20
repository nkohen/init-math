#!/usr/bin/env python3
"""tie-predispatch: before an agent is dispatched on a research task, check that its brief
says which research question the task moves (a `## Question tie` block).

Fires on a spawn (agent dispatch) when ALL hold:
  * the agent is a worker (exp-worker, lean-worker, worker), or a general agent whose
    brief reads like a research task (names a conjecture id, an experiments/ path, a
    `@residue`, a sweep, a driver, a proof brick, a .lean file);
  * the brief has no `Question tie` heading and no one-line `tie: Qxxx / A<n>` pointer;
  * the brief does not say it needs no tie: a line `No question tie: <reason>` or
    `tie: exempt (literature search / scouting / review)` (bin/tie-check's form), or a
    `kind: fix` / `kind: wording` line (a fix round or a wording-only change);
  * this dispatch has not been nudged before in the session. The nudge is keyed on the agent
    and the task it names (conjecture ids, experiment paths), not the wording, so re-issuing
    proceeds even when the brief was edited.
Reviewers and search agents never trigger: a review or a search spends no research compute.
A brief that only writes up results, or only ingests sources (names the ingest skill or writes
to wiki/raw, wiki/concepts or wiki/known-results), and runs no computation (an exp-run, a
sweep, a driver, Lean, or a program named in project.toml's [stack] run_cmd or
research_commands, such as the project's computer algebra system) is exempt. A brief file the prompt points to
(_payload.brief_text) is read as part of the brief, so a tie or an exemption written there counts.

When the harness hides the brief from hooks (Codex encrypts it), the tie cannot be read,
so a worker dispatch gets a once-per-session reminder instead of a check.

Bypass: set TIE_OK=1 or HOOKS_QUIET=1 in the environment, or re-issue the identical dispatch.
Failure: fails open (the dispatch proceeds) with a warning and a logged traceback.
Explained in docs/discipline/question-ties.md.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402
import tomllib  # noqa: E402  (after _payload, which re-runs an old python3)

HOOK = "tie-predispatch"
WORKERS = {"exp-worker", "lean-worker", "worker"}
GENERIC = {"", "general-purpose", "general", "default", "claude"}
TASK_INTENT = re.compile(
    r"\bC\d{3}\b|experiments/[A-Za-z0-9_.-]+|@residue|bin/exp-run|\.lean\b|\bsorry\b|"
    r"\bbrick\b|\bsweep\b|\bdriver\b|\bfalsif", re.I)
HAS_TIE = re.compile(r"^#{1,6}\s*Question tie\b|\btie:\s*Q\d{3}\s*/\s*A\d+|\bQuestion tie\b",
                     re.I | re.M)
WRITE_UP = re.compile(r"\bwrite[- ]?up\b", re.I)
INGEST = re.compile(r"\bingest\b|wiki/(?:raw|concepts|known-results)/", re.I)
RUNS_COMPUTE = re.compile(r"bin/exp-run|\.lean\b|\bsweep\b|\bdriver\b", re.I)
# The same reading as bin/tie-check (EXEMPT): the reason's first character is not `*` or `_`,
# so an empty bold `**No question tie:**` gives none.
NO_TIE = re.compile(r"^[ \t>*_-]*No question tie[*_]*:[*_ \t]*[^\s*_]", re.I | re.M)
NO_TIE_LINE = re.compile(r"^[ \t>*_-]*No question tie\b.*$", re.I | re.M)  # not a tie block
EXEMPT = re.compile(r"^[ \t>*_-]*tie:\s*exempt\s*\(\s*(?:literature search|scouting|review)\b", re.I | re.M)

MESSAGE = (
    "This dispatch sends a {agent} agent on a research task, but its brief has no question "
    "tie.\nWhy: every task states which research question it moves and what each outcome "
    "would change, so the work can be judged before it is spent.\nWhat to do: add a "
    "`## Question tie` block (question: Qxxx / A<n>, via, kind, at least two `if ... → ...` "
    "outcomes including a failure branch; a bridge for a transfer; or kind explore with a "
    "cap and looking-for), lint it with "
    "`bin/tie-check -` (brief on stdin), and above smoke scale have the tie-auditor agent "
    "read it. See docs/discipline/question-ties.md.\nIf this is not a research task (a scout, "
    "a refactor, a review, a literature ingest), add the line `No question tie: <reason>` to "
    "the brief (or its brief file); for a fix round or a wording-only change, add `kind: fix` "
    "or `kind: wording`. Or re-issue the dispatch."
)

HIDDEN_MESSAGE = (
    "This harness hides a spawned agent's brief from hooks, so the question tie cannot be "
    "checked here. Before dispatching a worker on a research task, make sure its brief has a "
    "`## Question tie` block and lint it with `bin/tie-check -` (brief on stdin). See "
    "docs/discipline/question-ties.md. Reminder once per session; re-issue to proceed."
)


def is_task(agent: str, prompt: str) -> bool:
    if agent in WORKERS:
        return True
    if agent in GENERIC and TASK_INTENT.search(prompt):
        return not (WRITE_UP.search(prompt) and not RUNS_COMPUTE.search(prompt))
    return False


def project_programs(root: str) -> list[str]:
    """The project's own computation programs: [stack] run_cmd's command and research_commands."""
    try:
        with open(Path(root) / "project.toml", "rb") as f:
            stack = tomllib.load(f).get("stack") or {}
    except (OSError, tomllib.TOMLDecodeError):
        return []
    words = [str(stack.get("run_cmd") or "").split()[:1], [str(c) for c in stack.get("research_commands") or []]]
    names = {Path(w).name for ws in words for w in ws if w and "{" not in w}
    return sorted(n for n in names if len(n) > 1)


def computes(text: str, root: str) -> bool:
    if RUNS_COMPUTE.search(text):
        return True
    return any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text) for n in project_programs(root))


def exempt(text: str, root: str) -> bool:
    """The brief says it needs no tie, or is ingest-only with no computation."""
    if NO_TIE.search(text) or EXEMPT.search(text) or _payload.fix_kind(text):
        return True
    return bool(INGEST.search(text) and not computes(text, root))


def main(ev):
    if ev.action != "spawn" or os.environ.get("TIE_OK") == "1":
        return
    agent = (ev.agent_type or "").strip()
    prompt = ev.prompt or ""
    if ev.prompt_hidden:
        if agent in WORKERS:
            _payload.nudge_once(ev, HOOK, "hidden|" + (ev.session_id or "no-session"), HIDDEN_MESSAGE)
        return
    full = _payload.brief_text(prompt, ev.root)
    if not is_task(agent, full) or exempt(full, ev.root) or HAS_TIE.search(NO_TIE_LINE.sub("", full)):
        return
    task = sorted({m.group(0).lower() for m in TASK_INTENT.finditer(full)})
    key = "|".join([agent, ev.session_id or prompt[:400]] + task)
    _payload.nudge_once(ev, HOOK, key, MESSAGE.format(agent=agent or "general"))


if __name__ == "__main__":
    _payload.run(main, HOOK)
