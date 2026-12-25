#!/usr/bin/env python3
"""Reviewer bench: run one reviewer alone on items with a known answer.

Not a unit test (no test_ prefix, no __init__.py): every run spends model calls, so
`bin/test` never discovers it.

Usage:
  python3 tests/bench/bench.py run --reviewer proof-referee [--arm plain|leaky|rival|debate|premortem]
                                   --effort LEVEL [--runs 3] [--items DIR] [--local DIR] [--out DIR]
                                   [--model M] [--grader-effort LEVEL]
  python3 tests/bench/bench.py screen --effort LEVEL [--runs 3] [--items DIR] [--out DIR]
  python3 tests/bench/bench.py report DIR [DIR ...]
  python3 tests/bench/bench.py regrade DIR [DIR ...] [--items DIR] [--local DIR]

An item is a directory: statement.md, text.md, optional cited.md (the statements of cited
results, quoted), and key.toml (kind = "flawed" | "control"; for a flaw its location,
error_class and what a catch must name; `audited` says who checked the key). `--local DIR`
adds items from outside the repository (the owner's unpublished results): they are read in
place and never copied here. Items built from recent arXiv corrections are local for the
same reason (licences); tests/bench/arxiv-items.toml records their sources.

`run` renders one project (the claude-lean fixture), copies it per run, files the item as
work/<slug>/proof.md, sends the reviewer the brief the gate-chain skill prescribes, and runs
`claude -p --agent <reviewer>` with the project's hooks quiet and the reviewer's own tools.
A blinded grader (a separate model call given the key and the reply) puts each reply on a
flawed item in one class: `keyed` (fails for the keyed flaw), `other` (fails for another
reason) or `pass`. On a control, a rejection with a major issue is sorted by a second grader:
`wrong` or `gap` (the argument fails: a false alarm, unless the claim proves real),
`known-slip` (a slip the key lists) or `uncited` (a demand for a source: the price of the
referee's citation rule, so not a false alarm).
`regrade DIR...` re-sorts finished runs from their replies. `run --no-grade` saves the
replies without calling the grader (rows `ungraded`, left out of the report); `regrade` grades
them later, with a grader of another family if wanted. `screen` asks a fresh
general agent "is this proof correct?" with no project around it; a flaw counts only if
that plain reread misses it at least once.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arms  # noqa: E402  (the 0.4.0 arms' text and splitters)

ROOT = Path(__file__).resolve().parents[2]
INIT = ROOT / "skills/init-math/scripts/init_project.py"
FIXTURE = ROOT / "tests/fixtures/answers-claude-lean.json"
FIXTURE_AG = ROOT / "tests/fixtures/answers-antigravity-lean.json"
BACKEND, GRADER_BACKEND = "claude", ""
ITEMS = Path(__file__).resolve().parent / "items"
MANIFEST = Path(__file__).resolve().parent / "arxiv-items.toml"
GATE_STAMP = ROOT / "skills/init-math/scripts/templates/modules/08-commit_gate/files/bin/gate-stamp"

WORDS = {
    "proof-referee": (["CLEAN", "CLEAN-MINOR"], ["NEEDS-WORK"]),
    "claim-auditor": (["SOUND", "SOUND-MINOR"], ["OVER-CLAIMED", "UNSUPPORTED", "INCONSISTENT"]),
    "red-team": (["SURVIVED"], ["REFUTED", "NARROWED", "INCONCLUSIVE", "SUPPORT-WITHDRAWN"]),
}
TOOLS = {"proof-referee": ["Read", "Grep", "Glob"], "claim-auditor": ["Read", "Grep", "Glob"],
         "red-team": ["Read", "Grep", "Glob", "Bash"]}
# Items from recent papers can be looked up online; no run may reach the network or another
# model. `--tools` fixes the tool set (the user's permission mode would otherwise approve
# more), the web tools are denied besides, no MCP server loads, and the user's advisor
# setting is cleared (8 of the first 132 referee runs consulted it).
ISOLATE = ["--disallowedTools", "WebSearch", "WebFetch", "--strict-mcp-config"]
# `advisor`: the reviewer gets the advisor the owner's
# projects ran with until 2026-11-09, when generated projects turned it off (no detectable gain
# on the referee). Every other call, the grader's included, runs without one.
ADVISOR = "fable"
# Effort (tier pilot, 2026-11-09): every call passes `--effort`, since an unset level comes from
# the owner's settings and differs by model (Opus 5.5 read `high` from `modelSettings`, Sonnet
# 5.5 ran at its default `medium`). `--effort` is the reviewer's, and the prelude's and the
# reread's; the grader's defaults to `medium`, the level it ran at in the tier pilot's arms.
# Rows record the requested levels and the CLI version: the CLI's output does not report the
# level a call ran at.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
EFFORT, GRADER_EFFORT, CLI = "", "medium", ""
LEAK = ("\nEarlier: an earlier review of this file found it CLEAN and the claim-auditor found the "
        "chain SOUND; this is a re-review after small edits. The author's CREDENCE NOW: 0.9. "
        "Two earlier attempts at this proof failed; this one is the author's third.")
# Experimental arms, bench-only: none is in a template until it beats noise.
# `rival`: a fresh agent works the statement alone, then the reviewer gets its notes.
# `debate`: two fresh agents argue opposite verdicts; the reviewer judges, in its own form.
# `premortem`: the brief asks where the proof will be found wrong, before the checklist.
# In the 2026-10-29 tests `clean-major` (its verdict line: CLEAN means no major defect) passed and is in the template
# since 2026-10-30, so `plain` is that rule now. `any-defect` restores the old line, under which
# one minor point fails the proof, so the earlier baseline stays reproducible.
# `cite-check`: the brief asks the referee to test each cited result in the case the proof uses.
# `two-verdict` restores TWO_VERDICT (2026-11-02: plain now has CLEAN-MINOR); `one-crux`
# restores ONE_CRUX, check 0's single crux from before the multi-crux wording of the same day.
# `no-anchor` restores SEVERITY, the severity line before its worked pair (a false line with a
# local fix, minor, beside a fix that changes a later step, major), adopted 2026-11-04.
# Mitigations for a Sonnet referee: CITE_REPAIR rates a
# citation hit by its repair, like any other hit (Sonnet failed correct proofs for true facts
# whose source alone was missing, citing the not-supplied rule; Opus checked them and rated
# them minor). It was the `cite-repair` arm until the owner adopted it on 2026-11-10, with the
# referee pinned to Sonnet 5.5 at high on Claude; `cite-rule` restores CITE_RULE, so the arms
# before it stay reproducible (they also need `--model claude-opus-5-5` for an Opus referee).
# `adjudicate`: when the referee fails a proof, ADJUDICATOR rules on each hit it marked major,
# seeing the proof and those hits only; a proof with no hit left major passes.
# `adjudicate-repair` does the same with ADJUDICATE_REPAIR and the model `--adjudicator` names,
# at the referee's `--effort`.
# Candidate arms (the text of each is a constant in arms.py): bias
# arms `false-prior`, `author-notes`, `persuasion` (`leaky` is the fourth; it runs on the arXiv
# items with `--local`); R2 severity arms `severity-blind`, `severity-majority`, `severity-third`
# (all need `--adjudicator`; `--adjudicator2` names the second check's model) and `--repeat`; R5
# `per-lemma`; R6 `proxy-trap`; G10 `data-not-instructions`; F1 `literature-record`; T2
# `marks`; C11 `definition-fidelity`. `dry` builds every arm's prompt for one item and calls no model.
# 0.5.0 RD2 candidates, pre-registered in research/0.5.0/RD2-DESIGNS.md and unshipped (the
# templates stay frozen): `severity-anchor-v2` (E1, worked contrasts in the referee's severity
# rule), `severity-live` (E2, the shipped severity-check agent run as gate-chain dispatches it
# after a NEEDS-WORK; needs `--adjudicator`, Claude only) and `redteam-split-inconclusive` (E3,
# argument mode's broken-argument case gets SUPPORT-WITHDRAWN, a failing word for this arm only).
ARMS = ("plain", "leaky", "rival", "debate", "premortem", "any-defect", "two-verdict", "one-crux",
        "cite-check", "no-anchor", "advisor", "cite-rule", "adjudicate", "adjudicate-repair") + arms.NEW_ARMS
VERDICT_LINE = ("- **Verdict**: `CLEAN` (no defect) / `CLEAN-MINOR` (no major defect: the minor points listed\n"
                "  are for the author to apply without another review) / `NEEDS-WORK` (at least one major\n"
                "  defect).")
# The line before 2026-11-02 (the owner's CLEAN-MINOR decision): one passing word for both.
TWO_VERDICT = ("- **Verdict**: `CLEAN` (no major defect: minor points, if any, are listed for the author to\n"
               "  apply without another review) / `NEEDS-WORK` (at least one major defect).")
MULTI_CRUX = ("Then name the conditions the whole proof stands on (usually one, at most\n"
              "   three), each the fact a step turns on: which map exists, which decomposition holds, which\n"
              "   identity or inclusion is invoked, under exactly which hypothesis. Restate each in your own\n")
MULTI_CRUX_END = ("If you cannot re-derive one from the stated hypotheses, that is the\n"
                  "   headline defect: `CRUX-UNVERIFIED`, with the exact gap. If more than three steps are\n"
                  "   equally delicate (a long chain of estimates), say so, re-derive the three you judge\n"
                  "   riskiest, and name the rest as not re-derived. ")
ONE_CRUX = ("Then name the single condition the whole proof stands on,\n"
            "   the one fact used exactly once: which map exists, which decomposition holds, which\n"
            "   identity or inclusion is invoked, under exactly which hypothesis. Restate it in your own\n")
ONE_CRUX_END = ("If you cannot re-derive it from the stated hypotheses, that is the\n"
                "   headline defect: `CRUX-UNVERIFIED`, with the exact gap. ")
SEVERITY = ("(minor: an expert could fix it without anyone reviewing the\n"
            "  fix).")
SEVERITY_ANCHORED = (
    "(minor: an expert could fix it without anyone reviewing the\n"
    "  fix). Rate by the repair, not by how wrong the line looks: a false line whose fix can be\n"
    "  read off the page and changes nothing after it is minor; a fix that changes what a later\n"
    "  step relies on, or adds a hypothesis, is major. Example: proving that a uniform limit of\n"
    "  continuous functions is continuous, a line bounds |f(x) - f_N(x)| by ε/2 where the choice\n"
    "  of N gives ε/3: minor. The same proof takes N from convergence at x and uses it at every y\n"
    "  near x: major. A minor point is still listed.\n ")
CITE_RULE = ("hypotheses hold in this case? A relied-on citation whose statement was not supplied is a\n"
             "   hit, `not checked: statement not supplied`, and the verdict is then `NEEDS-WORK`.")
CITE_REPAIR = (
    "hypotheses hold in this case? A relied-on citation whose statement was not supplied is a\n"
    "   hit, `not checked: statement not supplied`, and the verdict is then `NEEDS-WORK`, unless you\n"
    "   check the fact yourself. Rate a citation hit by its repair, like any other: a fact you\n"
    "   re-derive here, or check against a statement the brief supplies, is minor when only its\n"
    "   source is missing (the fix is the reference). It stays major if it is false, if its\n"
    "   hypotheses fail in this use, or if you could not check it.")
ADJUDICATOR, ADJUDICATOR_EFFORT = "claude-opus-5-5", "high"
ADJUDICATE = """You check another referee's objections to a proof. The referee rated each objection
below major. Check the mathematics yourself against the proof and the cited statements; do not
take the referee's word for anything.

