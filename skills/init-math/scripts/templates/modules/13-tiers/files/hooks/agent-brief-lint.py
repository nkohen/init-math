"""agent-brief-lint: nudge when a dispatch brief asks the agent to run or time a long job,
or when a worker or proof brief does not record its known-results check.

Event: PreToolUse, action `spawn` (an agent is about to be dispatched).

1. Long jobs. A dispatched agent cannot wait for a job that outlives its turn: the job keeps
   running with nobody to read its result, or dies with the agent. So a brief that says "run
   the full sweep yourself" or "time a few representative cases" sets the agent up to orphan
   the job. The split that works: the agent validates on one seconds-scale known-answer case
   and RETURNS the exact command; the coordinator runs the long job. See
   docs/discipline/tiers.md.
2. Known results (only when the project has `wiki/known-results/`). A worker brief (worker,
   exp-worker, lean-worker), or a general agent's brief that asks for a proof or a brick,
   carries a line `Known-results checked: <records consulted | none relevant>`. A line that
   names a record also says "cite" (don't re-prove) or gives the reason to re-prove. Without
   it, a result already in the catalog gets proved again. See docs/discipline/known-results.md.

When the harness hides the brief from hooks (Codex), neither check can run; the worker's
charter tells it to do the known-results lookup itself when its brief has no such line.

Nudge, not a ban: fires once per distinct brief; re-issuing the same dispatch proceeds.
Bypass: AGENT_BRIEF_OK=1 in the environment.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "agent-brief-lint"

_UNITS = r"(?:items?|cases?|instances?|inputs?|parameters?|runs?|jobs?)"
TELLS = [
    re.compile(r"\bcost[-\s]?prob(?:e|es|ing)\b", re.I),
    re.compile(r"\btim(?:e|ing)\s+(?:(?:a\s+few|several|some|a\s+handful\s+of|the|\d+)\s+)?"
               r"(?:representative\s+|typical\s+|heaviest\s+)?" + _UNITS + r"\b", re.I),
    re.compile(r"\b(?:project|estimate|measure|profile)\s+the\s+per[-\s]?" + _UNITS + r"\s+cost\b", re.I),
    re.compile(r"\brun\s+the\s+(?:full\s+|whole\s+|complete\s+|entire\s+)?"
               r"(?:sweep|search|census|build|computation)\s+yourself\b", re.I),
    # "you run/launch the full sweep": second-person only, so "I will run the full sweep
    # after you return" (the coordinator's own plan) does not match.
    re.compile(r"\byou(?:\s+should|\s+must|\s+will|\s+can)?\s+(?:then\s+)?(?:run|launch|start)\s+the\s+"
               r"(?:full|whole|complete|entire)\s+(?:sweep|search|census|build|computation)\b", re.I),
]
# "do not run it in the background" is the CORRECT instruction, so background wording is
# deliberately not a tell.

LONG_JOB = (
    "This brief asks the dispatched agent to run or time a long job (matched: {hits}). "
    "A dispatched agent cannot wait for a job that outlives its turn, so the job is orphaned "
    "and its result lost. Instead: have the agent validate on ONE seconds-scale known-answer "
    "case and RETURN the exact run command; you (the coordinator) run the long job and any "
    "multi-minute timing probe. Also restate in the brief: do not background anything. "
    "See docs/discipline/tiers.md."
)

WORKERS = {"worker", "exp-worker", "lean-worker"}
GENERIC = {"", "general-purpose", "general", "default", "claude"}
# A general agent's brief that asks for a proof or a unit of work (not a review or a search).
PROOF_INTENT = re.compile(r"\bprove\b|\bproof brick\b|^\s*Sub-goal\s*:|\bbrick\b", re.I | re.M)
KR_LINE = re.compile(r"^[\s>*_-]*Known[- ]results checked[*_]*\s*:[*_]*(.*)$", re.I | re.M)
KR_NONE = re.compile(r"\bnone\b|\bnothing\b|\bno (?:match|matching|relevant|such)\b|\bnot found\b", re.I)
KR_DISPOSED = re.compile(r"\bcit(?:e|ed|ing)\b|re-?prov|\breason\b|\bbecause\b", re.I)
KR_PLACEHOLDER = re.compile(r"<[^>]*\brecords?\b[^>]*>", re.I)  # the template's unfilled slot

KR_MISSING = (
    "This is a worker or proof brief with no `Known-results checked:` line. Look the object up "
    "in wiki/known-results/ under every name it goes by (SEARCH-ALIASES.md, \"Problem names\"), "
    "then add the line: the records consulted, or \"none relevant\". A record that covers the "
    "task goes in as \"cite, don't re-prove: <record, result>\", or with the reason to re-prove. "
    "Why: a result already in the catalog is otherwise proved again. "
    "See docs/discipline/known-results.md."
)
KR_UNDISPOSED = (
    "The brief's `Known-results checked:` line names a record but says neither \"cite, don't "
    "re-prove\" nor a reason to re-prove it. Say which, for each record that covers the task. "
    "See docs/discipline/known-results.md."
)


def known_results_problem(ev: _payload.Event) -> str:
    """The known-results message for this brief, or "" when it is fine or not in scope."""
    if not (Path(ev.root) / "wiki" / "known-results").is_dir():
        return ""
    agent = (ev.agent_type or "").strip()
    if agent not in WORKERS and not (agent in GENERIC and PROOF_INTENT.search(ev.prompt)):
        return ""
    m = KR_LINE.search(ev.prompt)
    if not m:
        return KR_MISSING
    value = m.group(1)  # the field's line, plus any indented continuation lines
    for ln in ev.prompt[m.end():].split("\n")[1:]:
        if not ln.strip() or not ln.startswith((" ", "\t")):
            break
        value += " " + ln.strip()
    if not value.strip() or KR_PLACEHOLDER.search(value):
        return KR_MISSING
    if KR_NONE.search(value) or KR_DISPOSED.search(value):
        return ""
    return KR_UNDISPOSED


def main(ev: _payload.Event) -> None:
    if ev.action != "spawn" or not ev.prompt:
        return
    if os.environ.get("AGENT_BRIEF_OK") == "1":
        return
    hits = [m.group(0) for t in TELLS for m in [t.search(ev.prompt)] if m]
    messages = [LONG_JOB.format(hits="; ".join(repr(h) for h in hits))] if hits else []
    kr = known_results_problem(ev)
    if kr:
        messages.append(kr)
    if not messages:
        return
    key = "|".join(h.lower() for h in hits) + "|" + kr[:40] + "\n" + ev.prompt[:200]
    _payload.nudge_once(ev, HOOK, key, "\n".join(messages))


if __name__ == "__main__":
    _payload.run(main, HOOK)
