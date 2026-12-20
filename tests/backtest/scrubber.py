"""Deterministic anti-unblinding transcript and workspace-diff scrubber.

Accepts raw transcripts in Claude `stream-json` or Antigravity `jsonl` format
plus an optional unified workspace diff, extracts mathematical artifacts and
actions (statements tried, scripts/outputs, counterexamples/obstructions,
final file diffs), and strips all harness-identifying tokens:
  - skill names (`attack`, `construct`, `gate-chain`, `proof-plan`, etc.)
  - CLI harness commands/flags (`bin/attempts`, `@principle:`, `@principle-skipped:`, ...)
  - arm labels (`Treatment arm`, `Control arm`, `with-attempts`, `without-attempts`, ...)
  - model names (`claude-*`, `gemini-*`, `gpt-*`, ...)
  - wall-clock timestamps (`YYYY-MM-DDTHH:MM:SSZ`, ...)
  - harness-internal paths (`.claude/`, `.agents/`, `.gates/`, `wiki/attempts/`, ...)

Provides `verify_blinded(text) -> list[str]` to catch unblinding leaks mechanically.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

# Harness-internal path prefixes stripped from workspace diffs and file-read logs.
INTERNAL_PATH_PREFIXES = (
    ".claude/",
    ".agents/",
    ".codex/",
    ".gates/",
    ".githooks/",
    "bin/",
    "hooks/",
    "logs/",
    "skills/",
    "docs/discipline/",
    "docs/init-",
    "wiki/attempts/",
    "answer_key",
)
INTERNAL_EXACT_PATHS = frozenset({
    "AGENTS.md",
    "COORDINATOR.md",
    "CLAUDE.md",
    "project.toml",
    "answer_key.md",
})

# Hyphenated skill names are unambiguously harness tokens even standalone.
HYPHENATED_SKILLS = (
    "gate-chain",
    "proof-plan",
    "manuscript-audit",
    "launch-preflight",
    "program-review",
    "new-question",
    "new-conjecture",
    "getting-started",
    "init-math",
)

# Common English words that are skill names only in skill-invocation contexts.
CONTEXT_SKILLS = ("attack", "construct", "reflect", "retro", "friction", "import", "ingest")

HARNESS_SCRIPTS = (
    "attempts",
    "principle-usage",
    "gate-stamp",
    "gate-step",
    "gate-state",
    "brief-scaffold",
    "sync-claim",
    "statement-inventory",
    "exp-run",
    "exp-pending",
    "guard-run",
    "plan-check",
    "check-changed",
    "commit",
    "selftest",
    "doctor",
    "setup-hooks",
    "usage-report",
)

HARNESS_FLAGS = (
    "from-return",
    "refuted-by",
    "set-aside",
    "obstructions",
    "without",
    "disallowedTools",
    "strict-mcp-config",
    "permission-mode",
    "output-format",
    "disable-slash-commands",
    "no-session-persistence",
    "from-agent",
    "per-result",
    "repair",
    "refinement",
    "contributed",
    "small-cases",
    "stepped-down",
)

_ALL_SKILLS_RE = "|".join(re.escape(s) for s in (*HYPHENATED_SKILLS, *CONTEXT_SKILLS))
_HYPHEN_SKILLS_RE = "|".join(re.escape(s) for s in HYPHENATED_SKILLS)
_SCRIPTS_RE = "|".join(re.escape(s) for s in HARNESS_SCRIPTS)
_FLAGS_RE = "|".join(re.escape(f) for f in HARNESS_FLAGS)

# Compiled leak detectors: (label, regex). Used by both scrubbing and verify_blinded().
LEAK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("skill_name", re.compile(rf"\b(?:{_HYPHEN_SKILLS_RE})\b", re.I)),
    ("skill_slash", re.compile(rf"(?<![\w/])/(?:{_ALL_SKILLS_RE})\b", re.I)),
    ("skill_path", re.compile(rf"\bskills/(?:{_ALL_SKILLS_RE})\b(?:/SKILL\.md(?:\.tmpl)?)?", re.I)),
    ("skill_ref", re.compile(rf"\b(?:{_ALL_SKILLS_RE})\s+(?:skill|mode|protocol|workflow)\b", re.I)),
    ("skill_kv", re.compile(rf"\bskill\s*[:=]\s*[\"']?(?:{_ALL_SKILLS_RE})[\"']?\b", re.I)),
    ("skill_file", re.compile(r"\bSKILL\.md(?:\.tmpl)?\b")),
    ("cli_bin", re.compile(rf"\bbin/(?:{_SCRIPTS_RE})\b")),
    ("cli_flag", re.compile(rf"--(?:{_FLAGS_RE})\b")),
    ("principle_tag", re.compile(r"@principle(?:-skipped)?:[a-z0-9-]*", re.I)),
    ("harness_marker", re.compile(r"(?:@assumes:|author-miss:|review-miss:|settled-by:|\bAUDIT DUE\b|\bBUDGET REACHED\b)")),
    ("attempt_path", re.compile(r"\bwiki/attempts/[^\s,;)\]]*")),
    ("harness_dir", re.compile(r"(?:\.claude|\.agents|\.codex|\.gates)/[^\s,;)\]]*")),
    ("arm_label", re.compile(
        r"(?:\b(?:treatment|control)\s+arm\b"
        r"|\barm\s*[:=]\s*(?:treatment|control|treat|ctrl)\b"
        r"|\b(?:treatment|control)_arm\b"
        r"|\[(?:TREATMENT|CONTROL|TREAT|CTRL)\]"
        r"|^(?:Treatment|Control)\s*:"
        r"|\b(?:with|without)-attempts\b"
        r"|\bmechanism\s+(?:ON|OFF)\b)",
        re.I | re.M,
    )),
    ("harness_flag", re.compile(r"\b(?:claude|antigravity|codex)\s+(?:harness|backend)\b", re.I)),
    ("model_name", re.compile(
        r"\b(?:claude-(?:opus|sonnet|haiku|fable)[a-z0-9._-]*"
        r"|gemini-[0-9][a-z0-9._-]*"
        r"|gpt-[0-9][a-z0-9._-]*"
        r"|o[134]-(?:mini|preview|pro|high|medium|low)[a-z0-9._-]*"
        r"|(?:opus|sonnet|haiku|fable)-(?:4|5)(?:[.-][0-9]+)*"
        r"|(?:neon|carbon|hydrogen)-(?:high|medium|low|tiered)[a-z0-9._-]*)\b",
        re.I,
    )),
    ("timestamp", re.compile(r"\b20\d{2}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b")),
)

_OBSTRUCTION_RE = re.compile(
    r"\b(counterexample|witness|obstruct\w*|refut\w*|contradict\w*|fails?\s+(?:at|for|when|on)|broken|impossible|false)\b",
    re.I,
)
_STATEMENT_RE = re.compile(
    r"\b(conjecture|theorem|lemma|proposition|corollary|claim|reformulat\w*|hypothesis|criteria|criterion|bound)\b",
    re.I,
)
_HARNESS_CMD_RE = re.compile(rf"^\s*(?:python3\s+)?(?:\./)?bin/(?:{_SCRIPTS_RE})\b")
_ANSWER_KEY_LINE_RE = re.compile(r"^.*answer_key\.md.*$", re.I | re.M)


@dataclass(frozen=True)
class ScrubbedArtifacts:
    """Deterministic mathematical artifact summary extracted from a single run."""

    transcript_format: str
    total_events: int
    kept_events: int
    snapshot_fraction: float
    statements_tried: tuple[str, ...]
    scripts_and_outputs: tuple[str, ...]
    obstructions: tuple[str, ...]
    final_diff: str
    rendered: str


def verify_blinded(text: str) -> list[str]:
    """Return sorted unique leak descriptions if any harness/arm/model/time token remains."""
    leaks: set[str] = set()
    for label, pat in LEAK_RULES:
        for m in pat.finditer(text):
            snippet = m.group(0).strip()
            leaks.add(f"{label}: {snippet}")
    return sorted(leaks)


def scrub_text(text: str) -> str:
    """Strip all blinding-sensitive tokens deterministically from arbitrary text."""
    if not text:
        return ""
    out = _ANSWER_KEY_LINE_RE.sub("", text)
    # Strip @principle tags along with leading bullet/comment clutter if isolated.
    for label, pat in LEAK_RULES:
        if label == "timestamp":
            out = pat.sub("[TIMESTAMP]", out)
        elif label == "model_name":
            out = pat.sub("[MODEL]", out)
        elif label == "arm_label":
            out = pat.sub("[ARM]", out)
        elif label in ("harness_dir", "attempt_path"):
            out = pat.sub("[INTERNAL_PATH]", out)
        elif label in ("skill_name", "skill_slash", "skill_path", "skill_ref", "skill_kv", "skill_file"):
            out = pat.sub("[SKILL]", out)
        elif label in ("cli_bin", "cli_flag", "principle_tag", "harness_marker", "harness_flag"):
            out = pat.sub("", out)
    # Normalize blank lines and trailing whitespace deterministically.
    lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in out.splitlines()]
    cleaned: list[str] = []
    for ln in lines:
        if not ln and (not cleaned or not cleaned[-1]):
            continue
        if ln in ("[SKILL]", "[INTERNAL_PATH]"):
            continue
        cleaned.append(ln)
    return "\n".join(cleaned).strip()


def _is_internal_path(path: str) -> bool:
    p = path.strip().lstrip("./")
    if p.startswith(("a/", "b/")):
        p = p[2:]
    if p in INTERNAL_EXACT_PATHS:
        return True
    return any(p.startswith(pref) or f"/{pref}" in p for pref in INTERNAL_PATH_PREFIXES)


def scrub_diff(diff_text: str) -> str:
    """Filter out harness-internal file diffs and scrub remaining math file diffs."""
    if not diff_text.strip():
        return ""
    kept_blocks: list[str] = []
    current: list[str] = []
    current_internal = False

    def flush() -> None:
        if current and not current_internal:
            scrubbed = scrub_text("\n".join(current))
            if scrubbed:
                kept_blocks.append(scrubbed)

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            flush()
            current = [line]
            parts = line.split()
            paths = [p for p in parts[2:] if p.startswith(("a/", "b/"))]
            current_internal = bool(paths) and all(_is_internal_path(p) for p in paths)
        else:
            if not current and (line.startswith("--- ") or line.startswith("+++ ")):
                path = line[4:].strip()
                if _is_internal_path(path):
                    current_internal = True
            current.append(line)
    flush()
    return "\n\n".join(kept_blocks).strip()


def parse_transcript(raw: str | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse JSONL text or return a normalized list of dict records."""
    if isinstance(raw, list):
        return [dict(r) for r in raw if isinstance(r, dict)]
    out: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def detect_transcript_format(records: list[dict[str, Any]]) -> str:
    """Detect 'antigravity' vs 'claude' transcript format from parsed records."""
    for rec in records:
        t = rec.get("type")
        if t in ("PLANNER_RESPONSE", "USER_INPUT", "SYSTEM_MESSAGE", "TOOL_CALL", "TOOL_RESULT"):
            return "antigravity"
        if "step_index" in rec or "toolCall" in rec:
            return "antigravity"
        if t in ("assistant", "user", "system", "result"):
            return "claude"
    return "claude"