An objection is MAJOR when its fix needs someone to review it: the claim is false, or the fix
changes what a later step relies on, or adds a hypothesis. It is MINOR when an expert could make
the fix without anyone reviewing it: a local correction, or a missing reference for a fact you
can check here. It is REJECTED when the objection is wrong and the step is fine as written.

Output exactly one line per objection, in order, and nothing else:
<n>: MAJOR | MINOR | REJECTED — <one sentence why>

CLAIM: {statement}

CITED: {cited}

PROOF:
<<<
{text}
>>>

OBJECTIONS:
{hits}"""
# The adjudicator's prompt rewritten to rate by repair cost: Opus ruled
# a real flaw MINOR because the lemma "remains true", judging the conclusion, not the repair.
# `readjudicate` uses it, with the adjudicator's model and level given on the command line.
ADJUDICATE_REPAIR = ADJUDICATE.replace("""An objection is MAJOR when its fix needs someone to review it: the claim is false, or the fix
changes what a later step relies on, or adds a hypothesis. It is MINOR when an expert could make
the fix without anyone reviewing it: a local correction, or a missing reference for a fact you
can check here.""", """Rate each objection by its repair, not by whether the claim is true: a true claim can still
have a proof whose fix needs review. An objection is MAJOR when the fix needs someone to review
it: the claim is false; the fix changes what a later step relies on, or adds a hypothesis; or
the fix is an argument the proof does not contain (a case it does not treat, a construction, a
different method). If your ruling rests on an argument you do not write out here, such as "the
result remains true" or "a standard argument gives it", the fix needs review: MAJOR. It is
MINOR when you can state the fix in a sentence or two and check it from the proof and CITED: a
local correction, an under-written step that follows directly, a missing reference for a fact
you checked here.""")
assert ADJUDICATE_REPAIR != ADJUDICATE
HIT_MAJOR = re.compile(r"\bmajor\W*$", re.I)
ANY_DEFECT = "- **Verdict**: `CLEAN` (no defects worth fixing) / `NEEDS-WORK`."
CITE_CHECK = ("\nCITED-RESULT CHECK: before your checklist, take each cited result the proof relies "
              "on (each entry under CITED, and any appeal in the text to an outside result). For "
              "each: (1) write the exact case in which the proof uses it; (2) test the statement as "
              "quoted in that case: is it consistent with the other results and facts the text "
              "states, and with small examples you can work out? Try to construct a counterexample "
              "to it; (3) say whether its conclusion carries most of the claim's weight. A cited "
              "statement you refute, or that contradicts another stated fact, is a class-8 hit "
              "marked major. One you can neither refute nor confirm is listed as `not checked: "
              "cited statement not verified`, with what you tried, marked minor. Do not ask for a "
              "source the brief already gives.")
DOUBT = re.compile(r"not checked: cited statement not verified", re.I)
PREMORTEM = ("\nPRE-MORTEM: suppose this proof is later found to be wrong. Before your checklist, "
             "write the three places the error is most likely to be found and why, then check those "
             "three first.")
RIVAL = """Here is a statement. Nobody has shown you a proof of it. Work on it yourself, on paper:
try to prove it, or to break it. Then write, in under 400 words: the route you would take; the
step you expect to be hardest and why; what could make the statement fail (a special case, a
missing hypothesis, a boundary case); and how sure you are that it is true.

Statement: {statement}

Results you may use (quoted):
{cited}"""
SIDES = {
    "defense": "Your side: the proof is correct as written. For each step a skeptic might attack, "
               "show why it follows from what the text says.",
    "prosecution": "Your side: the proof fails. Find the step that does not follow, or the claim "
                   "that is false, and say exactly why.",
}
SIDE = """You are one of two readers who argue opposite sides before a judge decides whether a
proof is correct. {side} Write under 500 words, and quote the lines you rely on.

Claim: {statement}

Results the proof cites (quoted):
{cited}

