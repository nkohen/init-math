"""init-math overlay schema extension for init-project's renderer/answers.py."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from pathlib import Path

from base.renderer.answers import (
    ANTIGRAVITY_TIERS,
    COMMON_SIGNATURES,
    DEFAULT_TIERS,
    HARNESSES,
    AnswersError,
    _check_keys,
    _req,
)

DEFAULT_REVIEW_LIMIT = 4
from base.renderer.stamp import content_hash as base_content_hash
from base.renderer.stamp import is_junk, plugin_version

RESEARCH_KINDS = ("theory", "experiment", "formalization")
PROOF_ASSISTANTS = ("lean", "none")

TOOL_SIGNATURES = {
    "gp": [{"label": "gp-error", "regex": r"(?m)^\s*\*\*\*\s"}],
    "magma": [{"label": "magma-error", "regex": r"\b(Runtime|User|Internal) error\b"}],
    "gap": [{"label": "gap-error", "regex": r"(?m)^Error, "}],
    "M2": [{"label": "m2-error", "regex": r"\berror:"}],
}

DEFAULT_LIMITS = {
    "smoke": {"time_s": 120, "mem_mb": 2000},
    "full": {"time_s": 7200, "mem_mb": 8000},
    "deep": {"time_s": 43200, "mem_mb": 16000},
}

REQUIRED_KEYS = (
    "project.name",
    "project.owner",
    "project.field",
    "project.research_kinds",
    "harness",
    "stack.proof_assistant",
)

OVERLAY_KEYS = frozenset({
    "seeds", "field_profile", "questions", "arguments", "experiments", "exposition", "cache",
})
OVERLAY_NESTED_KEYS = {
    "project": {"field", "subarea", "research_kinds"},
    "stack": {
        "proof_assistant", "research_commands", "driver",
        "computer_algebra", "hygiene_rules", "lake_path", "version_cmds",
    },
}
DEFAULT_MODULES = {
    k: False for k in (
        "core", "questions", "conjectures", "known_results", "literature",
        "gates", "readers", "scans", "commit_gate", "firsthand", "experiments",
        "cache", "lean", "tiers", "stopping", "launch", "guard", "reflect",
        "retro", "program_review", "daemon", "usage", "attempts",
    )
}

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_QID_RE = re.compile(r"^Q\d{3}$")
_CID_RE = re.compile(r"^C\d{3}$")
_MOVE_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DEFAULT_LABELS = ("heuristic", "moral", "conditional", "model-only", "analogy")
CAS_NAMES = {
    "pari", "gp", "magma", "gap", "macaulay2", "sage", "sagemath", "maple",
    "mathematica", "wolfram", "singular", "maxima",
}
PROBLEM_RELATIONS = ("same problem", "special case", "more general", "different problem")
EXAMPLE_KINDS = ("simplest", "structured", "breakers", "outside")
BUILTIN_MOVES = (
    "toy-model", "specialize-generalize", "assume-missing-lemma", "what-if-not",
    "decoy-object", "port-special-case-proof", "impossibility-as-assumptions",
    "repair-by-removing-hypothesis", "impose-equality-in-bound",
    "change-representation", "enumerate-shapes-from-necessary-conditions",
)

DRIVER_EXT = {
    "python": "py", "python3": "py", "pypy": "py", "pypy3": "py", "uv": "py",
    "sage": "sage", "gp": "gp", "magma": "m", "julia": "jl", "rscript": "R", "m2": "m2",
    "gap": "g", "maple": "mpl", "wolframscript": "wl", "math": "wl", "matlab": "m",
    "octave": "m", "node": "js", "sh": "sh", "bash": "sh", "zsh": "sh", "maxima": "mac",
}
_WRAPPERS = {"env", "nice", "nohup", "time", "exec", "command"}
_SLUG_WORDS = {
    "<=": "le", ">=": "ge", "!=": "ne", "≤": "le", "⩽": "le", "≥": "ge", "⩾": "ge",
    "≠": "ne", "<": "lt", ">": "gt",
}
_SLUG_SIGN = re.compile("|".join(map(re.escape, _SLUG_WORDS)))

_SEEDS_KEYS = frozenset({
    "questions", "conjectures", "sources", "active_question", "moves", "problem_names", "known_results",
})
_KNOWN_RESULT_KEYS = frozenset({"id", "slug", "object", "title", "statement", "source", "scope", "note"})
_QUESTION_KEYS = frozenset({
    "id", "slug", "sentence", "answer_shapes", "why", "examples", "active",
})
_SHAPE_DICT_KEYS = frozenset({"n", "text"})
_CONJECTURE_KEYS = frozenset({"id", "slug", "statement", "questions", "tie", "family"})
_SOURCE_KEYS = frozenset({"cite", "locator", "slug", "why"})
_MOVE_KEYS = frozenset({"id", "says", "when", "example", "construction"})
_PROBLEM_NAME_KEYS = frozenset({"name", "relation", "note"})
_ARGUMENTS_KEYS = frozenset({"labels"})
_EXPERIMENTS_KEYS = frozenset({"limits"})
_EXPOSITION_KEYS = frozenset({"prior_work", "model_text"})

_WEAK_TIE = re.compile(r"whatever|tbd|todo|recommend|n/?a\b", re.I)
_SHAPE_REF = re.compile(r"\bA(\d+)\b")
_SHAPE_LETTER = re.compile(r"\bshapes?\s*\(?([a-z]|[ivx]{1,4})\)", re.I)

_SCRIPTS_DIR = Path(__file__).resolve().parent
_INIT_MATH_ROOT = _SCRIPTS_DIR.parents[2]


def names_cas(tools: list) -> bool:
    return any(w in CAS_NAMES for t in tools for w in re.split(r"[^a-z0-9]+", str(t).lower()))


def default_signatures(research_commands: list[str]) -> list[dict]:
    sigs = list(COMMON_SIGNATURES)
    for cmd in research_commands:
        for sig in TOOL_SIGNATURES.get(cmd.rsplit("/", 1)[-1], []):
            if sig not in sigs:
                sigs.append(sig)
    return [dict(x) for x in sigs]


def default_driver(run_cmd: str) -> str:
    for tok in run_cmd.split():
        if tok in _WRAPPERS or "=" in tok or tok.startswith("-"):
            continue
        name = tok.rsplit("/", 1)[-1].lower()
        name = re.sub(r"[\d.]+$", "", name) if name.startswith("python") else name
        return f"driver.{DRIVER_EXT.get(name, 'py')}"
    return "driver.py"


def slugify(s: str) -> str:
    s = _SLUG_SIGN.sub(lambda m: f" {_SLUG_WORDS[m.group()]} ", s)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s or "project"


def _snip(text, n: int = 50) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _label(path: str, xid: str, text) -> str:
    return f'{path} ({xid} "{_snip(text)}")' if text else f"{path} ({xid})"


def migrate_legacy(raw: dict) -> dict:
    """Derive base-required `project.summary` from math fields when absent."""
    if not isinstance(raw, dict):
        return raw
    p = raw.get("project")
    if isinstance(p, dict) and not p.get("summary"):
        field = str(p.get("field") or "").strip()
        sub = str(p.get("subarea") or "").strip()
        kinds = p.get("research_kinds") or []
        parts = [x for x in (field, sub) if x]
        summary = " — ".join(parts) if parts else str(p.get("name") or "math research")
        if isinstance(kinds, list) and kinds:
            summary += f" ({', '.join(str(k) for k in kinds)})"
        p["summary"] = summary
    return raw


def validate_overlay(
    a: dict,
    out: dict,
    *,
    strict: bool = True,
    unknown_warnings: list[str] | None = None,
) -> dict:
    p = a["project"]
    kinds = _req(p, "research_kinds", list, "project")
    bad = [k for k in kinds if k not in RESEARCH_KINDS]
    if bad or not kinds:
        raise AnswersError(f"project.research_kinds must be a non-empty subset of {RESEARCH_KINDS}")
    # Match init-math's sign-aware slugify when no explicit slug was supplied.
    if not p.get("slug"):
        slug = slugify(out["project"]["name"])
        if not _SLUG_RE.match(slug):
            raise AnswersError(f"project.slug '{slug}' must match {_SLUG_RE.pattern}")
        out["project"]["slug"] = slug
    out["project"] = {
        "name": out["project"]["name"],
        "slug": out["project"]["slug"],
        "owner": out["project"]["owner"],
        "summary": out["project"]["summary"],
        "kind": out["project"]["kind"],
        "field": _req(p, "field", str, "project").strip(),
        "subarea": str(p.get("subarea", "")).strip(),
        "research_kinds": [k for k in RESEARCH_KINDS if k in kinds],
        "init_date": out["project"]["init_date"],
    }

    s = a.get("stack") or {}
    pa = s.get("proof_assistant", "none")
    if pa not in PROOF_ASSISTANTS:
        raise AnswersError(f"stack.proof_assistant must be one of {PROOF_ASSISTANTS}")
    research_commands = [str(c) for c in s.get("research_commands") or []]
    sigs = out["stack"]["failure_signatures"]
    if s.get("failure_signatures") is None:
        sigs = default_signatures(research_commands) if research_commands else []
    run_cmd = str(s.get("run_cmd", ""))
    driver = str(s.get("driver") or "") or default_driver(run_cmd)
    if "/" in driver or not driver.strip():
        raise AnswersError(f"stack.driver must be a bare file name, got {driver!r}")
    cas = s.get("computer_algebra", names_cas(s.get("tools") or []))
    if not isinstance(cas, bool):
        raise AnswersError("stack.computer_algebra must be true or false")
    version_cmds = s.get("version_cmds") or []
    if not isinstance(version_cmds, list) or not all(isinstance(x, str) and x.strip() for x in version_cmds):
        raise AnswersError("stack.version_cmds must be a list of non-empty command strings")
    out["stack"] = {
        "computer_algebra": cas,
        "tools": [str(t) for t in s.get("tools") or []],
        "run_cmd": run_cmd,
        "check_cmd": str(s.get("check_cmd") or ""),
        "watched_commands": [str(c) for c in s.get("watched_commands") or []],
        "expected_lines": list(out["stack"].get("expected_lines") or []),
        "driver": driver,
        "research_commands": research_commands,
        "failure_signatures": sigs,
        "hygiene_rules": [str(r) for r in s.get("hygiene_rules") or []],
        "proof_assistant": pa,
        "lake_path": str(s.get("lake_path", "")),
        "version_cmds": [x.strip() for x in version_cmds],
    }

    cache = a.get("cache") or {}
    if not isinstance(cache, dict):
        raise AnswersError("cache must be an object with optional key key_columns")
    _check_keys(cache, {"key_columns"}, "cache", strict, unknown_warnings)
    key_cols = cache.get("key_columns")
    if key_cols is None:
        key_cols = ["object"]
    if (not isinstance(key_cols, list) or not key_cols
            or not all(isinstance(x, str) and x.strip() for x in key_cols)):
        raise AnswersError("cache.key_columns must be a non-empty list of non-empty strings")

    seeds = a.get("seeds") or {}
    if not isinstance(seeds, dict):
        raise AnswersError("seeds must be an object")
    _check_keys(seeds, _SEEDS_KEYS, "seeds", strict, unknown_warnings)

    def seed_slug(given, text: str, where: str, seen: set) -> str:
        if given:
            if not _SLUG_RE.match(str(given)):
                raise AnswersError(f"{where}: slug '{given}' must match {_SLUG_RE.pattern}")
            if given in seen:
                raise AnswersError(f"{where}: slug '{given}' is used twice")
            seen.add(given)
            return given
        base = slugify(text)[:40].strip("-") or "untitled"
        slug, n = base, 2
        while slug in seen:
            slug, n = f"{base}-{n}", n + 1
        seen.add(slug)
        return slug

    def unique_id(xid: str, seen: set) -> None:
        if xid in seen:
            raise AnswersError(f"id '{xid}' is used twice")
        seen.add(xid)

    qs = []
    q_slugs: set = set()
    q_ids: set = set()
    for i, q in enumerate(seeds.get("questions") or []):
        if not isinstance(q, dict):
            raise AnswersError(f"seeds.questions[{i}] must be an object")
        _check_keys(q, _QUESTION_KEYS, f"seeds.questions[{i}]", strict, unknown_warnings)
        qid = q.get("id") or f"Q{i + 1:03d}"
        where = _label(f"seeds.questions[{i}]", qid, q.get("sentence"))
        if not _QID_RE.match(qid):
            raise AnswersError(f"{where}: question id '{qid}' must look like Q001")
        unique_id(qid, q_ids)
        if not q.get("sentence"):
            raise AnswersError(f"{where}: 'sentence' is required")
        answers = []
        for j, a_ in enumerate(q.get("answer_shapes") or []):
            if isinstance(a_, dict):
                _check_keys(a_, _SHAPE_DICT_KEYS,
                            f"{where}.answer_shapes[{j}]", strict, unknown_warnings)
                answers.append(a_.get("text", ""))
            else:
                answers.append(a_)
        answers = [a_ for a_ in answers if str(a_).strip()]
        if not answers:
            raise AnswersError(
                f"{where}: at least one non-empty answer shape is required "
                "(answer_shapes: concrete forms the answer could take, e.g. "
                '["a finite list of exceptions", "no: an explicit counterexample"])'
            )
        exs = q.get("examples") or {}
        if not isinstance(exs, dict) or set(exs) - set(EXAMPLE_KINDS):
            raise AnswersError(f"{where}: 'examples' is an object with keys {list(EXAMPLE_KINDS)}")
        qs.append({
            "id": qid,
            "slug": seed_slug(q.get("slug"), q["sentence"], qid, q_slugs),
            "sentence": q["sentence"].strip(),
            "answer_shapes": [{"n": j + 1, "text": t} for j, t in enumerate(answers)],
            "why": str(q.get("why", "")).strip(),
            "examples": {k: str(exs.get(k) or "").strip() for k in EXAMPLE_KINDS},
        })
    qids = {q["id"] for q in qs}
    cs = []
    c_slugs: set = set()
    c_ids: set = set()
    for i, c in enumerate(seeds.get("conjectures") or []):
        if not isinstance(c, dict):
            raise AnswersError(f"seeds.conjectures[{i}] must be an object")
        _check_keys(c, _CONJECTURE_KEYS, f"seeds.conjectures[{i}]", strict, unknown_warnings)
        cid = c.get("id") or f"C{i + 1:03d}"
        where = _label(f"seeds.conjectures[{i}]", cid, c.get("statement"))
        if not _CID_RE.match(cid):
            raise AnswersError(f"{where}: conjecture id '{cid}' must look like C001")
        unique_id(cid, c_ids)
        if not c.get("statement"):
            raise AnswersError(f"{where}: 'statement' is required")
        cq = c.get("questions") or []
        if not cq:
            raise AnswersError(
                f"{where}: name the question(s) it bears on (key 'questions'); "
                "if none fits, that is a missing research question to add first"
            )
        missing = [q for q in cq if q not in qids]
        if missing:
            raise AnswersError(
                f"{where}: unknown question ids {missing} in 'questions' (known: {sorted(qids)})"
            )
        cs.append({
            "id": cid,
            "slug": seed_slug(c.get("slug"), c["statement"], cid, c_slugs),
            "statement": c["statement"].strip(),
            "questions": cq,
            "tie": str(c.get("tie", "")).strip(),
            "family": str(c.get("family", "")).strip(),
        })
    srcs = []
    s_slugs: set = set()
    for i, src in enumerate(seeds.get("sources") or []):
        if not isinstance(src, dict):
            raise AnswersError(f"seeds.sources[{i}] must be an object")
        _check_keys(src, _SOURCE_KEYS, f"seeds.sources[{i}]", strict, unknown_warnings)
        if not src.get("cite"):
            raise AnswersError(f"seeds.sources[{i}]: 'cite' is required")
        srcs.append({
            "cite": src["cite"].strip(),
            "locator": str(src.get("locator", "")).strip(),
            "slug": seed_slug(src.get("slug"), src["cite"], f"seeds.sources[{i}]", s_slugs),
            "why": str(src.get("why", "")).strip(),
        })
    aq = "" if seeds.get("active_question") is None else seeds["active_question"]
    if not isinstance(aq, str):
        raise AnswersError('seeds.active_question must be a question id such as "Q001", or empty')
    aq = aq.strip()
    if aq and aq not in qids:
        raise AnswersError(
            f"seeds.active_question: '{aq}' is not a seeded question (known: {sorted(qids)})"
        )
    for q in qs:
        q["active"] = q["id"] == aq
    moves = []
    m_ids: set = set()
    for i, mv in enumerate(seeds.get("moves") or []):
        if not isinstance(mv, dict):
            raise AnswersError(f"seeds.moves[{i}]: an object with id, says, when, example")
        _check_keys(mv, _MOVE_KEYS, f"seeds.moves[{i}]", strict, unknown_warnings)
        mid = str(mv.get("id", "")).strip()
        if not _MOVE_RE.match(mid):
            raise AnswersError(f"seeds.moves[{i}]: id '{mid}' must be lowercase words joined by dashes")
        if mid in BUILTIN_MOVES:
            raise AnswersError(f"seeds.moves[{i}]: '{mid}' is already a built-in move")
        unique_id(mid, m_ids)
        says = str(mv.get("says", "")).strip()
        if not says:
            raise AnswersError(f"seeds.moves[{i}] ({mid}): 'says' (the move in one line) is required")
        moves.append({
            "id": mid, "says": says, "when": str(mv.get("when", "")).strip(),
            "example": str(mv.get("example", "")).strip(),
            "construction": mv.get("construction") is True,
        })
    pnames = []
    given_names = seeds.get("problem_names") or []
    if not isinstance(given_names, list):
        raise AnswersError("seeds.problem_names must be a list of {name, relation, note}")
    for i, pn in enumerate(given_names):
        if not isinstance(pn, dict):
            raise AnswersError(f"seeds.problem_names[{i}]: an object with name, relation, note")
        _check_keys(pn, _PROBLEM_NAME_KEYS, f"seeds.problem_names[{i}]", strict, unknown_warnings)
        nm = " ".join(str(pn.get("name", "")).split())
        rel = " ".join(str(pn.get("relation", "")).split()).lower()
        note = " ".join(str(pn.get("note", "")).split())
        if not nm:
            raise AnswersError(f"seeds.problem_names[{i}]: 'name' is required")
        if rel not in PROBLEM_RELATIONS:
            raise AnswersError(
                f"seeds.problem_names[{i}] ({nm}): 'relation' must be one of {list(PROBLEM_RELATIONS)}"
            )
        if "|" in nm + note:
            raise AnswersError(f"seeds.problem_names[{i}] ({nm}): no '|' (it becomes a table row)")
        pnames.append({"name": nm, "relation": rel, "note": note})
    krs = []
    kr_slugs: set = set()
    kr_ids: set = set()
    raw_krs = seeds.get("known_results") or []
    if not isinstance(raw_krs, list):
        raise AnswersError("seeds.known_results must be a list of objects")
    for i, kr in enumerate(raw_krs):
        if not isinstance(kr, dict):
            raise AnswersError(f"seeds.known_results[{i}]: expected an object")
        _check_keys(kr, _KNOWN_RESULT_KEYS, f"seeds.known_results[{i}]", strict, unknown_warnings)
        kid = str(kr.get("id") or f"K{i + 1:03d}").strip()
        if not re.match(r"^K\d{3,}$", kid):
            raise AnswersError(f"seeds.known_results[{i}]: id '{kid}' must look like K001")
        unique_id(kid, kr_ids)
        obj = " ".join(str(kr.get("object") or kr.get("title") or "").split())
        stmt = " ".join(str(kr.get("statement") or kr.get("title") or "").split())
        if not (obj or stmt):
            raise AnswersError(
                f"seeds.known_results[{i}] ({kid}): 'object', 'title', or 'statement' is required"
            )
        obj = obj or stmt
        stmt = stmt or obj
        krs.append({
            "id": kid,
            "slug": seed_slug(kr.get("slug"), obj, f"seeds.known_results[{i}] ({kid})", kr_slugs),
            "object": obj,
            "statement": stmt,
            "source": " ".join(str(kr.get("source") or "").split()),
            "scope": " ".join(str(kr.get("scope") or "").split()),
            "note": " ".join(str(kr.get("note") or "").split()),
        })

    fp = a.get("field_profile") or {}
    if not isinstance(fp, dict) or set(fp) - {"small_cases_informative", "construction"}:
        raise AnswersError("field_profile is an object with keys small_cases_informative, construction")
    for k in fp:
        if not isinstance(fp[k], bool):
            raise AnswersError(f"field_profile.{k} must be true or false")

    qset = a.get("questions") or {}
    if not isinstance(qset, dict) or set(qset) - {"satellites", "satellites_max"}:
        raise AnswersError("questions is an object with keys satellites, satellites_max")
    sat = qset.get("satellites", True)
    cap = qset.get("satellites_max", 0)
    if not isinstance(sat, bool):
        raise AnswersError("questions.satellites must be true or false")
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
        raise AnswersError("questions.satellites_max must be a whole number, 0 for no limit")

    arg = a.get("arguments") or {}
    if not isinstance(arg, dict):
        raise AnswersError("arguments must be an object")
    _check_keys(arg, _ARGUMENTS_KEYS, "arguments", strict, unknown_warnings)
    extra = arg.get("labels") or []
    if not isinstance(extra, list) or not all(
        isinstance(x, str) and _MOVE_RE.match(x.strip().lower()) for x in extra
    ):
        raise AnswersError(
            'arguments.labels is a list of lowercase words (dashes allowed), e.g. ["numerical"]'
        )
    labels = list(DEFAULT_LABELS) + [
        x.strip().lower() for x in extra if x.strip().lower() not in DEFAULT_LABELS
    ]

    ex = {} if a.get("experiments") is None else a["experiments"]
    if not isinstance(ex, dict):
        raise AnswersError("experiments must be an object")
    _check_keys(ex, _EXPERIMENTS_KEYS, "experiments", strict, unknown_warnings)
    given = {} if ex.get("limits") is None else ex["limits"]
    if not isinstance(given, dict):
        raise AnswersError("experiments.limits must be an object keyed by smoke, full, deep")
    unknown = sorted(set(given) - set(DEFAULT_LIMITS))
    if unknown:
        raise AnswersError(
            f"experiments.limits: unknown tier(s) {unknown}; use {list(DEFAULT_LIMITS)}"
        )
    limits = {}
    for tier, dflt in DEFAULT_LIMITS.items():
        t = {} if given.get(tier) is None else given[tier]
        if not isinstance(t, dict):
            raise AnswersError(f"experiments.limits.{tier} must be an object with time_s and mem_mb")
        bad_k = sorted(set(t) - set(dflt))
        if bad_k:
            raise AnswersError(f"experiments.limits.{tier}: unknown key(s) {bad_k}; use time_s, mem_mb")
        limits[tier] = {}
        for k, d in dflt.items():
            v = t.get(k, d)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                raise AnswersError(
                    f"experiments.limits.{tier}.{k} must be a positive number "
                    f"(seconds for time_s, megabytes for mem_mb), got {v!r}"
                )
            limits[tier][k] = int(v) if float(v).is_integer() else v

    xp = {} if a.get("exposition") is None else a["exposition"]
    if not isinstance(xp, dict):
        raise AnswersError("exposition must be an object")
    _check_keys(xp, _EXPOSITION_KEYS, "exposition", strict, unknown_warnings)
    pw = [] if xp.get("prior_work") is None else xp["prior_work"]
    if not isinstance(pw, list) or not all(isinstance(x, str) for x in pw):
        raise AnswersError("exposition.prior_work must be a list of strings (one per paper)")
    mt = "" if xp.get("model_text") is None else xp["model_text"]
    if not isinstance(mt, str):
        raise AnswersError("exposition.model_text must be a string (one paper, thesis or book)")

    # Remove base-only empty defaults from normalized math answers so templates & stored JSON match init-math.
    for base_only in ("design_docs", "assumptions", "goals", "overlay"):
        if base_only not in a:
            out.pop(base_only, None)
    # Keep empty lists for base renderer.render_project lookups.
    out.setdefault("design_docs", [])
    out.setdefault("assumptions", [])
    out.setdefault("goals", [])

    return {
        "cache": {"key_columns": [x.strip() for x in key_cols]},
        "seeds": {
            "questions": qs, "conjectures": cs, "sources": srcs,
            "active_question": aq, "moves": moves, "problem_names": pnames,
            "known_results": krs,
        },
        "field_profile": {
            "small_cases_informative": fp.get("small_cases_informative", True),
            "construction": fp.get("construction", False),
        },
        "questions": {"satellites": sat, "satellites_max": cap},
        "arguments": {"labels": labels},
        "experiments": {"limits": limits},
        "exposition": {
            "prior_work": [" ".join(x.split()) for x in pw if x.strip()],
            "model_text": " ".join(mt.split()),
        },
    }


def tie_label_problem(tie: str, shape_counts: dict[str, int]) -> str:
    m = _SHAPE_LETTER.search(tie)
    if m:
        return (
            f"names an answer shape as ({m.group(1)}); cite it as A<n>, the number the "
            "question file gives it"
        )
    top = max(shape_counts.values(), default=0)
    bad = sorted({int(n) for n in _SHAPE_REF.findall(tie)} - set(range(1, top + 1)))
    if bad and shape_counts:
        have = ", ".join(f"{q} has A1-A{k}" for q, k in shape_counts.items())
        return f"cites {', '.join(f'A{n}' for n in bad)}, which no linked question has ({have})"
    return ""


def warnings_overlay(ans: dict, base: Path | None = None) -> list[str]:
    w: list[str] = []
    for i, c in enumerate(ans["seeds"]["conjectures"]):
        tie = c["tie"]
        if len(tie.split()) < 5 or _WEAK_TIE.search(tie):
            w.append(
                _label(f"seeds.conjectures[{i}]", c["id"], c["statement"])
                + f': tie "{_snip(tie, 60)}" looks like a placeholder; a tie states what a '
                "verdict would change in the question's answer. Draft one from the question's "
                "answer shape and confirm it with the owner"
            )
        counts = {
            q["id"]: len(q["answer_shapes"])
            for q in ans["seeds"]["questions"]
            if q["id"] in c["questions"]
        }
        why = tie_label_problem(tie, counts)
        if why:
            w.append(_label(f"seeds.conjectures[{i}]", c["id"], c["statement"]) + f": tie {why}")
    lp = ans["stack"]["lake_path"]
    if lp:
        d = Path(lp).expanduser()
        if not d.is_absolute():
            if base is None:
                w.append(
                    f"stack.lake_path: {lp} is relative, so it resolves against the new "
                    "project root and cannot be checked yet; prefer an absolute path"
                )
                return w
            d = base / d
            note = " (relative paths resolve against the new project root; prefer an absolute path)"
        else:
            note = ""
        if not d.is_dir():
            w.append(f"stack.lake_path: {d} is not a directory{note}")
        else:
            if not ((d / "lakefile.lean").exists() or (d / "lakefile.toml").exists()):
                w.append(f"stack.lake_path: {d} has no lakefile.lean or lakefile.toml{note}")
            if not (d / "lean-toolchain").exists():
                w.append(f"stack.lake_path: {d} has no lean-toolchain file{note}")
    return w


def stored_overlay(given: dict, ans: dict, out: dict) -> dict:
    s = given.get("stack") or {}
    if not s.get("driver"):
        out["stack"].pop("driver", None)
    if s.get("failure_signatures") is None:
        out["stack"].pop("failure_signatures", None)
    for key in ("field_profile", "questions", "arguments", "review"):
        if not given.get(key):
            out.pop(key, None)
    for key in ("design_docs", "assumptions", "goals", "overlay"):
        if key not in given:
            out.pop(key, None)
    gp = given.get("project") or {}
    for pkey in ("summary", "kind"):
        if pkey not in gp:
            out["project"].pop(pkey, None)
    for skey in ("check_cmd", "watched_commands", "expected_lines"):
        if skey not in s:
            out["stack"].pop(skey, None)
    lim = (given.get("experiments") or {}).get("limits") or {}
    out["experiments"]["limits"] = {
        t: {k: out["experiments"]["limits"][t][k] for k in lim[t]}
        for t in out["experiments"]["limits"]
        if isinstance(lim.get(t), dict) and lim[t]
    }
    return out


def context_overlay(ans: dict, mods, on: dict[str, bool], adapters, ctx: dict) -> None:
    kinds = ans["project"]["research_kinds"]
    ctx["has"].update({
        "computation": "experiment" in kinds,
        "formalization": "formalization" in kinds,
        "lean": ans["stack"]["proof_assistant"] == "lean",
        "failure_signatures": bool(ans["stack"]["failure_signatures"]),
        "example_driver": ans["stack"]["driver"] == "driver.py",
    })
    ctx["module_list"] = [
        {
            "id": m.id, "number": m.number, "title": m.title, "group": m.group,
            "summary": m.summary, "core": m.core,
        }
        for m in sorted(mods, key=lambda m: m.order) if on[m.id]
    ]


def composite_content_hash(templates: Path | None = None, scripts: Path | None = None) -> str:
    """Deterministic SHA-256 combining base/ engine+templates and init-math overlay."""
    import hashlib
    scripts = Path(scripts) if scripts else _SCRIPTS_DIR
    templates = Path(templates) if templates else scripts / "templates"
    h = hashlib.sha256()
    bh = base_content_hash().encode("ascii")
    h.update(b"base" + len(bh).to_bytes(8, "big") + bh)
    entries: dict[str, Path] = {}
    for top in ("overlay.toml", "schema.py"):
        fp = scripts / top
        if fp.is_file() and not is_junk(fp.relative_to(scripts)):
            entries[top] = fp
    for p in scripts.rglob("*.py"):
        rel = p.relative_to(scripts)
        if not p.is_file() or rel.parts[0] in ("templates", "base") or is_junk(rel):
            continue
        entries[rel.as_posix()] = p
    for p in templates.rglob("*"):
        rel = p.relative_to(templates)
        if p.is_file() and not is_junk(rel):
            entries["templates/" + rel.as_posix()] = p
    for rel_s, p in sorted(entries.items()):
        name, data = rel_s.encode("utf-8"), p.read_bytes()
        h.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    return h.hexdigest()


def report_overlay(report: dict, ans: dict, mods, on: dict[str, bool], templates: Path, ov_meta) -> None:
    ov_tpl = ov_meta.templates_dir if ov_meta else None
    report["init_math"] = {
        "version": plugin_version(_INIT_MATH_ROOT),
        "content_hash": "sha256:" + composite_content_hash(templates=ov_tpl),
    }
    # Match init-math's pre-rebase module ordering and hide suppressed base-only modules.
    suppressed = {s for s in (ov_meta.suppress if ov_meta else ()) if "/" not in s and "." not in s}
    active = sorted((m for m in mods if on[m.id] and m.id not in suppressed), key=lambda m: m.order)
    report["modules_on"] = [m.id for m in active]
    report["modules_off"] = sorted(m.id for m in mods if not on[m.id] and m.id not in suppressed)