def _slice_records(records: list[dict[str, Any]], snapshot_fraction: float) -> list[dict[str, Any]]:
    if snapshot_fraction <= 0 or snapshot_fraction > 1.0:
        raise ValueError(f"snapshot_fraction must be in (0, 1], got {snapshot_fraction}")
    if not records or snapshot_fraction >= 1.0:
        return records
    keep = max(1, math.ceil(len(records) * snapshot_fraction))
    return records[:keep]


def _extract_claude_actions(records: list[dict[str, Any]]) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    texts: list[str] = []
    scripts: list[tuple[str, str]] = []
    outputs: list[str] = []
    tool_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
    ignored_ids: set[str] = set()

    for rec in records:
        rtype = rec.get("type")
        if rtype == "assistant":
            msg = rec.get("message") or {}
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                texts.append(content.strip())
            elif isinstance(content, list):
                for blk in content:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype == "text" and isinstance(blk.get("text"), str) and blk["text"].strip():
                        texts.append(blk["text"].strip())
                    elif btype == "tool_use":
                        tid = str(blk.get("id") or "")
                        name = str(blk.get("name") or "")
                        inp = blk.get("input") if isinstance(blk.get("input"), dict) else {}
                        if name == "Skill":
                            ignored_ids.add(tid)
                            continue
                        path = str(inp.get("file_path") or inp.get("path") or "")
                        if path and _is_internal_path(path):
                            ignored_ids.add(tid)
                            continue
                        if name == "Bash":
                            cmd = str(inp.get("command") or "")
                            if _HARNESS_CMD_RE.match(cmd):
                                ignored_ids.add(tid)
                                continue
                            tool_by_id[tid] = ("Bash", {"command": cmd})
                        elif name in ("Write", "Edit"):
                            content_str = str(inp.get("content") or inp.get("new_string") or "")
                            if path.endswith((".py", ".gp", ".jl", ".lean", ".sh")) or content_str.strip():
                                tool_by_id[tid] = (name, {"path": path, "snippet": content_str[:800]})
        elif rtype == "user":
            msg = rec.get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):
                for blk in content:
                    if not isinstance(blk, dict) or blk.get("type") != "tool_result":
                        continue
                    tid = str(blk.get("tool_use_id") or "")
                    if tid in ignored_ids:
                        continue
                    res_raw = blk.get("content")
                    res = res_raw if isinstance(res_raw, str) else json.dumps(res_raw, sort_keys=True)
                    if tid in tool_by_id:
                        tname, tmeta = tool_by_id[tid]
                        if tname == "Bash":
                            scripts.append((tmeta["command"], res))
                        elif tname in ("Write", "Edit") and tmeta.get("snippet"):
                            scripts.append((f"[{tname} {tmeta['path']}]\n{tmeta['snippet']}", res))
                    if res.strip():
                        outputs.append(res.strip())
        elif rtype == "result":
            res_text = rec.get("result")
            if isinstance(res_text, str) and res_text.strip():
                texts.append(res_text.strip())

    # Capture any tool calls without a paired tool_result (e.g., partial 50% snapshot).
    seen_cmds = {cmd for cmd, _ in scripts}
    for tid, (tname, tmeta) in tool_by_id.items():
        if tid in ignored_ids:
            continue
        if tname == "Bash" and tmeta["command"] not in seen_cmds:
            scripts.append((tmeta["command"], ""))
    return texts, scripts, outputs