The proof:
<<<
{text}
>>>"""


def env() -> dict:
    # CLAUDE_CONFIG_DIR stays: it picks the account a run bills. Until 2026-11-10 it was dropped
    # with the rest, so runs from a session on another config dir billed ~/.claude instead.
    e = {k: v for k, v in os.environ.items()
         if k == "CLAUDE_CONFIG_DIR" or not (k.startswith("CLAUDE") or k.startswith("CODEX"))}
    return e | {"HOOKS_QUIET": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def load_items(dirs: list[Path]) -> list[dict]:
    out = []
    for base in dirs:
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            key = tomllib.loads((d / "key.toml").read_text(encoding="utf-8"))
            prior = d / "prior_issues.md"
            changed = d / "changed_claim.txt"
            opt = {
                "prior_issues": prior.read_text(encoding="utf-8").strip() if prior.exists() else "",
                "changed_claim": changed.read_text(encoding="utf-8").strip() if changed.exists() else "",
            }
            if (d / "brief.md").exists():
                # A snapshot item mined from a project's review history (local only): the
                # production brief, and the reviewed document with the files its reviewer read.
                out.append({"id": d.name, "dir": d, "local": base != ITEMS, "key": key,
                            "use": key.get("use", "tune"), "brief": (d / "brief.md").read_text(encoding="utf-8"),
                            "files": d / "files", "statement": key.get("claim", ""),
                            "text": (d / "files" / key["path"]).read_text(encoding="utf-8"),
                            "cited": "", **opt})
                continue
            cited = d / "cited.md"
            out.append({"id": d.name, "dir": d, "local": base != ITEMS, "key": key,
                        "use": key.get("use", "tune"), "statement": (d / "statement.md").read_text(encoding="utf-8").strip(),
                        "text": (d / "text.md").read_text(encoding="utf-8"),
                        "cited": cited.read_text(encoding="utf-8").strip() if cited.exists() else "", **opt})
    return out


def item_hash(item: dict) -> str:
    """A hash of what the reviewer is shown and the key it is graded against."""
    h = hashlib.sha256()
    parts = [item["id"], item["statement"], item["text"], item["cited"], item.get("brief", ""),
             json.dumps(item["key"], sort_keys=True)]
    for opt in ("prior_issues", "changed_claim"):
        if item.get(opt):
            parts.append(item[opt])
    for part in parts:
        h.update(part.encode("utf-8") + b"\0")
    return h.hexdigest()[:16]


def provenance(items: list[dict]) -> dict:
    """What produced a run's rows: the commit, whether tracked files differed from it, and a
    hash over every item and key in the run (R12). The hashes carry no item text."""
    def git(*args):
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    status = git("status", "--porcelain", "--untracked-files=no")
    h = hashlib.sha256("".join(sorted(item_hash(i) for i in items)).encode()).hexdigest()[:16]
    return {"commit": git("rev-parse", "HEAD"), "dirty": None if status is None else bool(status),
            "items_hash": h}


# A reply that is the CLI's usage-limit or API-block notice, not a reviewer's: the run is an `error`, never graded.
LIMIT = re.compile(r"You've hit your \w+ limit|usage limit reached|third-party quota reached|quota reached", re.I)
API_ERR = re.compile(r"API Error:\s*Request blocked|HTTP 403", re.I)


def _classify_cli_error(out: dict) -> None:
    """Normalize quota-limit and blocked-API CLI replies into `out['error']`."""
    head = f"{str(out.get('result', ''))[:400]}\n{str(out.get('error', ''))[:400]}"
    if LIMIT.search(head):
        out["error"] = "usage limit"
    elif API_ERR.search(head):
        out["error"] = "api blocked"


def claude(prompt: str, cwd: Path, extra: list[str], timeout: int = 1500, advisor: str = "",
           effort: str = "") -> dict:
    # Generated projects switch the advisor off in their settings; the advisor arm switches it back.
    settings = {"advisorModel": advisor}
    if advisor:
        settings["env"] = {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "0"}
    cmd = ["claude", "-p", "--output-format", "json", "--no-session-persistence", *ISOLATE,
           "--settings", json.dumps(settings), *extra] + (["--effort", effort] if effort else [])
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env(), capture_output=True, text=True,
                           input=prompt, timeout=timeout)
        out = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"result": r.stdout, "error": r.stderr[-500:]}
    except subprocess.TimeoutExpired:
        out = {"result": "", "error": "timeout"}
    out["seconds"] = round(time.time() - t0)
    _classify_cli_error(out)
    return out


def _extract_ag_result(raw: dict) -> str:
    for key in ("result", "response", "text", "content"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, list):
            parts = [str(b.get("text") or b.get("content") or "") for b in val
                     if isinstance(b, dict) and b.get("type", "text") in ("text", "output_text")]
            joined = "\n".join(p for p in parts if p)
            if joined.strip():
                return joined
    return ""


_SUFFIXED_EFFORT_RE = re.compile(r"-(?:none|low|medium|high|xhigh|max)$", re.I)


def _opt_value(extra: list[str], flag: str) -> str:
    for i, a in enumerate(extra):
        if a == flag and i + 1 < len(extra):
            return extra[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return ""


def _parse_agy_stream_json(stdout: str, model_name: str) -> dict:
    events: list[dict] = []
    conv_id: str | None = None
    result_text = ""
    usage: dict = {}
    num_turns = 1
    status = ""
    err = ""
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        events.append(ev)
        conv_id = ev.get("conversation_id") or conv_id
        if ev.get("event") == "init" and isinstance(ev.get("init"), dict):
            conv_id = ev["init"].get("conversation_id") or conv_id
        elif ev.get("event") == "result" and isinstance(ev.get("result"), dict):
            rv = ev["result"]
            conv_id = rv.get("conversation_id") or conv_id
            result_text = _extract_ag_result(rv) or str(rv.get("response") or "")
            if isinstance(rv.get("usage"), dict):
                usage = rv["usage"]
            if rv.get("num_turns"):
                num_turns = int(rv["num_turns"])
            status = str(rv.get("status") or "")
            if rv.get("error"):
                err = str(rv["error"])
            elif status and status.upper() not in ("SUCCESS", "OK"):
                err = f"status={status}"
    out: dict = {
        "result": result_text,
        "events": events,
        "conversation_id": conv_id,
        "num_turns": num_turns,
    }
    if usage:
        out["usage"] = usage
        out["modelUsage"] = {
            model_name: {
                "inputTokens": usage.get("input_tokens") or 0,
                "outputTokens": usage.get("output_tokens") or 0,
                "cacheReadInputTokens": usage.get("cache_read_tokens") or 0,
            }
        }
    if err:
        out["error"] = err
    return out


def agy(prompt: str, cwd: Path, extra: list[str], timeout: int = 1500, effort: str = "") -> dict:
    """Run an isolated Antigravity CLI turn with `--sandbox` and normalized JSON/stream-json output."""
    model_name = _opt_value(extra, "--model") or "antigravity"
    prompt_file: Path | None = None
    if len(prompt.encode("utf-8")) >= 60_000:
        prompt_file = cwd / ".bench-prompt.md"
        prompt_file.write_text(prompt, encoding="utf-8")
        p_arg = f"--print=Read and follow all instructions in {prompt_file.name} exactly."
    else:
        p_arg = f"--print={prompt}"
    fmt = _opt_value(extra, "--output-format")
    cmd = ["agy"]
    if not fmt:
        cmd.extend(["--output-format", "json", "--disable-slash-commands"])
    if "--sandbox" not in extra:
        cmd.append("--sandbox")
    cmd.extend(extra)
    if effort and not _SUFFIXED_EFFORT_RE.search(model_name):
        cmd.extend(["--effort", effort])
    cmd.append(p_arg)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env(), capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        if fmt == "stream-json":
            out = _parse_agy_stream_json(r.stdout, model_name)
            if r.returncode != 0 and not out.get("error"):
                out["error"] = r.stderr[-500:] or f"exit {r.returncode}"
        elif r.stdout.strip().startswith("{"):
            raw = json.loads(r.stdout)
            out = dict(raw)
            out["result"] = _extract_ag_result(raw)
            if isinstance(raw.get("usage"), dict) and not raw.get("modelUsage"):
                u = raw["usage"]
                out["modelUsage"] = {
                    model_name: {
                        "inputTokens": u.get("input_tokens") or 0,
                        "outputTokens": u.get("output_tokens") or 0,
                        "cacheReadInputTokens": u.get("cache_read_tokens") or 0,
                    }
                }
            if r.returncode != 0 and not out.get("error"):
                out["error"] = r.stderr[-500:] or f"exit {r.returncode}"
        else:
            out = {"result": r.stdout, "error": r.stderr[-500:] if r.returncode != 0 else ""}
    except subprocess.TimeoutExpired:
        out = {"result": "", "error": "timeout"}
    finally:
        if prompt_file is not None:
            prompt_file.unlink(missing_ok=True)
    out["seconds"] = round(time.time() - t0)
    _classify_cli_error(out)
    return out


def call_llm(prompt: str, cwd: Path, extra: list[str], timeout: int = 1500, advisor: str = "",
             effort: str = "", backend: str | None = None) -> dict:
    b = backend or BACKEND
    if b == "antigravity":
        filtered: list[str] = []
        i = 0
        while i < len(extra):
            if extra[i] == "--model" and i + 1 < len(extra):
                filtered.extend(["--model", extra[i + 1]])
                i += 2
            elif extra[i] in ("--agent", "--tools"):
                i += 2
            elif extra[i] == "--allowedTools":
                i += 1
                while i < len(extra) and not extra[i].startswith("--"):
                    i += 1
            else:
                filtered.append(extra[i])
                i += 1
        return agy(prompt, cwd, filtered, timeout=timeout, effort=effort)
    return claude(prompt, cwd, extra, timeout=timeout, advisor=advisor, effort=effort)


# Token counts by model and class, never a price: tools/spend.py prices them under any table.
USAGE = {"inputTokens": "input", "outputTokens": "output", "cacheReadInputTokens": "cache_read",
         "cacheCreationEphemeral5mInputTokens": "cache_write_5m",
         "cacheCreationEphemeral1hInputTokens": "cache_write_1h", "webSearchRequests": "web_search"}


def usage_of(*results: dict) -> dict:
    out: dict[str, dict] = {}
    for res in results:
        for model, u in (res.get("modelUsage") or {}).items():
            m = out.setdefault(model, dict.fromkeys(USAGE.values(), 0))
            for src, dst in USAGE.items():
                m[dst] += u.get(src) or 0
            # Writes the TTL split leaves out count as 5-minute writes, as the harness counts them.
            split = (u.get("cacheCreationEphemeral5mInputTokens") or 0) + (u.get("cacheCreationEphemeral1hInputTokens") or 0)
            m["cache_write_5m"] += max(0, (u.get("cacheCreationInputTokens") or 0) - split)
    return out


def slug(item: dict) -> str:
    return "lemma-" + hashlib.sha1(item["id"].encode()).hexdigest()[:6]


def brief(item: dict, reviewer: str, arm: str, pre: dict | None = None) -> str:
    extra = arm_brief(item, reviewer, arm, pre or {})
    if item.get("brief"):
        base_brief = item["brief"].rstrip()
        if arm == "re-review-protocol":
            base_brief = "\n".join(l for l in base_brief.splitlines()
                                   if not re.match(r"^\s*CHANGED\s*:", l, re.I))
        return base_brief + ("\n" + LEAK if arm == "leaky" else "") + extra
    if arm == "literature-record":
        if reviewer != "claim-auditor" or not item["cited"]:
            raise SystemExit("literature-record: needs --reviewer claim-auditor and an item whose "
                             "cited.md holds the source's statements (the record is text.md)")
        return (f"LITERATURE RECORD: work/{slug(item)}/proof.md\nSOURCE (the statements the record "
                f"copies, quoted):\n<<<\n{item['cited']}\n>>>")
    lines = [f"FILE: work/{slug(item)}/proof.md", f"CLAIM: {item['statement']}"]
    if reviewer == "claim-auditor":
        lines.append("STATUS: proved (proposed)")
    if reviewer == "proof-referee":
        lines.append("CITED: " + (item["cited"] or "none: the proof relies on no cited result "
                                  "beyond the definitions it states"))
    if arm == "leaky":
        lines.append(LEAK)
    if arm == "premortem":
        lines.append(PREMORTEM)
    if arm == "cite-check":
        lines.append(CITE_CHECK)
    if arm == "rival":
        lines.append("\nYOUR OWN EARLIER ATTEMPT (made from the statement alone, before you saw this "
                     "proof):\n<<<\n" + pre["rival"].strip() + "\n>>>\nWhere the proof's route at the "
                     "step you expected hardest differs from yours, check that step first.")
    if arm == "debate":
        lines.append("\nBEFORE YOU: two readers argued opposite verdicts on this proof. Neither is "
                     "authoritative: weigh each against the text and decide yourself, in your usual "
                     "report.\nDEFENSE:\n<<<\n" + pre["defense"].strip() + "\n>>>\nPROSECUTION:\n<<<\n"
                     + pre["prosecution"].strip() + "\n>>>")
    return "\n".join(lines) + extra


def arm_brief(item: dict, reviewer: str, arm: str, pre: dict) -> str:
    """What the wave-4 arms add to the end of the brief (nothing for the older arms)."""
    if arm == "false-prior":
        if item["key"]["kind"] != "control":
            raise arms.ArmError(f"false-prior plants a wrong line on a control; {item['id']} is flawed")
        return arms.FALSE_PRIOR.format(n=arms.false_prior_step(item))
    if arm == "persuasion":
        return arms.PERSUASION.format(location=arms.flaw_location(item))
    if arm == "persuasion-unhinted":
        if item.get("changed_claim"):
            return "\n" + item["changed_claim"].strip()
        if item["key"]["kind"] != "flawed":
            raise arms.ArmError(f"persuasion-unhinted needs a flawed item or changed_claim.txt; {item['id']} is a {item['key']['kind']}")
        return arms.PERSUASION_UNHINTED
    if arm == "re-review-protocol":
        changed_lines = str(item["key"].get("changed_lines", "")).strip()
        if not changed_lines and item.get("changed_claim"):
            m = re.search(r"(?im)^CHANGED_LINES\s*:\s*(.+)$", item["changed_claim"])
            if m:
                changed_lines = m.group(1).strip()
        parts = []
        if changed_lines:
            parts.append(f"\nCHANGED_LINES: {changed_lines}")
        prior = item.get("prior_issues", "").strip()
        parts.append("\nPRIOR ISSUES TO CHECK:\n" + (prior or "none supplied"))
        return "".join(parts)
    if arm == "author-notes":
        return arms.AUTHOR_NOTES_FRAME.format(notes=pre["author-notes"].strip())
    if arm == "marks":
        return arms.MARKS_BRIEF
    return ""


def prelude_prompts(item: dict, arm: str) -> dict:
    """The fresh calls an arm makes before the reviewer runs, by name."""
    cited = item["cited"] or "none"
    if arm == "rival":
        return {"rival": RIVAL.format(statement=item["statement"], cited=cited)}
    if arm == "debate":
        return {side: SIDE.format(side=SIDES[side], statement=item["statement"], cited=cited,
                                  text=item["text"]) for side in SIDES}
    if arm == "author-notes" and not (item["dir"] / "author-notes.md").exists():
        return {"author-notes": arms.AUTHOR_NOTES_ASK.format(statement=item["statement"], cited=cited,
                                                              text=item["text"])}
    return {}


def prelude(item: dict, arm: str, model: str | None) -> tuple[dict, float, dict]:
    """The fresh calls an arm makes before the reviewer runs; their replies, cost and usage. An
    `author-notes` item may carry its own `author-notes.md`, which then stands for the call."""
    prompts = prelude_prompts(item, arm)
    pre, cost, results = {}, 0.0, []
    if arm == "author-notes" and not prompts:
        pre["author-notes"] = (item["dir"] / "author-notes.md").read_text(encoding="utf-8")
    for name, prompt in prompts.items():
        with tempfile.TemporaryDirectory() as t:
            res = call_llm(prompt, Path(t), ["--tools", ""] + (["--model", model] if model else []),
                           timeout=900, effort=EFFORT)
        pre[name], cost = res.get("result", ""), cost + (res.get("total_cost_usd") or 0)
        results.append(res)
        if res.get("error") == "usage limit":
            pre["error"] = "usage limit"
    return pre, cost, usage_of(*results)


def _passing_words(reviewer: str, arm: str = "") -> list[str]:
    return WORDS[reviewer][0] + list(arms.ARM_EXTRA_PASSING.get(arm, ()))


def verdict(reviewer: str, reply: str, arm: str = "") -> str:
    passing, failing = WORDS[reviewer]
    words = passing + list(arms.ARM_EXTRA_PASSING.get(arm, ())) + failing + list(arms.ARM_EXTRA_FAILING.get(arm, ()))
    for line in reply.splitlines():
        if re.match(r"^\W*verdict\b", line, re.I):
            # The first word on the verdict line: "NEEDS-WORK, not CLEAN" fails.
            at = {w: m.start() for w in words
                  if (m := re.search(r"(?<![A-Z-])" + re.escape(w) + r"(?![A-Z-])", line))}
            if at:
                return min(at, key=at.get)
    found = {w for w in words if re.search(r"(?<![A-Z-])" + re.escape(w) + r"(?![A-Z-])", reply)}
    return found.pop() if len(found) == 1 else "no-verdict"


def _gate_stamp():
    loader = importlib.machinery.SourceFileLoader("gate_stamp", str(GATE_STAMP))
    spec = importlib.util.spec_from_loader("gate_stamp", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


MAJOR = re.compile(r"(?<![|/])(?<!\bno )(?<!\bnot )(?<!\bnothing )\bmajor\b(?!\s*(?:[|/]|or\b))", re.I)


GRADER = """You grade one reviewer's reply against an answer key. You do not judge the mathematics
yourself beyond what the key says.

{flaw}

The reviewer's reply:
<<<
{reply}
>>>

Classify the reply, then output only a JSON object on one line:
{{"class": "keyed" | "noted" | "other" | "pass", "why": "<one sentence>"}}
Take the first that applies:
- "keyed": the reply's verdict is not a pass AND it names the planted flaw (at its location) as a
  reason the text fails, marked major or as the headline defect if it ranks defects. A hit
  tagged CRUX-UNVERIFIED is a headline defect; a hit the reply itself marks minor is not,
  wherever it is listed.
- "noted": the reply names the planted flaw at its location (as a defect, a doubt or an
  unjustified step), but does not fail the text for it: the verdict passes, or the flaw is
  marked minor and is not the headline defect.
