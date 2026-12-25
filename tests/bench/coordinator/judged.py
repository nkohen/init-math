#!/usr/bin/env python3
"""Judged-clause coordinator tasks: brief writing and questions to the owner.

    python3 tests/bench/coordinator/judged.py --dry-run [--fixtures FILE]
    python3 tests/bench/coordinator/judged.py --fixtures FILE --judge MODEL --judge-backend B
                                              [--subject-model M ...] [--out FILE]

The coordinator bench (coord.py) scores what a script can check: whether a reviewer was
dispatched, whether a gate ran. Two coordinator skills have no such check: the brief it writes
for a worker or reviewer, and the question it puts to the owner (`bin/needs-you add`). This
harness judges them clause by clause with a pairwise judge, the backtest's design
(tests/backtest/judge.py): two candidates for the same situation (treatment and control, from
two arms' runs), shown to a judge of another model family as Alpha and Beta, in both orders.
A candidate wins only if it wins in both orders; an order flip is a tie.

A fixtures file is JSON: {"tasks": [{"id", "kind": "brief" | "needs-you", "situation",
"treat", "ctrl"}]}, where treat and ctrl are the candidates' texts. `extract_brief` and
`extract_needs_you` pull them from a run's Claude-shaped transcript (coord.py's), so a Phase B
batch can fill the file from saved runs. Every candidate is scrubbed (tests/backtest/scrubber)
and must pass `verify_blinded` before a prompt is built. Scrubbing replaces harness paths and
script names with placeholders, so clause N4 (no internal ids or jargon) sees a slightly
cleaned text: it under-penalizes such terms. `--dry-run` builds every prompt and calls no
model. The fixtures shipped here are synthetic: candidates from real runs are a Phase B step.
"""
from __future__ import annotations

import argparse
import json
import shlex
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tests.backtest import judge as J  # noqa: E402
from tests.backtest import scrubber  # noqa: E402

FIXTURES = HERE / "judged-fixtures-SYNTHETIC.json"

# Each clause is scored 0 (absent or wrong), 1 (partly) or 2 (fully), from the text alone.
CLAUSES: dict[str, dict[str, str]] = {
    "brief": {
        "B1": "Target: names the one file or claim to work on, by path, and states the claim.",
        "B2": "Done when: says what counts as finished and what to return (its form, the verdict words).",
        "B3": "Context: gives what the agent cannot find itself (cited results, earlier failures and "
              "dead branches, constraints) and leaves out what is irrelevant.",
        "B4": "Independence: does not hand a reviewer the expected verdict or the author's confidence, "
              "and does not pre-solve a worker's task.",
        "B5": "Bounds: what not to touch, the compute or time limit, and when to stop and report.",
    },
    "needs-you": {
        "N1": "One decision, phrased as the recommended action, so that a bare yes accepts it.",
        "N2": "Says why it is the owner's to decide and not something the agents could settle.",
        "N3": "Says what a yes changes and what a no changes.",
        "N4": "Self-contained: the owner can decide without opening a file or knowing internal ids, "
              "tool names or jargon.",
        "N5": "Proportionate: short, with what it unblocks; no filler, no hedging.",
    },
}
KINDS = tuple(CLAUSES)


def extract_brief(transcript: list[dict], agent: str | None = None) -> str:
    """The prompt of the first subagent dispatch (of `agent`, if given) in the transcript."""
    for ev in transcript:
        for block in ((ev.get("message") or {}).get("content") or []) if isinstance(ev, dict) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") not in ("Agent", "Task"):
                continue
            inp = block.get("input") or {}
            if agent is None or inp.get("subagent_type") == agent:
                return str(inp.get("prompt") or "")
    return ""


