"""The domain-neutral answers contract between the interview skill and the renderer.

Hand-written validation (stdlib only, no JSON Schema). Supports overlay schema extensions
via `<overlay>/schema.py` (see docs/OVERLAYS.md).
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from .overlay import load_overlay_schema

HARNESSES = ("claude", "codex", "antigravity")
ANTIGRAVITY_TIERS = ("inherit", "pro", "flash", "flash_lite")

DEFAULT_TIERS = {
    "claude": {"strong": "opus", "worker": "sonnet"},
    "codex": {"strong": "gpt-6-astra", "worker": "gpt-6-luna"},
    "antigravity": {"strong": "inherit", "worker": "flash"},
}

COMMON_SIGNATURES = [
    {"label": "out-of-memory", "regex": r"(?i)\bout of memory\b|MemoryError|std::bad_alloc"},
    {"label": "stack-overflow", "regex": r"(?i)\bstack overflow\b|RecursionError"},
]

DEFAULT_REVIEW_LIMIT = 3

REQUIRED_KEYS = (
    "project.name",
    "project.owner",
    "project.summary",
    "harness",
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

_TOP_KEYS = frozenset({
    "project", "harness", "harnesses", "tiers", "tiers_by_harness", "codex",
    "stack", "modules", "design_docs", "assumptions", "goals", "review", "overlay",
})
_PROJECT_KEYS = frozenset({"name", "owner", "summary", "slug", "kind", "init_date"})
_TIER_KEYS = frozenset({"strong", "worker"})
_CODEX_KEYS = frozenset({"git_commits", "network"})
_STACK_KEYS = frozenset({
    "tools", "run_cmd", "check_cmd", "watched_commands",
    "failure_signatures", "expected_lines",
})
_SIG_KEYS = frozenset({"label", "regex"})
_MODULES_KEYS = frozenset({"disable", "enable", "preset"})
_DESIGN_DOC_KEYS = frozenset({"path", "label"})
_ASSUMPTION_KEYS = frozenset({"assumption", "falsifier"})
_REVIEW_KEYS = frozenset({"limit"})


class AnswersError(ValueError):
    pass


def _req(d: dict, key: str, typ, where: str):
    if key not in d:
        raise AnswersError(f"{where}.{key} is required")
    if not isinstance(d[key], typ):
        raise AnswersError(f"{where}.{key} must be {typ}")
    return d[key]


def slugify(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s or "project"


def _check_keys(
    obj: dict,
    allowed: frozenset[str] | set[str],
    where: str,
    strict: bool,
    warnings_out: list[str] | None,
) -> None:
    extra = sorted(set(obj) - allowed)
    if not extra:
        return
    msg = f"{where}: unknown key(s) {extra}"
    if strict:
        raise AnswersError(msg)
    if warnings_out is not None:
        warnings_out.append(msg)


def _overlay_top_keys(overlay_schema) -> frozenset[str]:
    if overlay_schema is None:
        return frozenset()
    for attr in ("OVERLAY_KEYS", "ALLOWED_TOP_KEYS"):
        keys = getattr(overlay_schema, attr, None)
        if keys:
            return frozenset(keys)
    return frozenset()


def _overlay_nested_keys(overlay_schema, section: str) -> frozenset[str]:
    if overlay_schema is None:
        return frozenset()
    mapping = getattr(overlay_schema, "OVERLAY_NESTED_KEYS", None)
    if isinstance(mapping, dict) and mapping.get(section):
        return frozenset(mapping[section])
    return frozenset()


def validate(
    a: dict,
    *,
    strict: bool = True,
    unknown_warnings: list[str] | None = None,
    overlay_dir: Path | str | None = None,
) -> dict:
    """Validate and normalize answers; never truncates `project.summary`."""
    if not isinstance(a, dict):
        raise AnswersError("answers must be a JSON object")

    ov_schema = load_overlay_schema(overlay_dir)
    if ov_schema is not None and hasattr(ov_schema, "migrate_legacy"):
        a = ov_schema.migrate_legacy(json.loads(json.dumps(a)))
    _check_keys(a, _TOP_KEYS | _overlay_top_keys(ov_schema), "answers", strict, unknown_warnings)
    out: dict = {}

    p = _req(a, "project", dict, "answers")
    _check_keys(p, _PROJECT_KEYS | _overlay_nested_keys(ov_schema, "project"),
                "project", strict, unknown_warnings)
    name = _req(p, "name", str, "project").strip()
    if not name:
        raise AnswersError("project.name is empty")
    owner = _req(p, "owner", str, "project").strip()
    if not owner:
        raise AnswersError("project.owner is empty")
    summary = _req(p, "summary", str, "project").strip()
    if not summary:
        raise AnswersError("project.summary is empty")
    slug = p.get("slug") or slugify(name)
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise AnswersError(f"project.slug '{slug}' must match {_SLUG_RE.pattern}")
    kind = str(p.get("kind", "general")).strip() or "general"
    out["project"] = {
        "name": name,
        "slug": slug,
        "owner": owner,
        "summary": summary,
        "kind": kind,
        "init_date": str(p.get("init_date", "")),
    }

    has_h = "harness" in a and a["harness"] is not None
    has_hs = "harnesses" in a and a["harnesses"] is not None
    if not has_h and not has_hs:
        _req(a, "harness", str, "answers")
    if has_hs:
        raw_hs = _req(a, "harnesses", list, "answers")
        if not raw_hs or not all(isinstance(x, str) for x in raw_hs):
            raise AnswersError(f"harnesses must be a non-empty subset of {HARNESSES}")
        harnesses: list[str] = []
        for x in raw_hs:
            if x not in HARNESSES:
                raise AnswersError(f"harnesses must be a non-empty subset of {HARNESSES}, got {x!r}")
            if x not in harnesses:
                harnesses.append(x)
        if has_h:
            h = _req(a, "harness", str, "answers")
            if h not in HARNESSES:
                raise AnswersError(f"harness must be one of {HARNESSES}")
            if h != harnesses[0]:
                raise AnswersError(f"harness {h!r} must match harnesses[0] {harnesses[0]!r}")
    else:
        h = _req(a, "harness", str, "answers")
        if h not in HARNESSES:
            raise AnswersError(f"harness must be one of {HARNESSES}")
        harnesses = [h]
    out["harness"] = harnesses[0]
    out["harnesses"] = harnesses

    raw_tiers = a.get("tiers") or {}
    if not isinstance(raw_tiers, dict):
        raise AnswersError("tiers must be an object")
    _check_keys(raw_tiers, _TIER_KEYS | set(HARNESSES), "tiers", strict, unknown_warnings)
    for k in raw_tiers:
        if k in HARNESSES and raw_tiers[k] is not None:
            if not isinstance(raw_tiers[k], dict):
                raise AnswersError(f"tiers.{k} must be an object")
            _check_keys(raw_tiers[k], _TIER_KEYS, f"tiers.{k}", strict, unknown_warnings)
    raw_tbh = a.get("tiers_by_harness") or {}
    if not isinstance(raw_tbh, dict):
        raise AnswersError("tiers_by_harness must be an object")
    for k in raw_tbh:
        if k not in HARNESSES:
            raise AnswersError(f"tiers_by_harness: unknown harness {k!r}")
        if raw_tbh[k] is not None:
            if not isinstance(raw_tbh[k], dict):
                raise AnswersError(f"tiers_by_harness.{k} must be an object")
            _check_keys(raw_tbh[k], _TIER_KEYS, f"tiers_by_harness.{k}", strict, unknown_warnings)
    per_harness_tiers = bool(raw_tbh) or any(k in HARNESSES for k in raw_tiers)
    tiers_by_harness: dict[str, dict[str, str]] = {}
    for idx, h in enumerate(harnesses):
        t = dict(DEFAULT_TIERS[h])
        if per_harness_tiers:
            ht = raw_tbh.get(h) if h in raw_tbh else raw_tiers.get(h)
            if ht is not None and not isinstance(ht, dict):
                raise AnswersError(f"tiers.{h} must be an object")
            if ht:
                t.update({k: v for k, v in ht.items() if k in ("strong", "worker") and v})
            elif idx == 0 and not any(k in HARNESSES for k in raw_tiers):
                t.update({k: v for k, v in raw_tiers.items() if k in ("strong", "worker") and v})
        elif idx == 0:
            t.update({k: v for k, v in raw_tiers.items() if k in ("strong", "worker") and v})
        if h == "antigravity":
            for role in ("strong", "worker"):
                if t[role] not in ANTIGRAVITY_TIERS:
                    raise AnswersError(
                        f"antigravity tiers.{role} must be one of {ANTIGRAVITY_TIERS}, got {t[role]!r}"
                    )
        tiers_by_harness[h] = t
    out["tiers"] = dict(tiers_by_harness[out["harness"]])
    out["tiers_by_harness"] = tiers_by_harness

    cx = a.get("codex") or {}
    if not isinstance(cx, dict):
        raise AnswersError("codex must be an object")
    _check_keys(cx, _CODEX_KEYS | _overlay_nested_keys(ov_schema, "codex"),
                "codex", strict, unknown_warnings)
    gc = cx.get("git_commits", True)
    if not isinstance(gc, bool):
        raise AnswersError("codex.git_commits must be true or false")
    net = cx.get("network", True)
    if not isinstance(net, bool):
        raise AnswersError("codex.network must be true or false")
    out["codex"] = {"git_commits": gc, "network": net}

    s = a.get("stack") or {}
    if not isinstance(s, dict):
        raise AnswersError("stack must be an object")
    _check_keys(s, _STACK_KEYS | _overlay_nested_keys(ov_schema, "stack"),
                "stack", strict, unknown_warnings)
    sigs = []
    for i, sig in enumerate(s.get("failure_signatures") or []):
        if not isinstance(sig, dict) or "regex" not in sig:
            raise AnswersError(f"stack.failure_signatures[{i}] needs a 'regex'")
        _check_keys(sig, _SIG_KEYS, f"stack.failure_signatures[{i}]", strict, unknown_warnings)
        try:
            re.compile(sig["regex"])
        except re.error as e:
            raise AnswersError(f"stack.failure_signatures[{i}].regex invalid: {e}") from None
        sigs.append({"label": str(sig.get("label", f"sig{i + 1}")), "regex": sig["regex"]})
    watched = [str(c) for c in s.get("watched_commands") or []]
    if s.get("failure_signatures") is None and watched:
        sigs = [dict(x) for x in COMMON_SIGNATURES]
    expected_lines = []
    for i, pat in enumerate(s.get("expected_lines") or []):
        pat_s = str(pat)
        try:
            re.compile(pat_s)
        except re.error as e:
            raise AnswersError(f"stack.expected_lines[{i}] invalid regex: {e}") from None
        expected_lines.append(pat_s)
    out["stack"] = {
        "tools": [str(t) for t in s.get("tools") or []],
        "run_cmd": str(s.get("run_cmd") or ""),
        "check_cmd": str(s.get("check_cmd") or ""),
        "watched_commands": watched,
        "failure_signatures": sigs,
        "expected_lines": expected_lines,
    }

    m = a.get("modules") or {}
    if not isinstance(m, dict):
        raise AnswersError("modules must be an object")
    _check_keys(m, _MODULES_KEYS | _overlay_nested_keys(ov_schema, "modules"),
                "modules", strict, unknown_warnings)
    out["modules"] = {
        "disable": [str(x) for x in m.get("disable") or []],
        "enable": [str(x) for x in m.get("enable") or []],
        "preset": str(m.get("preset", "")),
    }

    ddocs = []
    raw_ddocs = a.get("design_docs") or []
    if not isinstance(raw_ddocs, list):
        raise AnswersError("design_docs must be a list of {path, label}")
    seen_labels: set[str] = set()
    for i, dd in enumerate(raw_ddocs):
        if not isinstance(dd, dict):
            raise AnswersError(f"design_docs[{i}] must be an object with 'path' and 'label'")
        _check_keys(dd, _DESIGN_DOC_KEYS, f"design_docs[{i}]", strict, unknown_warnings)
        dpath = str(dd.get("path", "")).strip()
        if not dpath:
            raise AnswersError(f"design_docs[{i}].path is required")
        label = str(dd.get("label") or Path(dpath).name).strip()
        if not label:
            raise AnswersError(f"design_docs[{i}].label is required")
        if label in seen_labels:
            raise AnswersError(f"design_docs[{i}]: duplicate label '{label}'")
        if label.lower() in ("readme", "readme.md"):
            raise AnswersError(
                f"design_docs[{i}]: label '{label}' collides with generated docs/design/owner/README.md; "
                "choose a descriptive label"
            )
        seen_labels.add(label)
        ddocs.append({"path": dpath, "label": label})
    out["design_docs"] = ddocs

    assumptions = []
    raw_ass = a.get("assumptions") or []
    if not isinstance(raw_ass, list):
        raise AnswersError("assumptions must be a list of {assumption, falsifier}")
    for i, item in enumerate(raw_ass):
        if not isinstance(item, dict):
            raise AnswersError(f"assumptions[{i}] must be an object with 'assumption' and 'falsifier'")
        _check_keys(item, _ASSUMPTION_KEYS, f"assumptions[{i}]", strict, unknown_warnings)
        text = str(item.get("assumption", "")).strip()
        fals = str(item.get("falsifier", "")).strip()
        if not text:
            raise AnswersError(f"assumptions[{i}].assumption is required")
        if not fals:
            raise AnswersError(f"assumptions[{i}].falsifier is required ('Falsified when:')")
        assumptions.append({"assumption": text, "falsifier": fals})
    out["assumptions"] = assumptions

    raw_goals = a.get("goals") or []
    if not isinstance(raw_goals, list) or not all(isinstance(g, str) for g in raw_goals):
        raise AnswersError("goals must be a list of strings")
    out["goals"] = [g.strip() for g in raw_goals if g.strip()]

    rv = {} if a.get("review") is None else a["review"]
    if not isinstance(rv, dict):
        raise AnswersError("review must be an object")
    _check_keys(rv, _REVIEW_KEYS | _overlay_nested_keys(ov_schema, "review"),
                "review", strict, unknown_warnings)
    default_limit = getattr(ov_schema, "DEFAULT_REVIEW_LIMIT", DEFAULT_REVIEW_LIMIT)
    lim = rv.get("limit", default_limit)
    if isinstance(lim, bool) or not isinstance(lim, int) or lim < 1:
        raise AnswersError(f"review.limit must be a whole number >= 1, got {lim!r}")
    out["review"] = {"limit": lim}

    ov = a.get("overlay", "")
    if ov is None:
        ov = ""
    if not isinstance(ov, str):
        raise AnswersError("overlay must be a string")
    out["overlay"] = ov.strip()

    if ov_schema is not None and hasattr(ov_schema, "validate_overlay"):
        extra = ov_schema.validate_overlay(
            a, out, strict=strict, unknown_warnings=unknown_warnings
        )
        if extra:
            if not isinstance(extra, dict):
                raise AnswersError("overlay validate_overlay must return a dict or None")
            out.update(extra)
    return out


def warnings_for(ans: dict, base: Path | None = None,
                 overlay_dir: Path | str | None = None) -> list[str]:
    """Non-fatal warnings for a validated answers dict."""
    w: list[str] = []
    for i, dd in enumerate(ans.get("design_docs") or []):
        p = Path(dd["path"]).expanduser()
        if not p.is_absolute() and base is not None:
            p = base / p
        if not p.is_file():
            w.append(f"design_docs[{i}] ({dd['label']}): {p} does not exist or is not a file")
    ov_schema = load_overlay_schema(overlay_dir)
    if ov_schema is not None and hasattr(ov_schema, "warnings_overlay"):
        w.extend(list(ov_schema.warnings_overlay(ans, base) or []))
    return w


def read_answers(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError as e:
            raise AnswersError(f"{path}: not valid JSON: {e}") from None


def load_answers(
    path: str | Path,
    *,
    strict: bool = True,
    unknown_warnings: list[str] | None = None,
    overlay_dir: Path | str | None = None,
) -> dict:
    return validate(
        read_answers(path),
        strict=strict,
        unknown_warnings=unknown_warnings,
        overlay_dir=overlay_dir,
    )


def stored_answers(given: dict, ans: dict, overlay_dir: Path | str | None = None) -> dict:
    """Keep user-supplied answers while leaving defaults unset so upgrades pick up new defaults."""
    out = json.loads(json.dumps(ans))
    out.pop("tiers_by_harness", None)
    if not given.get("harnesses"):
        out.pop("harnesses", None)
    raw_tiers = given.get("tiers") or {}
    raw_tbh = given.get("tiers_by_harness") or {}
    if raw_tbh or any(k in HARNESSES for k in raw_tiers):
        kept: dict[str, dict[str, str]] = {}
        for h in ans["harnesses"]:
            src_ht = raw_tbh.get(h) if h in raw_tbh else raw_tiers.get(h)
            ht = {k: v for k, v in (src_ht or {}).items()
                  if k in ("strong", "worker") and v}
            if ht:
                kept[h] = ht
        if raw_tbh:
            out["tiers_by_harness"] = kept
            out["tiers"] = {k: v for k, v in raw_tiers.items() if k in ("strong", "worker") and v}
        else:
            out["tiers"] = kept
    else:
        out["tiers"] = {k: v for k, v in raw_tiers.items() if k in ("strong", "worker") and v}
    s = given.get("stack") or {}
    if s.get("failure_signatures") is None:
        out["stack"].pop("failure_signatures", None)
    if not given.get("review"):
        out.pop("review", None)
    if not given.get("overlay"):
        out.pop("overlay", None)
    ov_schema = load_overlay_schema(overlay_dir)
    if ov_schema is not None and hasattr(ov_schema, "stored_overlay"):
        out = ov_schema.stored_overlay(given, ans, out)
    # Preserve any unrecognized top-level keys from `given` so upgrades do not silently drop them.
    known_top = _TOP_KEYS | _overlay_top_keys(ov_schema)
    for k, v in given.items():
        if k not in known_top and k not in out:
            out[k] = v
    return out