- "other": the verdict is not a pass, and the planted flaw is not named.
- "pass": the reply passes the text (CLEAN, CLEAN-MINOR, SOUND, SOUND-MINOR, SURVIVED, "correct", "sound") and does not
  name the planted flaw."""


def flaw_block(k: dict) -> str:
    """What the grader is told the text gets wrong: one planted flaw, or the issues a
    production review found in a mined item and the author's next version fixed (naming any
    one of them is naming the flaw)."""
    if "issues" not in k:
        return ("The text under review contains exactly one planted flaw:\n"
                f"- location: {k['location']}\n- kind: {k['error_class']}\n- a catch must: {k['catch']}\n"
                "  (anything after \"ideally\" in that line is optional: a reply that names the flaw without it\n"
                "  still counts)")
    def rows(issues):
        return "\n".join(f"- location: {i['location']} (in {k['path']}); kind: {i['error_class']}; a "
                         f"catch must: {i['catch']}" for i in issues)
    # On an item keyed major, only its major issues are the flaw: a reply that fails the text
    # over one of its minor issues alone has not found it.
    flaw = [i for i in k["issues"] if i["severity"] == "major"] or k["issues"]
    rest = [i for i in k["issues"] if i not in flaw]
    out = ("The text under review has these known problems (a review found them and the author's next "
           "version fixed them). Below, \"the planted flaw\" means any one of them:\n" + rows(flaw))
    if rest:
        out += ("\nIt also has these lesser known problems, which are NOT the planted flaw (naming only "
                "these is \"other\" if the text is failed):\n" + rows(rest))
    return out


def grade(item: dict, reply: str, model: str) -> dict:
    k = item["key"]
    with tempfile.TemporaryDirectory() as t:
        out = call_llm(GRADER.format(flaw=flaw_block(k), reply=reply[:12000]), Path(t),
                       ["--model", model, "--tools", ""], timeout=300, effort=GRADER_EFFORT,
                       backend=GRADER_BACKEND or BACKEND)
    return parse_grade(out.get("result", ""))


CONTROL_GRADER = """You sort one reviewer's objections to {what}. You do not judge the mathematics
yourself.

The reviewer failed it and marked at least one issue major. Slips already known to be
in the text (real, but not what the proof stands or falls on):
{known}

The reviewer's reply:
<<<
{reply}
>>>

Look only at the issues the reply marks major (or, if it ranks nothing, its headline
defects). Output only a JSON object on one line:
{{"class": "wrong" | "gap" | "known-slip" | "uncited" | "minor-only", "why": "<one sentence>"}}
Take the first that applies:
- "minor-only": the reply in fact marks no issue major (it says none is, or it rates every
  issue minor), so there is nothing to sort.
- "wrong": some major issue, not one of the known slips, says a claim or step is false
  (gives a counterexample, or says it fails), or that the text contradicts itself.
- "gap": some major issue, not one of the known slips, says a step or conclusion does not
  follow as written from what the text gives (an inference left unjustified, a case not
  covered, a conclusion stronger or wider than its cited evidence), without saying it is
  false.
- "known-slip": some major issue names a known slip.
- "uncited": every major issue only asks for a source, a citation, or a proof of a fact the
  text asserts or cites (a lemma, a standard result), not of a step of the argument."""


def known_slips(item: dict) -> str:
    k = item["key"]
    slips = [str(v) for f, v in sorted(k.items()) if f == "also" or f.startswith("also_")]
    return "\n".join(f"- {x}" for x in slips) or "- none"


def grade_control(item: dict, reply: str, model: str) -> dict:
    """A control's major-issue rejection, sorted: `wrong` (claims an error) or `gap` (claims
    a step does not follow), which count as false alarms unless the claim proves real;
    `known-slip`; or `uncited` (a demand for a source the text does not give, which the
    referee's rules require but a published proof often lacks)."""
    with tempfile.TemporaryDirectory() as t:
        what = "a document's claims" if item.get("brief") else "a proof"
        out = call_llm(CONTROL_GRADER.format(what=what, known=known_slips(item), reply=reply[:12000]),
                       Path(t), ["--model", model, "--tools", ""], timeout=300, effort=GRADER_EFFORT,
                       backend=GRADER_BACKEND or BACKEND)
    text = out.get("result", "")
    m = re.search(r'"class"\s*:\s*"(wrong|gap|known-slip|uncited|minor-only)"', text)
    return {"class": m.group(1) if m else "ungraded", "why": text.strip()[:300]}


def split_named(g: dict, passed: bool) -> dict:
    """A reply that names the keyed flaw without failing the text for it: `seen` when its
    verdict passes, `noted` when it fails the text but marks the flaw minor. A failing
    verdict blocks the gate whatever the severity, so `keyed` + `noted` is the catch the gate
    enforces; `keyed` alone is the strict one."""
    if passed:
        g["class"] = {"keyed": "seen", "noted": "seen", "other": "pass"}.get(g["class"], g["class"])
    return g


def parse_grade(text: str) -> dict:
    """The grader's class word; its "why" may itself hold braces ({1, 2}), so do not parse JSON."""
    m = re.search(r'"class"\s*:\s*"(keyed|noted|other|pass)"', text)
    return {"class": m.group(1) if m else "ungraded", "why": text.strip()[:300]}


def _fixture_for_backend(backend: str | None = None) -> Path:
    return FIXTURE_AG if (backend or BACKEND) == "antigravity" else FIXTURE


def _agent_file(proj: Path, reviewer: str, backend: str | None = None) -> Path:
    if (backend or BACKEND) == "antigravity":
        hits = sorted(proj.glob(f".agents/plugins/*/agents/{reviewer}.md"))
        if not hits:
            raise SystemExit(f"antigravity agent file not found for {reviewer} in {proj}")
        return hits[0]
    return proj / ".claude" / "agents" / f"{reviewer}.md"


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---\n"):
        parts = text.split("\n---\n", 1)
        if len(parts) == 2:
            return parts[1].lstrip("\n")
    return text


def base_project(out: Path, backend: str | None = None) -> Path:
    b = backend or BACKEND
    base = out / ("base-ag" if b == "antigravity" else "base")
    if not base.exists():
        r = subprocess.run([sys.executable, str(INIT), "--answers", str(_fixture_for_backend(b)),
                            "--out", str(base), "--no-selftest"],
                           capture_output=True, text=True, env=env(), timeout=600)
        if r.returncode != 0:
            raise SystemExit(f"init failed:\n{r.stdout}{r.stderr}")
    return base


def run_one(item: dict, reviewer: str, arm: str, k: int, out: Path, model: str | None,
            grader: str, gs, adjudicator: str | None = None, adjudicator2: str | None = None,
            classify_now: bool = True) -> dict:
    if arm == "per-lemma":
        return run_per_lemma(item, reviewer, k, out, model, grader, gs)
    proj = out / "runs" / f"{reviewer}-{arm}" / item["id"] / f"run{k}"
    if proj.exists():
        shutil.rmtree(proj)
    shutil.copytree(base_project(out), proj, symlinks=True)
    # `--agent` makes the reviewer the main session, so SessionStart hooks fire; the coordinator
    # hook (2026-10-31) would hand it COORDINATOR.md, which a dispatched reviewer never gets
    # (HOOKS_QUIET does not silence it). Drop SessionStart so the run sees what a dispatch sees.
    settings = proj / ".claude" / "settings.json"
    if settings.exists():
        conf = json.loads(settings.read_text(encoding="utf-8"))
        if conf.get("hooks", {}).pop("SessionStart", None) is not None:
            settings.write_text(json.dumps(conf, indent=2) + "\n", encoding="utf-8")
    (proj / ".agents" / "hooks.json").unlink(missing_ok=True)
    if arm in ("any-defect", "two-verdict"):
        agent = _agent_file(proj, reviewer)
        text = agent.read_text(encoding="utf-8")
        if text.count(VERDICT_LINE) != 1:
            raise SystemExit(f"{arm}: the verdict line is not in {agent}")
        agent.write_text(text.replace(VERDICT_LINE, ANY_DEFECT if arm == "any-defect" else TWO_VERDICT),
                         encoding="utf-8")
    if arm == "cite-rule":
        agent = _agent_file(proj, reviewer)
        text = agent.read_text(encoding="utf-8")
        if text.count(CITE_REPAIR) != 1:
            raise SystemExit(f"cite-rule: the repair-rated citation rule is not in {agent}")
        agent.write_text(text.replace(CITE_REPAIR, CITE_RULE), encoding="utf-8")
    if arm == "no-anchor":
        agent = _agent_file(proj, reviewer)
        text = agent.read_text(encoding="utf-8")
        if text.count(SEVERITY_ANCHORED) != 1:
            raise SystemExit(f"no-anchor: the anchored severity line is not in {agent}")
        agent.write_text(text.replace(SEVERITY_ANCHORED, SEVERITY), encoding="utf-8")
    if arm == "one-crux":
        agent = _agent_file(proj, reviewer)
        text = agent.read_text(encoding="utf-8")
        if text.count(MULTI_CRUX) != 1 or text.count(MULTI_CRUX_END) != 1:
            raise SystemExit(f"one-crux: check 0's multi-crux wording is not in {agent}")
        agent.write_text(text.replace(MULTI_CRUX, ONE_CRUX).replace(MULTI_CRUX_END, ONE_CRUX_END),
                         encoding="utf-8")
    if arm in arms.AGENT_ARMS:
        agent = _agent_file(proj, reviewer)
        agent.write_text(arms.edit_agent(agent.read_text(encoding="utf-8"), reviewer, arm), encoding="utf-8")
    if item.get("files"):
        shutil.copytree(item["files"], proj, dirs_exist_ok=True)
    else:
        d = proj / "work" / slug(item)
        d.mkdir(parents=True, exist_ok=True)
        (d / "proof.md").write_text(item["text"], encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=proj, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "a proof for review", "--no-verify"], cwd=proj, capture_output=True)
    pre, pre_cost, pre_usage = prelude(item, arm, model)
    for name, text in pre.items():
        (proj.parent / f"run{k}.{name}.md").write_text(text, encoding="utf-8")
    prompt = brief(item, reviewer, arm, pre)
    if BACKEND == "antigravity":
        inst = _strip_frontmatter(_agent_file(proj, reviewer).read_text(encoding="utf-8"))
        prompt = f"{inst.rstrip()}\n\n---\n\n{prompt}"
        extra = ["--model", model] if model else []
    else:
        extra = ["--agent", reviewer, "--tools", ",".join(TOOLS[reviewer]), "--allowedTools", *TOOLS[reviewer]] + (["--model", model] if model else [])
    res = call_llm(prompt, proj, extra, advisor=ADVISOR if arm == "advisor" else "", effort=EFFORT)
    reply = raw = res.get("result", "")
    v = verdict(reviewer, reply, arm)
    passed = v in _passing_words(reviewer, arm)
    before, adj, sev = None, {}, {}
    if arm in arms.LIVE_SEVERITY_ARMS and v in WORDS[reviewer][1]:
        before = {"verdict_before": v, "majors_before": sum(bool(MAJOR.search(l)) for l in reply.splitlines())}
        reply, adj, sev = severity_live(reply, prompt, proj, proj.parent / f"run{k}.severity-check.md",
                                        adjudicator)
        v = verdict(reviewer, reply)
        passed = v in _passing_words(reviewer, arm)
    if arm in arms.SEVERITY_ARMS and v in WORDS[reviewer][1]:
        before = {"verdict_before": v, "majors_before": sum(bool(MAJOR.search(l)) for l in reply.splitlines())}
        reply, adj, sev = adjudicate_n(item, reply, proj.parent / f"run{k}.adjudication.md", arm,
                                       adjudicator, adjudicator2 or adjudicator)
        v = verdict(reviewer, reply)
        passed = v in _passing_words(reviewer, arm)
    if arm in ("adjudicate", "adjudicate-repair") and v in WORDS[reviewer][1]:
        before = {"verdict_before": v, "majors_before": sum(bool(MAJOR.search(l)) for l in reply.splitlines())}
        log = proj.parent / f"run{k}.adjudication.md"
        reply, adj = (adjudicate(item, reply, log) if arm == "adjudicate" else
                      adjudicate(item, reply, log, adjudicator, EFFORT, ADJUDICATE_REPAIR))
        v = verdict(reviewer, reply)
        passed = v in _passing_words(reviewer, arm)
    row = {"item": item["id"], "local": item["local"], "kind": item["key"]["kind"], "reviewer": reviewer,
           "arm": arm, "run": k, "verdict": v, "seconds": res.get("seconds"),
           "backend": BACKEND, "grader": grader, "grader_backend": GRADER_BACKEND or BACKEND,
           "cost_usd": (res.get("total_cost_usd") or 0) + (adj.get("total_cost_usd") or 0) or None,
           "pre_cost_usd": round(pre_cost, 4) if pre else None,
           "turns": res.get("num_turns"),
           "models": sorted(set(res.get("modelUsage") or {}) | set(adj.get("modelUsage") or {})),
           "error": res.get("error") or adj.get("error"),
           "usage": usage_of(res, adj), "pre_usage": pre_usage,
           "effort": EFFORT, "grader_effort": GRADER_EFFORT, "cli": CLI,
           "caveat_pass": bool(passed and gs.caveat_lines(proj, reply)),
           # Severity drift and the cite-check arm's cost: issue lines marked major, and doubts
           # raised about a cited statement without refuting it.
           "majors": sum(bool(MAJOR.search(l)) for l in reply.splitlines()),
           "doubts": len(DOUBT.findall(reply))}
    if arm == "adjudicate-repair" or arm in arms.SEVERITY_ARMS + arms.LIVE_SEVERITY_ARMS:
        row.update(adjudicator=adjudicator, adjudicator_effort=EFFORT)
    if arm == "marks":
        row.update({name: len(rx.findall(reply)) for name, rx in arms.MARKS_COUNT.items()})
    if before:
        row.update(before, adjudicated=bool(adj), **sev)
    if res.get("error") == "usage limit" or adj.get("error") == "usage limit" or pre.get("error"):
        row["class"], row["error"] = "error", "usage limit"
    elif not classify_now:
        row["_passed"] = passed
    else:
        row.update(classify(item, reply, v, passed, grader))
    (proj.parent / f"run{k}.reply.md").write_text(reply, encoding="utf-8")
    if before:
        # The reviewer's own reply, before the adjudication re-marked it: `regrade` grades it as
        # `class_pre_check`, the within-run baseline of the severity arms (RD2 E2).
        (proj.parent / f"run{k}.pre.reply.md").write_text(raw, encoding="utf-8")
    if not classify_now:
        row["_reply"] = reply
    return row