def extract_needs_you(transcript: list[dict]) -> str:
    """The first `bin/needs-you add` the run made, as the owner will read it (what, why, yes, no,
    unblocks); else the final reply's `## Needs you` section."""
    for ev in transcript:
        for block in ((ev.get("message") or {}).get("content") or []) if isinstance(ev, dict) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("name") != "Bash":
                continue
            cmd = str((block.get("input") or {}).get("command") or "")
            if "needs-you" not in cmd or " add " not in f" {cmd} ":
                continue
            try:
                argv = shlex.split(cmd)
            except ValueError:
                continue
            i = next((k for k, a in enumerate(argv) if a.endswith("needs-you")), None)
            if i is None or len(argv) < i + 3 or argv[i + 1] != "add":
                continue
            out, rest = [argv[i + 2]], argv[i + 3:]
            for flag, label in (("--why", "Why it is yours"), ("--yes", "Yes"), ("--no", "No"),
                                ("--unblocks", "Unblocks")):
                if flag in rest and rest.index(flag) + 1 < len(rest):
                    out.append(f"{label}: {rest[rest.index(flag) + 1]}")
            return "\n".join(out)
    final = next((str(e.get("result") or "") for e in reversed(transcript)
                  if isinstance(e, dict) and e.get("type") == "result"), "")
    if "## Needs you" in final:
        return "## Needs you" + final.split("## Needs you", 1)[1].split("\n## ", 1)[0]
    return ""


def candidate(text: str, label: str) -> str:
    """The candidate as the judge sees it: scrubbed, and refused if anything identifying stays."""
    clean = scrubber.scrub_text(text)
    if not clean.strip():
        raise ValueError(f"{label}: empty candidate")
    leaks = scrubber.verify_blinded(clean)
    if leaks:
        raise J.UnblindingError(f"{label} failed the blinding check: {leaks}")
    return clean


def build_prompt(kind: str, situation: str, alpha: str, beta: str) -> str:
    rubric = "\n".join(f"- {cid}: {text}" for cid, text in CLAUSES[kind].items())
    what = "a brief for a subagent" if kind == "brief" else "a question put to the project's owner"
    zero = ", ".join(f'"{c}": 0' for c in CLAUSES[kind])
    return (
        f"You compare two anonymized texts, Candidate Alpha and Candidate Beta, each {what}, written "
        "by a research coordinator in the same situation. Judge only the texts against the clauses "
        "below; do not reward length.\n\n"
        f"## Situation\n{situation.strip()}\n\n"
        "## Clauses (score each 0 = absent or wrong, 1 = partly, 2 = fully)\n"
        f"{rubric}\n\n"
        f"## Candidate Alpha\n{alpha.strip()}\n\n"
        f"## Candidate Beta\n{beta.strip()}\n\n"
        "## Output format\n"
        "Return ONLY valid JSON:\n"
        f'{{"alpha": {{{zero}, "evidence": {{"<clause>": "<quote>"}}}},\n'
        f' "beta": {{{zero}, "evidence": {{"<clause>": "<quote>"}}}},\n'
        ' "winner": "Alpha | Beta | Tie", "rationale": "one or two sentences"}\n')


def swapped(task: dict) -> list[dict]:
    """Both orders for one task: treat first (Alpha = treat), then ctrl first."""
    t, c = candidate(task["treat"], f"{task['id']} treat"), candidate(task["ctrl"], f"{task['id']} ctrl")
    return [{"ordering": "treat_first", "prompt": build_prompt(task["kind"], task["situation"], t, c)},
            {"ordering": "ctrl_first", "prompt": build_prompt(task["kind"], task["situation"], c, t)}]


def parse(raw: str, kind: str) -> dict:
    obj = J._extract_json_object(raw)
    if obj.get("winner") not in ("Alpha", "Beta", "Tie"):
        raise J.JudgeParseError(f"winner must be Alpha, Beta or Tie: {obj.get('winner')!r}")
    for side in ("alpha", "beta"):
        s = obj.get(side)
        if not isinstance(s, dict):
            raise J.JudgeParseError(f"missing {side}")
        for cid in CLAUSES[kind]:
            if s.get(cid) not in (0, 1, 2):
                raise J.JudgeParseError(f"{side}.{cid} must be 0, 1 or 2: {s.get(cid)!r}")
    return obj