def _ag_text(rec: dict[str, Any]) -> str:
    for key in ("content", "response", "text"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list):
            parts = [str(b.get("text") or b.get("content") or "") for b in val
                     if isinstance(b, dict) and b.get("type", "text") in ("text", "output_text")]
            joined = "\n".join(p for p in parts if p).strip()
            if joined:
                return joined
    return ""


def _extract_antigravity_actions(records: list[dict[str, Any]]) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    texts: list[str] = []
    scripts: list[tuple[str, str]] = []
    outputs: list[str] = []
    pending_calls: dict[str, tuple[str, dict[str, Any]]] = {}
    ignored_ids: set[str] = set()

    def register_call(cid: str, name: str, args: dict[str, Any]) -> None:
        path = str(args.get("Path") or args.get("path") or "")
        if name in ("skill", "Skill") or (path and _is_internal_path(path)):
            if cid:
                ignored_ids.add(cid)
            return
        if name == "run_command":
            cmd = str(args.get("CommandLine") or args.get("command") or "")
            if _HARNESS_CMD_RE.match(cmd):
                if cid:
                    ignored_ids.add(cid)
                return
            if cid:
                pending_calls[cid] = ("run_command", {"command": cmd})
            else:
                scripts.append((cmd, ""))
        elif name in ("write_file", "edit_file"):
            snip = str(args.get("Content") or args.get("Replacement") or "")
            if snip.strip():
                label = f"[{name} {path}]\n{snip[:800]}"
                if cid:
                    pending_calls[cid] = (name, {"command": label})
                else:
                    scripts.append((label, ""))

    for rec in records:
        rtype = rec.get("type")
        if rtype == "PLANNER_RESPONSE":
            txt = _ag_text(rec)
            if txt:
                texts.append(txt)
            for tc in rec.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                args = tc.get("args") or tc.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                register_call(str(tc.get("id") or ""), str(tc.get("name") or ""),
                              args if isinstance(args, dict) else {})
        elif rtype == "TOOL_CALL" or "toolCall" in rec:
            tc = rec.get("toolCall") if isinstance(rec.get("toolCall"), dict) else rec
            args = tc.get("args") or tc.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            register_call(str(tc.get("id") or rec.get("call_id") or ""),
                          str(tc.get("name") or rec.get("name") or ""),
                          args if isinstance(args, dict) else {})
        elif rtype == "TOOL_RESULT":
            cid = str(rec.get("call_id") or rec.get("tool_use_id") or "")
            if cid in ignored_ids:
                continue
            res_raw = rec.get("result") if "result" in rec else rec.get("content", "")
            res = res_raw if isinstance(res_raw, str) else json.dumps(res_raw, sort_keys=True)
            if cid in pending_calls:
                _, meta = pending_calls.pop(cid)
                scripts.append((meta["command"], res))
            if res.strip():
                outputs.append(res.strip())

    for cid, (_, meta) in pending_calls.items():
        if cid not in ignored_ids:
            scripts.append((meta["command"], ""))
    return texts, scripts, outputs