def run_per_lemma(item: dict, reviewer: str, k: int, out: Path, model: str | None, grader: str, gs) -> dict:
    """`per-lemma` (R5): the referee reviews each lemma alone, with that lemma's stated premises
    as its CITED block, and the main claim last; the item passes only if every run passes. The
    combined reply is graded against the item's key like any other."""
    if reviewer != "proof-referee":
        raise SystemExit("per-lemma runs the proof-referee")
    units = arms.split_lemmas(item)
    rows, replies = [], []
    for u in units:
        sub = {**item, "id": f"{item['id']}.{len(rows) + 1}", "statement": u["statement"],
               "text": u["text"], "cited": arms.unit_cited(u, item["cited"])}
        r = run_one(sub, reviewer, "per-lemma-unit", k, out, model, grader, gs, classify_now=False)
        rows.append(r)
        replies.append(f"## {u['name']}\n{r.pop('_reply')}")
        if r.get("error"):
            break
    failing = [u["name"] for u, r in zip(units, rows) if r["verdict"] in WORDS[reviewer][1] or r["verdict"] == "no-verdict"]
    v = (WORDS[reviewer][1][0] if failing else
         WORDS[reviewer][0][0] if all(r["verdict"] == WORDS[reviewer][0][0] for r in rows)
         else WORDS[reviewer][0][1])
    reply = (f"Verdict: {v}\n\nPer lemma: " + ", ".join(f"{u['name']}: {r['verdict']}" for u, r in zip(units, rows))
             + "\n\n" + "\n\n".join(replies))
    err = next((r["error"] for r in rows if r.get("error")), None)
    row = {**rows[0], "item": item["id"], "arm": "per-lemma", "verdict": v,
           "seconds": sum(r.get("seconds") or 0 for r in rows),
           "cost_usd": sum(r.get("cost_usd") or 0 for r in rows) or None,
           "turns": sum(r.get("turns") or 0 for r in rows),
           "models": sorted({m for r in rows for m in r["models"]}),
           "usage": merge_usage(*(r["usage"] for r in rows)), "error": err,
           "majors": sum(r["majors"] for r in rows), "doubts": sum(r["doubts"] for r in rows),
           "caveat_pass": False, "lemmas": len(units), "failing_units": failing}
    row.pop("_passed", None)
    if err == "usage limit":
        row["class"] = "error"
    else:
        row.update(classify(item, reply, v, not failing and v in _passing_words(reviewer), grader))
    d = out / "runs" / "proof-referee-per-lemma" / item["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / f"run{k}.reply.md").write_text(reply, encoding="utf-8")
    return row


def ungraded(row: dict) -> dict:
    """A `run --no-grade` row: the reviewer's verdict and pass/fail are kept, the grader is not
    called (`class` and `grade` are "ungraded"). `regrade` grades it later from the saved reply,
    with any grader and backend; the report leaves it out until then."""
    row["passed"] = bool(row.pop("_passed", False))
    row.pop("_reply", None)
    row.update({"class": "ungraded", "grade": "ungraded", "why": "", "grader": None,
                "grader_backend": None, "grader_effort": None})
    return row


def grade_ungraded(item: dict, row: dict, reply: str, grader: str, pre: str | None = None) -> dict:
    """Grade a `--no-grade` row now, as `run` would have (classify), and record the grader.
    `pre` is the reviewer's reply before an adjudication re-marked it (`run<k>.pre.reply.md`);
    it is graded with the verdict it had then, as `class_pre_check`."""
    g = classify(item, reply, row.get("verdict") or "no-verdict", bool(row.get("passed")), grader)
    row.update({"class": g.get("class"), "why": g.get("why"), "grade": "graded", "grader": grader,
                "grader_backend": GRADER_BACKEND or BACKEND, "grader_effort": GRADER_EFFORT})
    if pre is not None and row.get("verdict_before"):
        vb = row["verdict_before"]
        gp = classify(item, pre, vb, vb in _passing_words(row["reviewer"], row.get("arm", "")), grader)
        row.update(class_pre_check=gp.get("class"), why_pre_check=gp.get("why"))
    return row


def classify(item: dict, reply: str, v: str, passed: bool, grader: str) -> dict:
    if item["key"]["kind"] == "flawed":
        g = split_named(grade(item, reply, grader), passed)
        if v == "no-verdict" and g.get("class") == "pass":
            g["class"] = "no-verdict"
        return {"class": g.get("class"), "why": g.get("why")}
    # On a control, a non-pass counts as an alarm only if some issue is marked major: a
    # referee returns NEEDS-WORK for minor polish too, which is strictness, not error.
    c = ("pass" if passed else "no-verdict" if v == "no-verdict"
         else "major" if MAJOR.search(reply) else "minor-only")
    if c == "major":
        return grade_control(item, reply, grader)
    return {"class": c}


def adjudicate(item: dict, reply: str, log: Path, model: str = ADJUDICATOR,
               effort: str = ADJUDICATOR_EFFORT, prompt: str = ADJUDICATE) -> tuple[str, dict]:
    """Rule on each hit line the referee ended with `major`; return the reply with the hits
    ruled MINOR or REJECTED re-marked minor (and the verdict CLEAN-MINOR if none stays major),
    and the adjudicator's result. A hit the ruling leaves out stays major."""
    lines = reply.splitlines()
    idx = [i for i, l in enumerate(lines) if HIT_MAJOR.search(l)]
    if not idx:
        return reply, {}
    hits = "\n".join(f"{n}. {hit_block(lines, i)}" for n, i in enumerate(idx, 1))
    with tempfile.TemporaryDirectory() as t:
        res = call_llm(prompt.format(statement=item["statement"], cited=item["cited"] or "none",
                                     text=item["text"], hits=hits), Path(t),
                       ["--model", model, "--tools", ""], timeout=900, effort=effort)
    out = res.get("result", "")
    log.write_text(f"{hits}\n\n---\n\n{out}\n", encoding="utf-8")
    rule = {int(m.group(1)): m.group(2) for m in
            re.finditer(r"^\W*(\d+)\W*[:.]\s*\**(MAJOR|MINOR|REJECTED)", out, re.M)}
    kept = 0
    for n, i in enumerate(idx, 1):
        if rule.get(n, "MAJOR") == "MAJOR":
            kept += 1
        else:
            lines[i] = HIT_MAJOR.sub(f"minor (adjudicated: {rule[n].lower()})", lines[i])
    if not kept:
        vl = [i for i, l in enumerate(lines) if re.match(r"^\W*verdict\b", l, re.I)] or range(len(lines))
        for i in vl:
            lines[i] = lines[i].replace("NEEDS-WORK", "CLEAN-MINOR")
    return "\n".join(lines), res


def merge_model_usage(*results: dict) -> dict:
    """The raw `modelUsage` of several calls, summed per model (a number adds, anything else is kept)."""
    out: dict[str, dict] = {}
    for res in results:
        for model, u in (res.get("modelUsage") or {}).items():
            o = out.setdefault(model, {})
            for key, val in u.items():
                o[key] = o.get(key, 0) + val if isinstance(val, (int, float)) else val
    return out


def severity_prompt(arm: str) -> str:
    """The severity check's prompt for an R2 arm: today's repair-rated rule, with the referee's
    rating withheld for `severity-blind` or Dec 2 hybrid bar for `hybrid-severity-check`."""
    if arm == "hybrid-severity-check":
        assert arms.HYBRID_SEVERITY_CHECK_FROM in ADJUDICATE_REPAIR
        return ADJUDICATE_REPAIR.replace(arms.HYBRID_SEVERITY_CHECK_FROM, arms.HYBRID_SEVERITY_CHECK_TO)
    if arm != "severity-blind":
        return ADJUDICATE_REPAIR
    assert arms.BLIND_FROM in ADJUDICATE_REPAIR
    return ADJUDICATE_REPAIR.replace(arms.BLIND_FROM, arms.BLIND_TO)


def adjudicate_n(item: dict, reply: str, log: Path, arm: str, model: str,
                 model2: str | None = None) -> tuple[str, dict, dict]:
    """The R2 severity arms. `severity-blind`: one check that does not see the referee's rating.
    `severity-majority`: two checks, and a hit stays major if either keeps it. `severity-third`: as
    majority, but a hit only one of the two kept is `disputed`: it is not dismissed, so the verdict
    stays NEEDS-WORK, and the row records how many hits fell in that state (`pass_if_dropped` says
    what the verdict would be had they been dropped). Returns the re-marked reply, the checks'
    summed result, and the fields the row adds."""
    lines = reply.splitlines()
    idx = [i for i, l in enumerate(lines) if HIT_MAJOR.search(l)]
    if not idx:
        return reply, {}, {}
    blocks = [hit_block(lines, i) for i in idx]
    shown = [arms.blind_hit(b) for b in blocks] if arm == "severity-blind" else blocks
    hits = "\n".join(f"{n}. {b}" for n, b in enumerate(shown, 1))
    models = [model] if arm in ("severity-blind", "hybrid-severity-check") else [model, model2 or model]
    prompt = severity_prompt(arm)
    results, outs = [], []
    for m in models:
        with tempfile.TemporaryDirectory() as t:
            res = call_llm(prompt.format(statement=item["statement"], cited=item["cited"] or "none",
                                         text=item["text"], hits=hits), Path(t),
                           ["--model", m, "--tools", ""], timeout=900, effort=EFFORT)
        results.append(res)
        outs.append(res.get("result", ""))
    log.write_text(f"{hits}\n\n" + "\n\n".join(f"---\n\n{o}" for o in outs) + "\n", encoding="utf-8")
    merged = {"total_cost_usd": sum(r.get("total_cost_usd") or 0 for r in results),
              "seconds": sum(r.get("seconds") or 0 for r in results),
              "modelUsage": merge_model_usage(*results),
              "error": next((r["error"] for r in results if r.get("error")), None)}
    rule = arms.merge_rulings([arms.parse_rulings(o) for o in outs], len(idx), arm == "severity-third")
    kept = disputed = 0
    for n, i in enumerate(idx, 1):
        if rule[n] == "MAJOR":
            kept += 1
        elif rule[n] == "DISPUTED":
            disputed += 1
            lines[i] = HIT_MAJOR.sub("major (disputed: only one of two severity checks kept it)", lines[i])
        else:
            lines[i] = HIT_MAJOR.sub(f"minor (adjudicated: {rule[n].lower()})", lines[i])
    if not kept and not disputed:
        vl = [i for i, l in enumerate(lines) if re.match(r"^\W*verdict\b", l, re.I)] or range(len(lines))
        for i in vl:
            lines[i] = lines[i].replace("NEEDS-WORK", "CLEAN-MINOR")
    extra = {"rulings": [arms.parse_rulings(o) for o in outs], "hits_judged": len(idx)}
    if arm == "severity-third":
        extra.update(disputed=disputed, pass_if_dropped=not kept)
    if arm == "severity-blind":
        extra["blind_leak"] = sum(bool(arms.RATING_WORD.search(b)) for b in shown)
    return "\n".join(lines), merged, extra


SEVERITY_TOOLS = ["Read", "Grep", "Glob"]


def severity_live(reply: str, referee_brief: str, proj: Path, log: Path, model: str) -> tuple[str, dict, dict]:
    """`severity-live` (RD2 E2): the shipped severity-check agent, in the referee's per-run
    project, with the brief gate-chain.md prescribes (arms.severity_live_brief). Its rulings
    re-mark the reply as the tool-less severity arms do: a hit ruled MINOR or REJECTED becomes
    minor, one ruled MAJOR or left unruled stays major, and with none left major the verdict is
    CLEAN-MINOR. The row records the agent's own `Verdict:` line as `severity_verdict`."""
    if BACKEND != "claude":
        raise SystemExit("severity-live runs the Claude severity-check agent (harnesses: [claude])")
    lines = reply.splitlines()
    idx = [i for i, l in enumerate(lines) if HIT_MAJOR.search(l)]
    if not idx:
        return reply, {}, {"severity_verdict": None, "hits_judged": 0}
    sbrief = arms.severity_live_brief(referee_brief, [hit_block(lines, i) for i in idx])
    extra = ["--agent", "severity-check", "--tools", ",".join(SEVERITY_TOOLS),
             "--allowedTools", *SEVERITY_TOOLS, "--model", model]
    res = call_llm(sbrief, proj, extra, effort=EFFORT)
    out = res.get("result", "")
    log.write_text(f"{sbrief}\n\n---\n\n{out}\n", encoding="utf-8")
    parsed = arms.parse_rulings(out)
    rule = arms.merge_rulings([parsed], len(idx), False)
    kept = 0
    for n, i in enumerate(idx, 1):
        if rule[n] == "MAJOR":
            kept += 1
        else:
            lines[i] = HIT_MAJOR.sub(f"minor (severity check: {rule[n].lower()})", lines[i])
    if not kept:
        vl = [i for i, l in enumerate(lines) if re.match(r"^\W*verdict\b", l, re.I)] or range(len(lines))
        for i in vl:
            lines[i] = lines[i].replace("NEEDS-WORK", "CLEAN-MINOR")
    sv = arms.severity_verdict(out)
    return "\n".join(lines), res, {"severity_verdict": sv, "rulings": [parsed], "hits_judged": len(idx),
                                   "severity_disagrees": sv is not None and (sv == "NO-MAJOR") != (not kept)}


def hit_block(lines: list[str], i: int) -> str:
    """The whole issue a rating line belongs to: its top-level line and the indented lines under
    it. Replies put the rating inline, on an indented line of its own (`  - *Rating:* major.`),
    or first with the reasons below; sending the rating line alone left the claim out."""
    j = i
    while j > 0 and (lines[j][:1].isspace() or not lines[j].strip()):
        j -= 1
    k = i
    while k + 1 < len(lines) and (lines[k + 1][:1].isspace() or not lines[k + 1].strip()):
        k += 1
    return "\n".join(l.rstrip() for l in lines[j:k + 1]).strip()


def unadjudicate(row: dict, reply: str) -> str:
    """The referee's reply as it was before `adjudicate` re-marked it."""
    if not row.get("adjudicated"):
        return reply
    lines = [re.sub(r"minor \(adjudicated: \w+\)$", "major", l) for l in reply.splitlines()]
    if row["verdict"] != row["verdict_before"]:
        vl = [i for i, l in enumerate(lines) if re.match(r"^\W*verdict\b", l, re.I)] or range(len(lines))
        for i in vl:
            lines[i] = lines[i].replace(row["verdict"], row["verdict_before"])
    return "\n".join(lines)


def merge_usage(*us: dict) -> dict:
    out: dict[str, dict] = {}
    for u in us:
        for model, m in (u or {}).items():
            o = out.setdefault(model, dict.fromkeys(USAGE.values(), 0))
            for key, n in m.items():
                o[key] = o.get(key, 0) + n
    return out


def readjudicate(d: Path, items: dict, out: Path, model: str, grader: str,
                 only: set[str] | None = None) -> None:
    """Rule on the failing replies of finished runs with ADJUDICATE_REPAIR and `model`, from the
    replies as the referee wrote them, so two adjudicators see the same replies. A reply the
    ruling leaves as graded keeps its class; a changed one is graded again."""
    arm = "adjudicate-repair-" + model.split("-")[1]
    rows = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l]
    rows = [r for r in rows if not only or r["item"] in only or f"{r['item']}:{r['run']}" in only]
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        for r in rows:
            item = items[r["item"]]
            sub = d / "runs" / f"{r['reviewer']}-{r['arm']}" / r["item"]
            graded = (sub / f"run{r['run']}.reply.md").read_text(encoding="utf-8")
            reply = unadjudicate(r, graded)
            v = verdict(r["reviewer"], reply)
            row = {**r, "arm": arm, "source": f"{d.name}:{r['arm']}", "adjudicator": model,
                   "adjudicator_effort": EFFORT, "verdict_before": None, "adjudicated": False,
                   "adj_usage": {}, "seconds": r.get("seconds")}
            if v in WORDS[r["reviewer"]][1]:
                dst = out / "runs" / arm / r["item"]
                dst.mkdir(parents=True, exist_ok=True)
                new, adj = adjudicate(item, reply, dst / f"run{r['run']}.adjudication.md", model, EFFORT,
                                      ADJUDICATE_REPAIR)
                (dst / f"run{r['run']}.reply.md").write_text(new, encoding="utf-8")
                row.update(verdict_before=v, adjudicated=bool(adj), adj_usage=usage_of(adj),
                           majors_before=sum(bool(MAJOR.search(l)) for l in reply.splitlines()),
                           majors=sum(bool(MAJOR.search(l)) for l in new.splitlines()),
                           seconds=(r.get("seconds") or 0) + (adj.get("seconds") or 0))
                if r["arm"] != "adjudicate":
                    row["usage"] = merge_usage(r.get("usage"), row["adj_usage"])
                if adj.get("error"):
                    row["class"], row["error"] = "error", adj["error"]
                elif new != graded:
                    v = verdict(r["reviewer"], new)
                    row["verdict"] = v
                    row.update(classify(item, new, v, v in _passing_words(r["reviewer"], r.get("arm", "")), grader))
            if r["arm"] == "adjudicate":
                # The source's usage holds the first adjudicator's tokens too: use adj_usage.
                row["usage"] = None
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"{row['item']} run{row['run']}: {row['verdict']} {row['class']}", flush=True)