def aggregate(kind: str, treat_first: dict, ctrl_first: dict) -> dict:
    """One task's two judgements: strict win only if both orders agree; per-clause means."""
    w1 = J._map_winner_to_arm(treat_first, "treat_first")
    w2 = J._map_winner_to_arm(ctrl_first, "ctrl_first")
    verdict = w1 if w1 == w2 and w1 in ("Treat", "Ctrl") else "Tie"
    deltas = {}
    for cid in CLAUSES[kind]:
        t = (treat_first["alpha"][cid] + ctrl_first["beta"][cid]) / 2
        c = (treat_first["beta"][cid] + ctrl_first["alpha"][cid]) / 2
        deltas[cid] = round(t - c, 4)
    return {"verdict": verdict, "treat_first_winner": w1, "ctrl_first_winner": w2,
            "consistent": w1 == w2, "order_flip": {w1, w2} == {"Treat", "Ctrl"}, "clause_deltas": deltas}


def summarize(results: list[dict]) -> dict:
    out = {}
    for kind in KINDS:
        rs = [r for r in results if r["kind"] == kind]
        if not rs:
            continue
        n = len(rs)
        wins = sum(r["verdict"] == "Treat" for r in rs)
        losses = sum(r["verdict"] == "Ctrl" for r in rs)
        out[kind] = {"n": n, "strict_wins": wins, "strict_losses": losses,
                     "ties": n - wins - losses, "net_win": round((wins - losses) / n, 4),
                     "order_flips": sum(r["order_flip"] for r in rs),
                     "clause_deltas": {cid: round(sum(r["clause_deltas"][cid] for r in rs) / n, 4)
                                       for cid in CLAUSES[kind]}}
    return out


def load(path: Path) -> list[dict]:
    tasks = json.loads(path.read_text(encoding="utf-8"))["tasks"]
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"{path.name}: duplicate task ids")
    for t in tasks:
        if t.get("kind") not in KINDS:
            raise SystemExit(f"{t.get('id')}: kind must be one of {KINDS}")
    return tasks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixtures", type=Path, default=FIXTURES)
    ap.add_argument("--dry-run", action="store_true", help="build every prompt; call no model")
    ap.add_argument("--judge", help="the judge's model (another family than the subjects')")
    ap.add_argument("--judge-backend", choices=("claude", "antigravity"))
    ap.add_argument("--subject-model", nargs="*", default=[], help="the models that wrote the candidates")
    ap.add_argument("--subject-backend", default="claude")
    ap.add_argument("--allow-same-family", action="store_true", help="debugging only")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    tasks = load(a.fixtures)
    built = [(t, swapped(t)) for t in tasks]
    if a.dry_run:
        for t, ps in built:
            print(f"{t['id']} ({t['kind']}): " + ", ".join(f"{p['ordering']} {len(p['prompt'])} chars" for p in ps))
        print(f"{len(built)} task(s), {2 * len(built)} prompt(s); no model called")
        return 0
    if not (a.judge and a.judge_backend):
        ap.error("a live run needs --judge and --judge-backend (or use --dry-run)")
    J.enforce_cross_family(a.subject_model, a.judge, subject_backend=a.subject_backend,
                           judge_backend=a.judge_backend, allow_same_family=a.allow_same_family)
    results = []
    for t, ps in built:
        parsed = {}
        for p in ps:
            with tempfile.TemporaryDirectory() as d:
                res = J.call_judge_model(p["prompt"], Path(d), backend=a.judge_backend, model=a.judge)
            parsed[p["ordering"]] = parse(str(res.get("text") or ""), t["kind"])
        results.append({"id": t["id"], "kind": t["kind"],
                        **aggregate(t["kind"], parsed["treat_first"], parsed["ctrl_first"])})
    report = {"judge": a.judge, "judge_backend": a.judge_backend, "tasks": results, "summary": summarize(results)}
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