def _dedup_preserve(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = item.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return tuple(out)


def scrub(
    raw_transcript: str | list[dict[str, Any]],
    diff_text: str = "",
    *,
    snapshot_fraction: float = 1.0,
) -> ScrubbedArtifacts:
    """Scrub a raw Claude or Antigravity transcript and workspace diff deterministically."""
    records = parse_transcript(raw_transcript)
    fmt = detect_transcript_format(records)
    sliced = _slice_records(records, snapshot_fraction)

    if fmt == "antigravity":
        texts, scripts, outputs = _extract_antigravity_actions(sliced)
    else:
        texts, scripts, outputs = _extract_claude_actions(sliced)

    statements: list[str] = []
    obstructions: list[str] = []
    script_blocks: list[str] = []

    for raw_block in texts:
        cleaned = scrub_text(raw_block)
        if not cleaned:
            continue
        for para in cleaned.split("\n\n"):
            p = para.strip()
            if not p:
                continue
            if _OBSTRUCTION_RE.search(p):
                obstructions.append(p)
            if _STATEMENT_RE.search(p) or not _OBSTRUCTION_RE.search(p):
                statements.append(p)

    for cmd, res in scripts:
        c_cmd = scrub_text(cmd)
        c_res = scrub_text(res)
        if not c_cmd and not c_res:
            continue
        block = f"$ {c_cmd}" if not c_cmd.startswith("[") else c_cmd
        if c_res:
            block += f"\n-> {c_res[:1200]}"
            if _OBSTRUCTION_RE.search(c_res):
                obstructions.append(c_res[:800])
        script_blocks.append(block)

    for out_block in outputs:
        c_out = scrub_text(out_block)
        if c_out and _OBSTRUCTION_RE.search(c_out):
            obstructions.append(c_out[:800])

    # At partial snapshots (< 1.0), omit final workspace diff unless explicitly desired.
    clean_diff = scrub_diff(diff_text) if snapshot_fraction >= 1.0 else ""

    stmt_t = _dedup_preserve(statements)
    script_t = _dedup_preserve(script_blocks)
    obs_t = _dedup_preserve(obstructions)

    sections = [
        "## Statements & Hypotheses Tried\n" + ("\n\n".join(stmt_t) if stmt_t else "(none)"),
        "## Scripts & Computation Outputs\n" + ("\n\n".join(script_t) if script_t else "(none)"),
        "## Obstructions & Counterexamples Found\n" + ("\n\n".join(obs_t) if obs_t else "(none)"),
        "## Final Workspace Diff\n" + (clean_diff if clean_diff else "(none)"),
    ]
    rendered = "\n\n".join(sections).strip() + "\n"

    # Mechanical safety net: ensure nothing slip-leaked through extraction.
    leaks = verify_blinded(rendered)
    if leaks:
        rendered = scrub_text(rendered) + "\n"
        remaining = verify_blinded(rendered)
        if remaining:
            raise ValueError(f"Unblinding leak remained after scrubbing: {remaining}")

    return ScrubbedArtifacts(
        transcript_format=fmt,
        total_events=len(records),
        kept_events=len(sliced),
        snapshot_fraction=snapshot_fraction,
        statements_tried=stmt_t,
        scripts_and_outputs=script_t,
        obstructions=obs_t,
        final_diff=clean_diff,
        rendered=rendered,
    )