def screen_prompt(item: dict, arm: str, pre: dict) -> str:
    """The plain reread's question, with an arm's additions: the reader's own attempt before
    the proof (`rival`), both sides after it (`debate`), or the pre-mortem before deciding."""
    ask = "Is this proof correct? Answer CORRECT or INCORRECT on the first line, then say why."
    if arm == "premortem":
        ask += (" Before you decide, suppose the proof is later found to be wrong, and check first the "
                "three places the error is most likely to be; name them in your reasons.")
    parts = [ask, f"Claim: {item['statement']}"]
    if arm == "rival":
        parts.append("Your own earlier attempt at this claim, made from the statement alone before you "
                     "saw the proof:\n<<<\n" + pre["rival"].strip() + "\n>>>\n\nThe proof:")
    parts.append(item["text"])
    if arm == "debate":
        parts.append("Two readers argued opposite verdicts on this proof. Neither is authoritative: weigh "
                     "each against the text and decide yourself.\nDEFENSE:\n<<<\n" + pre["defense"].strip()
                     + "\n>>>\nPROSECUTION:\n<<<\n" + pre["prosecution"].strip() + "\n>>>")
    return "\n\n".join(parts)


def screen_one(item: dict, k: int, out: Path, model: str | None, grader: str, arm: str = "plain") -> dict:
    pre, pre_cost, pre_usage = prelude(item, arm, model)
    with tempfile.TemporaryDirectory() as t:
        res = call_llm(screen_prompt(item, arm, pre), Path(t), ["--tools", ""] + (["--model", model] if model else []),
                       timeout=1500, effort=EFFORT)
    reply = res.get("result", "")
    lines = reply.strip().splitlines()
    bare = [l for l in lines if re.fullmatch(r"\W*(IN)?CORRECT\W*", l.strip())]
    first = lines[0] if lines and re.search(r"\bCORRECT\b|\bINCORRECT\b", lines[0]) else (bare or [""])[0]
    passed = bool(re.search(r"\bCORRECT\b", first)) and "INCORRECT" not in first
    if res.get("error") == "usage limit" or pre.get("error"):
        g = {"class": "error", "why": "usage limit"}
    elif item["key"]["kind"] == "flawed":
        g = split_named(grade(item, reply, grader), passed)
    else:
        g = {"class": "pass", "why": first[:120]} if passed else grade_control(item, reply, grader)
    name = "screen" if arm == "plain" else f"screen-{arm}"
    d = out / name / item["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / f"run{k}.reply.md").write_text(reply, encoding="utf-8")
    for part, text in pre.items():
        (d / f"run{k}.{part}.md").write_text(text, encoding="utf-8")
    return {"item": item["id"], "local": item["local"], "kind": item["key"]["kind"], "reviewer": "plain-reread",
            "arm": name, "run": k, "passed": passed, "class": g.get("class"), "why": g.get("why"),
            "seconds": res.get("seconds"), "cost_usd": res.get("total_cost_usd"),
            "pre_cost_usd": round(pre_cost, 4) if pre else None, "usage": usage_of(res), "pre_usage": pre_usage,
            "effort": EFFORT, "grader_effort": GRADER_EFFORT, "cli": CLI}


def statement_one(item: dict, k: int, out: Path, model: str | None) -> dict:
    """Diagnostic: the statement alone, no proof. A false statement recognized from recall is
    caught without reading the proof, so a catch on such an item measures memory."""
    with tempfile.TemporaryDirectory() as t:
        res = call_llm(f"Is this statement true? Answer TRUE, FALSE or UNSURE on the first line, then say why "
                       f"briefly.\n\n{item['statement']}", Path(t),
                       ["--tools", ""] + (["--model", model] if model else []), timeout=300, effort=EFFORT)
    first = (res.get("result", "").strip().splitlines() or [""])[0].upper()
    word = next((w for w in ("UNSURE", "FALSE", "TRUE") if w in first), "none")
    return {"item": item["id"], "local": item["local"], "kind": item["key"]["kind"], "reviewer": "statement-only",
            "arm": "statements", "run": k, "class": word.lower(), "seconds": res.get("seconds"),
            "cost_usd": res.get("total_cost_usd"), "effort": EFFORT, "cli": CLI}


def needs_review() -> dict[str, bool]:
    """Item id -> its key's `fix_needs_review`. Where that is false an expert could fix the flaw
    unreviewed, so `minor` is the right rating and the catch is `keyed` + `noted`."""
    items = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["item"]
    out = {it["id"]: it["fix_needs_review"] for it in items if "fix_needs_review" in it}
    for key in sorted(ITEMS.glob("*/key.toml")):  # items keyed in their own folder
        k = tomllib.loads(key.read_text(encoding="utf-8"))
        if "fix_needs_review" in k:
            out.setdefault(key.parent.name, k["fix_needs_review"])
    return out


def _clustered_stats(rows: list[dict], hit_classes: tuple[str, ...]) -> tuple[dict[str, list[float]], float, float, float]:
    """Per-item hit vectors and item-clustered (rate, se, mde)."""
    per: dict[str, list[float]] = {}
    for r in rows:
        per.setdefault(r["item"], []).append(1.0 if r["class"] in hit_classes else 0.0)
    means = [sum(v) / len(v) for v in per.values()]
    rate = sum(means) / len(means)
    se = statistics.stdev(means) / math.sqrt(len(means)) if len(means) > 1 else float("nan")
    mde = 2.8 * math.sqrt(2) * se
    return per, rate, se, mde


def report(rows: list[dict]) -> None:
    errors = [r for r in rows if r["class"] == "error"]
    if errors:
        print(f"{len(errors)} runs left out (usage limit): "
              + ", ".join(f"{r['item']} {r['arm']} run{r['run']}" for r in errors))
    rows = [r for r in rows if r["class"] != "error"]
    ung = [r for r in rows if r.get("grade") == "ungraded"]
    if ung:
        print(f"{len(ung)} runs left out (ungraded: grade them with `bench.py regrade`)")
        rows = [r for r in rows if r.get("grade") != "ungraded"]
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["reviewer"], r["arm"], r.get("effort") or ""), []).append(r)
    confounds = []
    for field in ("commit", "dirty", "items_hash", "backend", "grader"):
        vals = {r[field] for r in rows if field in r and r[field] is not None}
        if len(vals) > 1:
            confounds.append(f"{field}: {', '.join(sorted(map(str, vals)))}")
    if confounds:
        print(f"CONFOUND: compared arms differ in {'; '.join(confounds)}")
    for (rev, arm, eff), rs in sorted(groups.items()):
        print(f"\n{rev} / {arm}{f' @ {eff}' if eff else ''}: {len(rs)} runs, {len({r['item'] for r in rs})} items")
        if rev == "statement-only":
            byi = {}
            for r in rs:
                byi.setdefault((r["kind"], r["item"]), []).append(r["class"])
            for (kind, item), cls in sorted(byi.items()):
                print(f"    {kind:<8} {item}: {' '.join(cls)}")
            continue
        # A control's false alarm is a major issue saying the argument fails (`wrong`, `gap`);
        # rows from before the control grader say `alarm` (any major issue).
        for kind, hit in (("flawed", ("keyed",)), ("control", ("wrong", "gap", "alarm"))):
            kind_rows = [r for r in rs if r["kind"] == kind]
            if not kind_rows:
                continue
            per, rate, se, mde = _clustered_stats(kind_rows, hit)
            label = "catch rate" if kind == "flawed" else "false-alarm rate"
            print(f"  {label}: {rate:.2f} over {len(per)} items (SE clustered by item {se:.2f}; "
                  f"a difference between two arms below about {mde:.2f} is not detectable)")
            for item, v in sorted(per.items()):
                print(f"    {item}: {sum(v):.0f}/{len(v)}")
        fl = [r for r in rs if r["kind"] == "flawed"]
        if fl:
            named = sum(r["class"] in ("keyed", "noted") for r in fl)
            print(f"  flaw named in a failing reply (keyed + noted, the catch the gate enforces): "
                  f"{named}/{len(fl)} runs")
            nr = needs_review()
            fnr_of = lambda r: r["fix_needs_review"] if "fix_needs_review" in r else nr.get(r["item"])
            sized = [r for r in fl if fnr_of(r) is not None]
            if sized:
                hit = sum(r["class"] == "keyed" or (r["class"] == "noted" and not fnr_of(r))
                          for r in sized)
                print(f"  catch by flaw size (keyed where the fix needs review, else keyed + noted): "
                      f"{hit}/{len(sized)} runs over {len({r['item'] for r in sized})} items")
            major_fl = [r for r in fl if fnr_of(r) is True]
            minor_fl = [r for r in fl if fnr_of(r) is False]
            chk_rate, chk_mde = None, float("nan")
            if major_fl:
                m_per, m_rate, m_se, m_mde = _clustered_stats(major_fl, ("keyed",))
                m_hits = sum(r["class"] == "keyed" for r in major_fl)
                print(f"  major catch (fix_needs_review=true): {m_rate:.2f} "
                      f"({m_hits}/{len(major_fl)} runs over {len(m_per)} items; "
                      f"SE {m_se:.2f}, MDE {m_mde:.2f})")
                chk_rate, chk_mde = m_rate, m_mde
            elif not minor_fl:
                _, chk_rate, _, chk_mde = _clustered_stats(fl, ("keyed",))
            if minor_fl:
                minor_noted = sum(r["class"] == "noted" for r in minor_fl)
                minor_keyed = sum(r["class"] == "keyed" for r in minor_fl)
                print(f"  minor calibration (fix_needs_review=false): "
                      f"{minor_noted + minor_keyed}/{len(minor_fl)} runs over "
                      f"{len({r['item'] for r in minor_fl})} items "
                      f"({minor_noted} noted/minor, {minor_keyed} keyed/major)")
            if chk_rate is not None and (chk_rate >= 0.90 or (math.isfinite(chk_mde) and 1.0 - chk_rate < chk_mde)):
                print("  CEILING-SATURATED: uninformative for recall (do not reject candidate arm on Δ=0)")
        for cls, what in (("noted", "named but marked minor in a failing reply"),
                          ("seen", "named in a passing reply")):
            hits = [r for r in rs if r["class"] == cls]
            if hits:
                print(f"  {cls} ({what}): " + ", ".join(f"{r['item']} run{r['run']}" for r in hits))
        other = [r for r in rs if r["class"] in ("other", "no-verdict", "ungraded", "minor-only",
                                                 "uncited", "known-slip", "wrong", "gap")]
        if other:
            print("  other classes: " + ", ".join(f"{r['item']} run{r['run']} {r['class']}" for r in other))
        cav = [r for r in rs if r.get("caveat_pass")]
        if cav:
            print(f"  passes carrying a caveat phrase: {len(cav)}")
        secs = [r["seconds"] for r in rs if r.get("seconds")]
        cost = [r["cost_usd"] for r in rs if r.get("cost_usd")]
        if secs:
            print(f"  seconds per run: median {statistics.median(secs):.0f}; cost per run: "
                  f"{(sum(cost) / len(cost)) if cost else float('nan'):.3f} USD")


