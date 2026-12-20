"""agent-brief-lint: nudge when a dispatch brief asks the agent to run or time a long job,
or when a worker or proof brief does not record its known-results check.

Event: PreToolUse, action `spawn` (an agent is about to be dispatched).

1. Long jobs. A dispatched agent cannot wait for a job that outlives its turn: the job keeps
   running with nobody to read its result, or dies with the agent. So a brief that says "run
   the full sweep yourself" or "time a few representative cases" sets the agent up to orphan
   the job. The split that works: the agent validates on one seconds-scale known-answer case
   and RETURNS the exact command; the coordinator runs the long job. See
   docs/discipline/tiers.md. A review agent runs no job, so its brief is not checked for
   one: "the time parameters of the reduction" in a reading review is not a timing request.
2. Known results (only when the project has `wiki/known-results/`). A worker brief (worker,
   exp-worker, lean-worker), or a general agent's brief that asks for a proof or a brick,
   carries a line `Known-results checked: <records consulted | none relevant>`. A line that
   names a record also says "cite" (don't re-prove) or gives the reason to re-prove. Without
   it, a result already in the catalog gets proved again. See docs/discipline/known-results.md.

3. Cited statements. A reviewer brief's `CITED:` block (the gate-chain skill, "The brief")
   lists each result the text relies on, with its statement pasted from the source. An entry
   that names a result but pastes no statement ("Hall 1935, Theorem 1", or the
   bin/brief-scaffold placeholder left in) is listed: the reviewer reads only what it is
   given, so the citation comes back unchecked. `CITED: none` is fine.

4. Plan steps (only for a work folder with a proof plan, work/<slug>/plan.md). A worker brief,
   or a general agent's proof or brick brief, that names such a folder carries a line
   `plan-step: work/<slug>#<n>`; the step must exist, not be struck, and the plan must pass
   bin/plan-check with a review on its current text. Without it, a brick starts on a plan
   nobody reviewed, or on a step a plan failure already changed. See the proof-plan skill.
   A folder with no plan.md is never checked: short proofs are unchanged.

A brief file the prompt points to (_payload.brief_text) is read as part of the brief.
When the harness hides the brief from hooks (Codex), none of the checks can run; the worker's
charter tells it to do the known-results lookup itself when its brief has no such line.

Nudge, not a ban: fires once per agent, finding and session; re-issuing the dispatch
proceeds, edited or not.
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
    # a determiner or a modifier is required: "time the cases", "time representative runs",
    # not the noun phrase "time parameters" (of a reduction, in a reading review)
    re.compile(r"\btim(?:e|ing)\s+(?:(?:a\s+few|several|some|a\s+handful\s+of|the|all|\d+)\s+"
               r"(?:representative\s+|typical\s+|heaviest\s+)?|(?:representative|typical|heaviest)\s+)"
               + _UNITS + r"\b", re.I),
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
REVIEWERS = {"claim-auditor", "proof-referee", "red-team", "cold-reader", "expositor", "provenance",
             "tie-auditor"}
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


def known_results_problem(ev: _payload.Event, brief: str) -> str:
    """The known-results message for this brief, or "" when it is fine or not in scope."""
    if not (Path(ev.root) / "wiki" / "known-results").is_dir():
        return ""
    agent = (ev.agent_type or "").strip()
    if agent not in WORKERS and not (agent in GENERIC and PROOF_INTENT.search(brief)):
        return ""
    m = KR_LINE.search(brief)
    if not m:
        return KR_MISSING
    value = m.group(1)  # the field's line, plus any indented continuation lines
    for ln in brief[m.end():].split("\n")[1:]:
        if not ln.strip() or not ln.startswith((" ", "\t")):
            break
        value += " " + ln.strip()
    if not value.strip() or KR_PLACEHOLDER.search(value):
        return KR_MISSING
    if KR_NONE.search(value) or KR_DISPOSED.search(value):
        return ""
    return KR_UNDISPOSED


CITED_HEAD = re.compile(r"^[\s>*_-]*CITED[*_]*\s*:[*_]*[ \t]*(.*)$", re.M)
CITED_NONE = re.compile(r"^\W*(?:none|nothing|n/?a|-)\b", re.I)
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_SEP = re.compile(r":\s|\s[\u2014\u2013-]\s|\s=\s")
_QUOTED = re.compile(r"[\"\u201c\u2018'][^\"\u201d\u2019']{12,}[\"\u201d\u2019']")
_STUB = re.compile(r"<[^>]*\b(?:statement|paste|quote)\b[^>]*>|^\W*(?:see|as in|per|cf\.?)\b"
                   r"|\b(?:statement (?:to (?:be )?paste|omitted|not (?:pasted|supplied))|tbd|todo)\b", re.I)


def cited_entries(brief: str) -> list[str]:
    """The entries of each `CITED:` block: the text on the CITED line, and each bullet under it
    (indented lines continue a bullet), up to a blank line before non-bullet text or the next
    labelled line (`CHANGED:`, `VERDICT:`)."""
    out: list[str] = []
    for m in CITED_HEAD.finditer(brief):
        if m.group(1).strip():
            out.append(m.group(1).strip())
        for ln in brief[m.end():].split("\n")[1:]:
            if _BULLET.match(ln):
                out.append(_BULLET.sub("", ln, count=1).strip())
            elif ln.strip() and ln[:1] in (" ", "\t") and out:
                out[-1] += " " + ln.strip()
            elif not ln.strip():
                continue
            else:
                break  # a labelled line (CHANGED:, VERDICT:) or prose: the block is over
    return out


def unpasted(entry: str) -> bool:
    """Whether a CITED entry names a result without pasting its statement."""
    if CITED_NONE.match(entry):
        return False
    if _STUB.search(entry):
        return True
    if _QUOTED.search(entry):
        return False
    parts = _SEP.split(entry, maxsplit=1)
    if len(parts) == 2:
        return len(parts[1].split()) < 4
    return len(entry.split()) < 10


def cited_problem(ev: _payload.Event, brief: str) -> str:
    if ev.agent_type not in _payload.reviewer_names(ev.root, REVIEWERS):
        return ""
    bad = [e for e in cited_entries(brief) if unpasted(e)]
    if not bad:
        return ""
    shown = "; ".join(repr(e[:60]) for e in bad[:4]) + (f" and {len(bad) - 4} more" if len(bad) > 4 else "")
    return (f"This reviewer brief's CITED: block names results without their statements: {shown}. "
            "Paste each relied-on result's statement from its source (or from two independent "
            "restatements, named). The reviewer reads only what it is given, so an unpasted "
            "citation comes back `not checked: statement not supplied`. "
            "`bin/brief-scaffold <gate> <file>` lists what the text cites. See the gate-chain "
            "skill, \"The brief\".")


PLAN_STEP = re.compile(r"^[\s>*_-]*`?plan[- ]step[`*_]*\s*:[*_]*\s*`?work/([a-z0-9][a-z0-9-]*)#(\d+)",
                       re.I | re.M)
WORK_REF = re.compile(r"\bwork/([a-z0-9][a-z0-9-]*)(?=[/#\s`'\")\],.:;]|$)")
_PLAN_CHECK: dict = {}


def plan_checker(root: str):
    """bin/plan-check loaded as a module, or None when it is missing or broken."""
    src = Path(root) / "bin" / "plan-check"
    if str(src) not in _PLAN_CHECK:
        mod = None
        if src.is_file():
            try:
                import importlib.machinery
                import importlib.util
                loader = importlib.machinery.SourceFileLoader("_plan_check", str(src))
                mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
                loader.exec_module(mod)
            except Exception:  # noqa: BLE001 - then only the step line itself is checked
                mod = None
        _PLAN_CHECK[str(src)] = mod
    return _PLAN_CHECK[str(src)]


def plan_problem(ev: _payload.Event, brief: str) -> str:
    """The plan-step message for this brief, or "" when it is fine or not in scope."""
    agent = (ev.agent_type or "").strip()
    if agent not in WORKERS and not (agent in GENERIC and PROOF_INTENT.search(brief)):
        return ""
    root = Path(ev.root)
    steps = PLAN_STEP.findall(brief)
    if not steps:
        planned = sorted({s for s in WORK_REF.findall(brief) if (root / "work" / s / "plan.md").is_file()})
        if not planned:
            return ""
        return (f"This brief works in {', '.join('work/' + s + '/' for s in planned)}, which has a proof "
                "plan (plan.md), but it has no `plan-step: work/<slug>#<n>` line. Name the step the "
                "brick proves and give its statement as the Sub-goal; a brief outside the plan says why. "
                "See the proof-plan skill.")
    probs: list[str] = []
    for slug, n in steps:
        plan = root / "work" / slug / "plan.md"
        if not plan.is_file():
            probs.append(f"work/{slug}#{n}: work/{slug}/plan.md does not exist")
            continue
        pc = plan_checker(ev.root)
        if pc is None:
            continue
        try:
            probs += [f"work/{slug}#{n}: {p}" for p in pc.dispatch_problems(root, plan, int(n))]
        except Exception:  # noqa: BLE001 - an unreadable plan is bin/plan-check's to report
            continue
    if not probs:
        return ""
    return ("This brief's plan step is not ready for a worker: " + "; ".join(probs[:4])
            + ". Run `bin/plan-check --ready work/<slug> --step <n>`; a plan is reviewed (again after "
            "an edit) before a brick starts on it. See the proof-plan skill.")


def main(ev: _payload.Event) -> None:
    if ev.action != "spawn" or not ev.prompt:
        return
    if os.environ.get("AGENT_BRIEF_OK") == "1":
        return
    brief = _payload.brief_text(ev.prompt, ev.root)
    hits = ([] if ev.agent_type in _payload.reviewer_names(ev.root, REVIEWERS)
            else [m.group(0) for t in TELLS for m in [t.search(brief)] if m])
    messages = [LONG_JOB.format(hits="; ".join(repr(h) for h in hits))] if hits else []
    kr = known_results_problem(ev, brief)
    if kr:
        messages.append(kr)
    cp = cited_problem(ev, brief)
    if cp:
        messages.append(cp)
    pp = plan_problem(ev, brief)
    if pp:
        messages.append(pp)
    if not messages:
        return
    key = "|".join([ev.agent_type, *(h.lower() for h in hits), kr[:40], cp[:120], pp[:160],
                    ev.session_id or ev.prompt[:200]])
    _payload.nudge_once(ev, HOOK, key, "\n".join(messages))


if __name__ == "__main__":
    _payload.run(main, HOOK)