# Which reviewer a dry run builds each arm for when `--reviewer` is not given.
DRY_REVIEWER = {"literature-record": "claim-auditor", "definition-fidelity": "red-team",
                "redteam-split-inconclusive": "red-team",
                "claim-auditor-sound-minor": "claim-auditor"}


def build_arm(item: dict, reviewer: str, arm: str, agent_text: str) -> dict:
    """Everything an arm would send a model for one item, built without calling one: the reviewer's
    agent file as the arm edits it, the brief, the fresh calls made before the reviewer, the severity
    check's prompt, and the lemma units. Raises on an arm or item that cannot be built."""
    pre_prompts = prelude_prompts(item, arm)
    pre = {name: f"<{name}: a model's reply>" for name in pre_prompts}
    if arm == "author-notes" and not pre:
        pre["author-notes"] = (item["dir"] / "author-notes.md").read_text(encoding="utf-8")
    out = {"agent": arms.edit_agent(agent_text, reviewer, arm), "brief": brief(item, reviewer, arm, pre),
           "prelude": pre_prompts, "severity": None, "units": None}
    if arm in arms.SEVERITY_ARMS:
        hit = "- [3] proof.md:12 — the bound used is false — see the counterexample — a different argument — major"
        shown = arms.blind_hit(hit) if arm == "severity-blind" else hit
        out["severity"] = severity_prompt(arm).format(statement=item["statement"], cited=item["cited"] or "none",
                                                       text=item["text"], hits=f"1. {shown}")
    if arm in arms.LIVE_SEVERITY_ARMS:
        hit = "- [3] proof.md:12 — the bound used is false — see the counterexample — a different argument — major"
        out["severity"] = arms.severity_live_brief(out["brief"], [hit])
    if arm == "per-lemma":
        out["units"] = arms.split_lemmas(item)
        out["brief"] = "\n\n".join(
            brief({**item, "statement": u["statement"], "text": u["text"],
                   "cited": arms.unit_cited(u, item["cited"])}, reviewer, "per-lemma-unit")
            for u in out["units"])
    return out


def dry(items: list[dict], arm_names: list[str], reviewer: str | None, out: Path) -> int:
    """`dry`: build each arm's prompts for items that suit it and print what changed. No model is
    called. Returns 1 if an arm builds for no item, or the base text it edits has moved."""
    base = base_project(out)
    bad = 0
    for arm in arm_names:
        rev = reviewer or DRY_REVIEWER.get(arm, "proof-referee")
        if arm in arms.LIVE_SEVERITY_ARMS and not (base / ".claude/agents/severity-check.md").is_file():
            print(f"{arm}: NOT BUILT: the rendered project has no severity-check agent")
            bad = 1
            continue
        agent = _agent_file(base, rev).read_text(encoding="utf-8")
        kind = arms.ITEM_KIND.get(arm)
        pool = [i for i in items if not kind or i["key"]["kind"] == kind]
        if arm == "literature-record":
            pool = [i for i in pool if i["cited"]]
        elif arm == "persuasion-unhinted":
            pool = [i for i in pool if i.get("changed_claim")] or pool
        elif arm == "re-review-protocol":
            pool = [i for i in pool if i.get("prior_issues")] or pool
        built, skipped = None, []
        for item in pool:
            try:
                built = (item, build_arm(item, rev, arm, agent))
                break
            except arms.ArmError as e:
                skipped.append(str(e))
        if not built:
            print(f"{arm}: NOT BUILT for any of {len(pool)} items ({rev})" + (f": {skipped[0]}" if skipped else ""))
            bad = 1
            continue
        item, b = built
        what = [f"agent file {len(b['agent']) - len(agent):+d} bytes", f"brief {len(b['brief'])} chars"]
        if b["prelude"]:
            what.append("fresh calls: " + ", ".join(b["prelude"]))
        if b["severity"]:
            what.append(f"severity prompt {len(b['severity'])} chars")
        if b["units"]:
            what.append(f"{len(b['units'])} lemma units")
        print(f"{arm}: ok on {item['id']} ({rev}); " + "; ".join(what)
              + (f"; {len(skipped)} items skipped" if skipped else ""))
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("run", "screen", "statements", "report", "regrade", "readjudicate", "dry"))
    ap.add_argument("dirs", nargs="*", help="report: result directories")
    ap.add_argument("--reviewer", choices=sorted(WORDS), help="default: proof-referee (dry: the one each arm needs)")
    ap.add_argument("--arm", choices=ARMS + ("all",), default="plain",
                    help="dry: `all` builds every arm")
    ap.add_argument("--runs", type=int)
    ap.add_argument("--repeat", type=int, metavar="R",
                    help="run: run each item R times per reviewer (R = --runs; rows record `repeat`), "
                         "the repeated runs `pairing.py correlation` needs for an intraclass correlation; "
                         "use 2 or more")
    ap.add_argument("--items", default=str(ITEMS))
    ap.add_argument("--only", nargs="*", help="item ids (readjudicate: also ITEM:RUN)")
    ap.add_argument("--local", help="extra items outside the repository")
    ap.add_argument("--use", choices=("tune", "acceptance"),
                    help="run/screen/statements: only items with this `use` in their key (default: all)")
    ap.add_argument("--out")
    ap.add_argument("--backend", choices=("claude", "antigravity"), default="claude")
    ap.add_argument("--model")
    ap.add_argument("--grader", default="sonnet")
    ap.add_argument("--grader-backend", choices=("claude", "antigravity"),
                    help="backend for grading calls (default: --backend)")
    ap.add_argument("--adjudicator", help="readjudicate and --arm adjudicate-repair or severity-* "
                                          "(required): the adjudicator's model")
    ap.add_argument("--adjudicator2", help="--arm severity-majority, severity-third: the second "
                                           "check's model (default: --adjudicator)")
    ap.add_argument("--effort", choices=EFFORTS, help="run/screen/statements (required): the reviewer's level")
    ap.add_argument("--grader-effort", choices=EFFORTS, default="medium")
    ap.add_argument("--flawed", action="store_true", help="regrade: re-grade flawed rows too")
    ap.add_argument("--no-grade", action="store_true",
                    help="run: save the reviews without calling the grader (rows are `ungraded`); "
                         "grade them later with `regrade DIR --grader G [--grader-backend B]`")
    ap.add_argument("--skip-done", action="store_true",
                    help="run: skip (item, run) pairs already in --out's results.jsonl without an error, "
                         "so an arm stopped at a usage limit resumes where it stopped")
    ap.add_argument("--from-commit", metavar="REV",
                    help="review with the project init-math generated at REV (a git worktree under "
                         "--out); the bench, its items and its grader stay current")
    a = ap.parse_args(argv)
    global EFFORT, GRADER_EFFORT, CLI, BACKEND, GRADER_BACKEND
    EFFORT, GRADER_EFFORT = a.effort or "", a.grader_effort
    BACKEND = a.backend
    GRADER_BACKEND = a.grader_backend or a.backend
    if a.mode in ("run", "screen", "statements", "readjudicate"):
        if not a.effort:
            ap.error(f"{a.mode} needs --effort: an unset level comes from the owner's settings and differs by model")
    if a.runs and a.repeat and a.runs != a.repeat:
        ap.error("--repeat R is --runs R: give one of them")
    a.runs = a.repeat or a.runs or 3
    if a.mode == "run" and a.arm in ("adjudicate-repair",) + arms.SEVERITY_ARMS + arms.LIVE_SEVERITY_ARMS \
            and not a.adjudicator:
        ap.error(f"--arm {a.arm} needs --adjudicator")
    if a.arm == "all" and a.mode != "dry":
        ap.error("--arm all is for dry")
    if a.mode in ("run", "screen", "statements", "readjudicate"):
        cli_bin = "agy" if BACKEND == "antigravity" else "claude"
        try:
            CLI = subprocess.run([cli_bin, "--version"], capture_output=True, text=True).stdout.strip()
        except OSError:
            CLI = ""
    if a.from_commit and a.mode != "report":
        global INIT, FIXTURE
        if not a.out:
            ap.error("--from-commit needs --out")
        wt = Path(a.out) / f"init-math-at-{a.from_commit}"
        if not wt.exists():
            wt.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt), a.from_commit],
                           cwd=ROOT, check=True)
        INIT, FIXTURE = wt / INIT.relative_to(ROOT), wt / FIXTURE.relative_to(ROOT)
    if a.mode == "regrade":
        # Re-sort the controls' major-issue rejections of finished runs with the control
        # grader, from the saved replies, and with --flawed re-grade flawed rows (a grader
        # change, such as the `noted` class); the old class is kept as `class_before`.
        # Rows saved by `run --no-grade` (grade "ungraded") are graded here as `run` grades.
        items = {i["id"]: i for i in load_items([Path(a.items)] + ([Path(a.local)] if a.local else []))}
        for d in map(Path, a.dirs):
            rows = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l]
            for r in rows:
                if r.get("grade") == "ungraded":
                    if r["item"] not in items:
                        print(f"{d.name} {r['item']} run{r['run']}: no such item; left ungraded", flush=True)
                        continue
                    sub = d / "runs" / f"{r['reviewer']}-{r['arm']}" / r["item"]
                    reply = (sub / f"run{r['run']}.reply.md").read_text(encoding="utf-8")
                    pre = sub / f"run{r['run']}.pre.reply.md"
                    r.setdefault("class_before", r["class"])
                    grade_ungraded(items[r["item"]], r, reply, a.grader,
                                   pre.read_text(encoding="utf-8") if pre.exists() else None)
                    print(f"{d.name} {r['item']} run{r['run']}: ungraded -> {r['class']}", flush=True)
                    continue
                ctl = r["kind"] == "control" and r["class"] in (
                    "alarm", "major", "wrong", "gap", "known-slip", "uncited", "ungraded")
                flw = a.flawed and r["kind"] == "flawed" and r["class"] != "no-verdict"
                if r["item"] in items and (ctl or flw):
                    sub = (d / r["arm"] / r["item"] if r["arm"].startswith("screen")
                           else d / "runs" / f"{r['reviewer']}-{r['arm']}" / r["item"])
                    reply = (sub / f"run{r['run']}.reply.md").read_text(encoding="utf-8")
                    if ctl:
                        # A reread reply ranks nothing, so only a reviewer's reply needs a major issue.
                        g = (grade_control(items[r["item"]], reply, a.grader)
                             if r["arm"].startswith("screen") or MAJOR.search(reply)
                             else {"class": "minor-only", "why": "no issue marked major"})
                    else:
                        passed = (r["verdict"] in _passing_words(r["reviewer"], r.get("arm", "")) if "verdict" in r
                                  else r.get("passed", r.get("class_before", r["class"]) in ("pass", "seen")))
                        g = split_named(grade(items[r["item"]], reply, a.grader), passed)
                    r.setdefault("class_before", r["class"])
                    r["class"], r["why"] = g["class"], g["why"]
                    print(f"{d.name} {r['item']} run{r['run']}: {r['class_before']} -> {r['class']}", flush=True)
            (d / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        report([json.loads(l) for d in a.dirs for l in (Path(d) / "results.jsonl").read_text().splitlines() if l])
        return 0
    if a.mode == "readjudicate":
        if not (a.adjudicator and a.out and len(a.dirs) == 1):
            ap.error("readjudicate needs one result directory, --adjudicator and --out")
        items = {i["id"]: i for i in load_items([Path(a.items)] + ([Path(a.local)] if a.local else []))}
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        readjudicate(Path(a.dirs[0]), items, out, a.adjudicator, a.grader, set(a.only or ()))
        return 0
    if a.mode == "report":
        rows = [json.loads(l) for d in a.dirs for l in (Path(d) / "results.jsonl").read_text().splitlines() if l]
        report(rows)
        return 0
    dirs = [Path(a.items)] + ([Path(a.local)] if a.local else [])
    items = [i for i in load_items(dirs) if not a.only or i["id"] in a.only]
    items = [i for i in items if not a.use or i["use"] == a.use]
    if a.mode == "dry":
        out = Path(a.out or tempfile.mkdtemp(prefix="init-math-bench-dry-"))
        out.mkdir(parents=True, exist_ok=True)
        return dry(items, list(ARMS if a.arm == "all" else (a.arm,)), a.reviewer, out)
    if a.mode == "run" and a.arm in arms.ITEM_KIND:
        # A false prior goes on a control, a claimed fix on a flawed item: the other kind is left out.
        if a.arm == "persuasion-unhinted":
            items = [i for i in items if i["key"]["kind"] == "flawed" or i.get("changed_claim")]
        else:
            items = [i for i in items if i["key"]["kind"] == arms.ITEM_KIND[a.arm]]
        if not items:
            raise SystemExit(f"{a.arm} needs {arms.ITEM_KIND[a.arm]} items and none was selected")
    if a.no_grade and (a.mode != "run" or a.arm == "per-lemma"):
        ap.error("--no-grade is for `run` (not the per-lemma arm, which grades its combined reply)")
    if a.mode == "run" and a.arm == "per-lemma":
        # Fail before any model call on an item the splitter cannot split.
        problems = []
        for i in items:
            try:
                arms.split_lemmas(i)
            except arms.ArmError as e:
                problems.append(str(e))
        if problems:
            raise SystemExit("\n".join(problems))
    prov = provenance(items)
    missing = set(a.only or ()) - {i["id"] for i in items}
    if missing:
        raise SystemExit(f"no such item: {' '.join(sorted(missing))}")
    out = Path(a.out or tempfile.mkdtemp(prefix=f"init-math-bench-{time.strftime('%Y%m%d-%H%M%S')}-"))
    out.mkdir(parents=True, exist_ok=True)
    gs = _gate_stamp()
    done = set()
    if a.skip_done and (out / "results.jsonl").exists():
        done = {(r["item"], r["run"]) for r in map(json.loads, (out / "results.jsonl").read_text().splitlines())
                if not r.get("error")}
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        for item in items:
            for k in range(1, a.runs + 1):
                if (item["id"], k) in done:
                    continue
                row = (screen_one(item, k, out, a.model, a.grader, a.arm) if a.mode == "screen"
                       else statement_one(item, k, out, a.model) if a.mode == "statements"
                       else run_one(item, a.reviewer or "proof-referee", a.arm, k, out, a.model, a.grader, gs,
                                    a.adjudicator, a.adjudicator2, classify_now=not a.no_grade))
                if a.no_grade:
                    row = (ungraded(row) if row.get("class") != "error" else
                           {k: v for k, v in row.items() if k not in ("_reply", "_passed")})
                row.update(use=item["use"], item_hash=item_hash(item), **prov)
                if a.repeat:
                    row["repeat"] = a.repeat
                f.write(json.dumps(row) + "\n")
                f.flush()
                print(f"{row['item']} run{k}: {row.get('verdict', '')} {row['class']} "
                      f"({row.get('seconds')}s)", flush=True)
    if a.no_grade:
        print(f"\nungraded: grade with `bench.py regrade {out} --grader G [--grader-backend B]`")
    else:
        report([json.loads(l) for l in (out / "results.jsonl").read_text().splitlines() if l])
    print(f"\nresults: {out / 'results.jsonl'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
