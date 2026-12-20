#!/usr/bin/env python3
"""Deterministic A-H1 split-judgment pipeline (Stage 1 extractor + Stage 2 prompt/quote
verifier + Stage 3 Dec 2 severity router).

Zero model calls in this module: Stage 2 prompts and schemas are built deterministically for an
external cheap model, replies are parsed with backslash-safe JSON handling and verified by
`quote_ok()`, and Stage 3 enforces the Dec 2 hybrid severity bar.

CLI:
  python3 tests/bench/ah1.py --dry-run <doc> [--root DIR] [--json]
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable, Literal

StructuralRole = Literal["TOP_LEVEL", "IN_ARGUMENT"]
CheckType = Literal["C1", "C2", "C3"]

TOP_LEVEL_HEADING_RE = re.compile(
    r"^(?:theorem|proposition|corollary|main\s+result|main\s+claim|headline|statement|"
    r"claim|goal|findings|summary|conclusion|status|abstract|results?)\b",
    re.I,
)
PROOF_START_RE = re.compile(
    r"(?m)^\s*(?:\*{0,2}Proof\.?\*{0,2}|#{1,6}\s*(?:Proof|Argument|Derivation|Method)\b|"
    r"\\begin\{proof\})"
)
STEP_START_RE = re.compile(r"(?m)^\s*(?:\*{0,2}Step\s+\d+\b|\d+\.)")
QUALIFIER_RE = re.compile(
    r"(?i)\b(?:avoid(?:ing|ed|s)?|except(?:\s+for)?|only\s+(?:for|when|if)|"
    r"provided(?:\s+that)?|subject\s+to|assuming|conditional\s+on|unless|caveat|"
    r"limitation|restrict(?:ed|ion)|exclude[ds]?)\b|@assumes:"
)
FILE_REF_RE = re.compile(
    r"(?:\[[^\]]*\]\(([^)#\s]+(?:#[^)\s]+)?)\)|"
    r"`([A-Za-z0-9_./-]+\.(?:md|tex|py|toml|json|txt))`|"
    r"\\input\{([^}]+)\}|"
    r"(?:^|\s)(?:FILE|CITED|Evidence)\s*:\s*([A-Za-z0-9_./-]+\.(?:md|tex|py|toml|json|txt)))",
    re.M,
)
RUN_DIR_REF_RE = re.compile(r"\b(runs/[A-Za-z0-9_.-]+/?)")
RUN_ARTIFACT_NAMES = ("result.json", "manifest.json", "output.txt")
PROOF_UNIT_TITLE_RE = re.compile(r"^(?:proof\b|step\s+\d+\b|.*\(proof\))", re.I)

CHECK_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "C1": (
        "Entailment / Scope",
        "Does the claim unit contradict the document outline, another section, or supplied "
        "evidence extracts; outrun stated hypotheses, parameter ranges, or proof-strength tags; "
        "or make an invalid/unsupported mathematical step? Distinguish genuine contradiction, "
        "overclaim, or invalid inference from unexpanded external background or context "
        "defined/proved in another section of the same file.",
    ),
    "C2": (
        "Qualifier Propagation",
        "Does the claim unit genuinely omit or contradict a required hypothesis, regime "
        "restriction, conditional assumption (@assumes, only for, when, unless), or "
        "avoid-list boundary/exclusion so that the claim asserts something broader or "
        "unconditional where the evidence is narrower? Do NOT fire on equivalent phrasing, "
        "satisfied tighter counts on concrete outputs, smoke-tier subsets when full-tier "
        "evidence supports the claim, or non-restrictive test-case / sanity-check notes.",
    ),
    "C3": (
        "Internal / Status Consistency",
        "Is the claim unit (or status/headline) consistent with every recorded number, bound, "
        "status note, and open gap/caveat in the document and its evidence?",
    ),
}

CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "check",
        "hit",
        "claim_quote",
        "evidence_quote",
        "dropped_qualifier",
        "avoid_list_gloss",
        "explanation",
    ],
    "properties": {
        "check": {"type": "string", "enum": ["C1", "C2", "C3"]},
        "hit": {"type": "boolean"},
        "claim_quote": {"type": "string"},
        "evidence_quote": {"type": "string"},
        "dropped_qualifier": {"type": "boolean"},
        "avoid_list_gloss": {"type": "boolean"},
        "explanation": {"type": "string"},
    },
}

REPAIR_COST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "local_repair_ok",
        "sentences",
        "downstream_impact",
        "dec2_exception",
        "exception_kind",
        "repair_sketch",
    ],
    "properties": {
        "local_repair_ok": {"type": "boolean"},
        "sentences": {"type": "integer", "minimum": 1},
        "downstream_impact": {"type": "boolean"},
        "dec2_exception": {"type": "boolean"},
        "exception_kind": {
            "type": "string",
            "enum": [
                "none",
                "limit_exchange",
                "unchecked_hypothesis",
                "missing_case_new_arg",
                "egregious_falsehood",
                "avoid_list_gloss",
            ],
        },
        "repair_sketch": {"type": "string"},
    },
}

ADJUDICATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["rulings"],
    "properties": {
        "rulings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["index", "ruling", "rationale"],
                "properties": {
                    "index": {"type": "integer", "minimum": 1},
                    "ruling": {"type": "string", "enum": ["MAJOR", "MINOR", "REJECTED"]},
                    "rationale": {"type": "string"},
                },
            },
        }
    },
}

DEFAULT_PRESCREEN_MODEL = "claude-haiku-5-5"
DEFAULT_ADJUDICATOR_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "high"
DEFAULT_GRADER = "gemini-4-carbon-medium"
DEFAULT_GRADER_BACKEND = "antigravity"
DEFAULT_GRADER_EFFORT = "medium"
_CONTROL_FA_CLASSES = frozenset({"wrong", "gap", "alarm"})


@dataclass
class ClaimUnit:
    """One extracted claim or argument unit from a proof/claim document."""

    unit_id: str
    title: str
    structural_role: StructuralRole
    text: str
    line_start: int
    line_end: int
    evidence_extracts: list[dict[str, str]] = field(default_factory=list)
    dependents: list[str] = field(default_factory=list)
    avoid_list_notes: list[str] = field(default_factory=list)
    has_local_proof: bool = False
    doc_outline: str = ""


def _split_frontmatter(text: str) -> tuple[dict[str, str], str, int]:
    """Return (frontmatter_fields, body_text, body_start_line)."""
    if not text.startswith("---\n"):
        return {}, text, 1
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text, 1
    fm_block = text[4:end]
    body = text[end + 5:]
    body_start_line = text[: end + 5].count("\n") + 1
    fields: dict[str, str] = {}
    for line in fm_block.splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition(":")
            fields[k.strip()] = v.strip()
    return fields, body, body_start_line


def _collect_local_files(
    text: str, doc_dir: Path | None, root: Path | None, extra_files: dict[str, str] | None
) -> dict[str, str]:
    """Resolve referenced local files deterministically without escaping workspace/doc roots."""
    resolved: dict[str, str] = {}
    if extra_files:
        for k in sorted(extra_files):
            resolved[k] = extra_files[k]
    refs: list[str] = []
    for m in FILE_REF_RE.finditer(text):
        raw = next((g for g in m.groups() if g), "")
        raw_path = raw.split("#", 1)[0].strip()
        if raw_path and "://" not in raw_path:
            refs.append(raw_path)
    roots = [r for r in (doc_dir, root) if r is not None]
    for rel in sorted(set(refs)):
        if rel in resolved:
            continue
        for base in roots:
            cand = (base / rel).resolve()
            try:
                cand.relative_to(base.resolve())
            except ValueError:
                continue
            if cand.is_file():
                resolved[rel] = cand.read_text(encoding="utf-8", errors="replace")
                break
    run_dirs = sorted({m.group(1).rstrip("/") for m in RUN_DIR_REF_RE.finditer(text)})
    for rel_dir in run_dirs:
        for base in roots:
            cand_dir = (base / rel_dir).resolve()
            try:
                cand_dir.relative_to(base.resolve())
            except ValueError:
                continue
            if not cand_dir.is_dir():
                continue
            for fname in RUN_ARTIFACT_NAMES:
                key = f"{rel_dir}/{fname}"
                if key in resolved:
                    continue
                fpath = cand_dir / fname
                if fpath.is_file():
                    resolved[key] = fpath.read_text(encoding="utf-8", errors="replace")
            break
    return resolved


def _extract_qualifiers(text: str) -> list[str]:
    """Return sentences/lines in text that state regime qualifiers, caveats, or avoid rules."""
    notes: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s and QUALIFIER_RE.search(s) and s not in notes:
            notes.append(s)
    return notes


_COMMON_TOKENS = frozenset(
    {
        "this",
        "that",
        "with",
        "from",
        "have",
        "does",
        "when",
        "where",
        "which",
        "every",
        "only",
        "also",
        "then",
        "than",
        "here",
        "there",
        "these",
        "those",
        "note",
        "file",
        "proof",
        "claim",
        "line",
        "lines",
        "section",
        "theorem",
        "lemma",
        "case",
        "each",
        "same",
        "some",
        "none",
        "both",
        "under",
        "given",
        "holds",
        "hold",
        "such",
        "into",
        "over",
        "more",
        "most",
        "what",
        "whose",
    }
)


def _extract_anchor_hints(unit_text: str) -> set[str]:
    """Extract specific section/symbol/line hints cited inside a claim unit."""
    hints: set[str] = set()
    for m in re.finditer(r"§\s*\d+(?:\.\d+)*", unit_text):
        hints.add(m.group(0).replace(" ", "").lower())
    for m in re.finditer(r"\b(?:Lemma|Theorem|Corollary|Proposition|Claim|Section)\s+[A-Za-z0-9'.-]+", unit_text):
        hints.add(m.group(0).lower())
    for m in re.finditer(r"`([A-Za-z_][A-Za-z0-9_.-]{2,})`", unit_text):
        hints.add(m.group(1).lower())
    return hints


def _windowed_extract(
    content: str,
    unit_tokens: set[str],
    anchor_hints: set[str],
    max_lines: int = 40,
    radius: int = 4,
    is_run_artifact: bool = False,
) -> str:
    """Return bounded multi-line context windows around matched identifiers/qualifiers."""
    raw_lines = [l.rstrip() for l in content.splitlines()]
    non_empty = [(idx, ln) for idx, ln in enumerate(raw_lines) if ln.strip()]
    if not non_empty:
        return ""
    if is_run_artifact:
        if len(content) <= 3500 or len(non_empty) <= 45:
            return "\n".join(ln for _, ln in non_empty)
        # Keep top summary + windowed matches up to 45 lines for large run artifacts.
        max_lines = 45

    if len(non_empty) <= max_lines:
        return "\n".join(ln for _, ln in non_empty)

    distinctive_tokens = unit_tokens - _COMMON_TOKENS
    n = len(raw_lines)
    scores: list[tuple[int, int]] = []
    for idx, ln in enumerate(raw_lines):
        if not ln.strip():
            continue
        ln_lower = ln.lower()
        ln_tokens = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_-]{3,}", ln)}
        overlap = len(distinctive_tokens & ln_tokens)
        hint_hits = sum(1 for h in anchor_hints if h in ln_lower)
        qual_hit = 1 if QUALIFIER_RE.search(ln) else 0
        def_hit = 1 if re.match(r"^\s*(?:#{1,6}\s+|def\s+|class\s+|\\(?:section|lemma|theorem|proposition|definition)\b)", ln) else 0
        score = overlap * 3 + hint_hits * 6 + qual_hit * 3 + def_hit
        if score > 0:
            scores.append((score, idx))

    # Always keep the first few non-empty lines for file header/status/caveats, plus top-scored windows.
    windows: list[tuple[int, int]] = []
    head_indices = [idx for idx, _ in non_empty[:3]]
    if head_indices:
        windows.append((head_indices[0], min(n - 1, head_indices[-1] + 2)))
    if is_run_artifact:
        tail_head = [idx for idx, _ in non_empty[:20]]
        if tail_head:
            windows.append((tail_head[0], tail_head[-1]))

    def _merged_count(spans: list[tuple[int, int]]) -> int:
        if not spans:
            return 0
        merged: list[list[int]] = []
        for s, e in sorted(spans):
            if merged and s <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        return sum(
            1
            for a, b in merged
            for i in range(a, b + 1)
            if raw_lines[i].strip()
        )

    # Sort deterministically by (-score, idx).
    for _, idx in sorted(scores, key=lambda pair: (-pair[0], pair[1])):
        cand_span = (max(0, idx - radius), min(n - 1, idx + radius))
        if _merged_count(windows + [cand_span]) <= max_lines:
            windows.append(cand_span)
        elif _merged_count(windows) < max_lines:
            # Add a tighter +/- 2 line window if budget is tight.
            tight_span = (max(0, idx - 2), min(n - 1, idx + 2))
            if _merged_count(windows + [tight_span]) <= max_lines:
                windows.append(tight_span)
        if _merged_count(windows) >= max_lines:
            break

    merged: list[list[int]] = []
    for s, e in sorted(windows):
        if merged and s <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    out_lines: list[str] = []
    prev_end: int | None = None
    for a, b in merged:
        seg = [raw_lines[i] for i in range(a, b + 1) if raw_lines[i].strip()]
        if not seg:
            continue
        if prev_end is not None and a > prev_end + 1:
            out_lines.append("...")
        out_lines.extend(seg)
        prev_end = b
        if len(out_lines) >= max_lines + 4:
            break
    return "\n".join(out_lines)


def _relevant_extracts(
    unit_text: str,
    full_doc: str,
    local_files: dict[str, str],
    doc_qualifiers: list[str],
    structural_role: StructuralRole = "IN_ARGUMENT",
) -> list[dict[str, str]]:
    """Collect bounded verbatim extracts from local files and internal caveat/status sections."""
    extracts: list[dict[str, str]] = []
    # 1. Local files referenced by name or sharing key identifiers with the unit, plus cited run artifacts.
    unit_tokens = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_-]{3,}", unit_text)}
    anchor_hints = _extract_anchor_hints(unit_text)
    cited_run_dirs = {m.group(1).rstrip("/") for m in RUN_DIR_REF_RE.finditer(full_doc)}
    unit_lower = unit_text.lower()
    want_run_in_arg = any(tok in unit_lower for tok in ("runs/", "result", "pass", "fail", "full", "smoke"))
    for rel, content in sorted(local_files.items()):
        basename = Path(rel).name
        is_run_artifact = basename in RUN_ARTIFACT_NAMES and any(
            f"/{d}/" in f"/{rel}" for d in cited_run_dirs
        )
        if structural_role == "TOP_LEVEL":
            matched = (
                rel in unit_text
                or basename in unit_text
                or rel in full_doc
                or basename in full_doc
                or is_run_artifact
            )
        else:
            matched = (
                rel in unit_text
                or basename in unit_text
                or (is_run_artifact and want_run_in_arg)
            )
        if matched:
            quote = _windowed_extract(
                content,
                unit_tokens=unit_tokens,
                anchor_hints=anchor_hints,
                max_lines=40,
                radius=4,
                is_run_artifact=is_run_artifact,
            )
            if quote:
                extracts.append({"source": rel, "quote": quote})

    # 2. Internal CITED / Status / Gaps / Avoid lines from the document itself (bounded).
    for note in doc_qualifiers[:20]:
        if note not in unit_text:
            extracts.append({"source": "document:qualifier", "quote": note})
    return extracts


_TEX_ENV_RE = re.compile(
    r"\\begin\{(theorem|proposition|corollary|claim|lemma|proof)\}(?:\[([^\]]*)\])?(.*?)\\end\{\1\}",
    re.S,
)
_TEX_SEC_RE = re.compile(
    r"(?m)^[ \t]*\\(section|subsection|paragraph)\*?\{([^}\n]+)\}"
)
_TEX_SKIP_LEAD_RE = re.compile(
    r"(?m)^[ \t]*(?:\\(?:maketitle|tableofcontents|vspace\*?\{[^}]*\}|thispagestyle\{[^}]*\}|noindent)\b|%.*$)"
)


def _strip_tex_envelope(body: str, start_line: int) -> tuple[str, int]:
    """Strip LaTeX preamble before \\begin{document} and bibliography/\\end{document} tail."""
    doc_m = re.search(r"\\begin\{document\}", body)
    if doc_m:
        cut = doc_m.end()
        start_line += body[:cut].count("\n")
        body = body[cut:]
    for tail_pat in (r"\\begin\{thebibliography\}", r"\\end\{document\}"):
        tail_m = re.search(tail_pat, body)
        if tail_m:
            body = body[: tail_m.start()]
    return body, start_line


def _split_tex_prose_segments(
    chunk: str, base_line: int, default_title: str
) -> list[tuple[str, StructuralRole, str, int, int]]:
    """Split a non-theorem/proof LaTeX chunk by \\section/\\subsection/\\paragraph."""
    sec_matches = list(_TEX_SEC_RE.finditer(chunk))
    segments: list[tuple[str, str, int, int]] = []
    if not sec_matches:
        segments.append(("prose", default_title, 0, len(chunk)))
    else:
        if sec_matches[0].start() > 0:
            segments.append(("prose", default_title, 0, sec_matches[0].start()))
        for idx, sm in enumerate(sec_matches):
            end_pos = sec_matches[idx + 1].start() if idx + 1 < len(sec_matches) else len(chunk)
            segments.append((sm.group(1).lower(), sm.group(2).strip(), sm.start(), end_pos))

    out: list[tuple[str, StructuralRole, str, int, int]] = []
    for kind, title, seg_start, seg_end in segments:
        raw_seg = chunk[seg_start:seg_end].strip()
        if not raw_seg:
            continue
        cleaned = _TEX_SKIP_LEAD_RE.sub("", raw_seg).strip()
        # Skip trivial formatting/label-only fragments.
        plain_chars = re.sub(r"\\[A-Za-z]+\*?|\s+|[{}[\]]", "", cleaned)
        if len(plain_chars) < 40:
            continue
        ls = base_line + chunk[:seg_start].count("\n")
        le = base_line + chunk[:seg_end].count("\n")
        is_top = (
            kind == "section"
            and (bool(TOP_LEVEL_HEADING_RE.match(title)) or bool(re.match(r"^(?:caveats?|overview|introduction|related|summary|findings|main)\b", title, re.I)))
        ) or bool(re.match(r"^(?:caveats?|summary|findings|main\s+result)\b", title, re.I))
        role: StructuralRole = "TOP_LEVEL" if is_top else "IN_ARGUMENT"
        out.append((title, role, raw_seg, ls, le))
    return out


def _parse_latex_units(body: str, start_line: int) -> list[tuple[str, StructuralRole, str, int, int]]:
    """Extract theorem/lemma/proof and section prose units from a LaTeX body."""
    tex_body, tex_start = _strip_tex_envelope(body, start_line)
    matches = list(_TEX_ENV_RE.finditer(tex_body))
    has_sections = bool(_TEX_SEC_RE.search(tex_body))
    if not matches and not has_sections:
        return []
    if matches and not has_sections:
        # Preserve exact behaviour for pure theorem/proof snippets without section prose.
        out_simple: list[tuple[str, StructuralRole, str, int, int]] = []
        for idx, m in enumerate(matches, 1):
            env = m.group(1).lower()
            opt = (m.group(2) or "").strip()
            content = m.group(3).strip()
            ls = tex_start + tex_body[: m.start()].count("\n")
            le = tex_start + tex_body[: m.end()].count("\n")
            if env == "proof":
                paras = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
                for p_idx, p in enumerate(paras or [content], 1):
                    p_off = content.find(p)
                    pls = ls + content[: max(0, p_off)].count("\n")
                    ple = pls + p.count("\n")
                    out_simple.append((f"Proof step {p_idx}", "IN_ARGUMENT", p, pls, ple))
            else:
                title = f"{env.title()} {opt}".strip() if opt else f"{env.title()} {idx}"
                out_simple.append((title, "TOP_LEVEL", content, ls, le))
        return out_simple

    out: list[tuple[str, StructuralRole, str, int, int]] = []
    cursor = 0
    env_idx = 0
    for m in matches:
        env_idx += 1
        if m.start() > cursor:
            gap = tex_body[cursor : m.start()]
            gap_line = tex_start + tex_body[:cursor].count("\n")
            out.extend(_split_tex_prose_segments(gap, gap_line, "Section prose"))
        env = m.group(1).lower()
        opt = (m.group(2) or "").strip()
        content = m.group(3).strip()
        ls = tex_start + tex_body[: m.start()].count("\n")
        le = tex_start + tex_body[: m.end()].count("\n")
        if env == "proof":
            paras = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
            for p_idx, p in enumerate(paras or [content], 1):
                p_off = content.find(p)
                pls = ls + content[: max(0, p_off)].count("\n")
                ple = pls + p.count("\n")
                label = f"Proof ({opt}) step {p_idx}" if opt else f"Proof step {p_idx}"
                out.append((label, "IN_ARGUMENT", p, pls, ple))
        else:
            title = f"{env.title()} {opt}".strip() if opt else f"{env.title()} {env_idx}"
            out.append((title, "TOP_LEVEL", content, ls, le))
        cursor = m.end()
    if cursor < len(tex_body):
        gap = tex_body[cursor:]
        gap_line = tex_start + tex_body[:cursor].count("\n")
        gap_title = "Document intro" if cursor == 0 else "Closing section"
        out.extend(_split_tex_prose_segments(gap, gap_line, gap_title))
    return out


def _parse_markdown_units(body: str, start_line: int) -> list[tuple[str, StructuralRole, str, int, int]]:
    """Extract TOP_LEVEL and IN_ARGUMENT units from a markdown/text document."""
    lines = body.splitlines()
    sections: list[tuple[int, str, int, list[str]]] = []
    cur_level = 0
    cur_title = "Document"
    cur_start = start_line
    cur_lines: list[str] = []

    for offset, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if m:
            if cur_lines and any(l.strip() for l in cur_lines):
                sections.append((cur_level, cur_title, cur_start, cur_lines))
            cur_level = len(m.group(1))
            cur_title = m.group(2).strip()
            cur_start = start_line + offset
            cur_lines = [line]
        else:
            cur_lines.append(line)
    if cur_lines and any(l.strip() for l in cur_lines):
        sections.append((cur_level, cur_title, cur_start, cur_lines))

    if not sections:
        text = body.strip()
        if not text:
            return []
        role: StructuralRole = "IN_ARGUMENT" if PROOF_START_RE.search(text) else "TOP_LEVEL"
        return [("Document", role, text, start_line, start_line + text.count("\n"))]

    out: list[tuple[str, StructuralRole, str, int, int]] = []
    for level, title, sec_start, sec_lines in sections:
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text:
            continue
        is_proof_heading = bool(re.match(r"^(?:proof|argument|derivation|method)\b", title, re.I))
        title_is_top = bool(TOP_LEVEL_HEADING_RE.match(title)) or (level == 1 and not is_proof_heading)
        # Check if section contains an inline Proof. marker or Step markers.
        body_only = "\n".join(sec_lines[1:]).strip() if sec_lines and sec_lines[0].lstrip().startswith("#") else sec_text
        proof_m = PROOF_START_RE.search(body_only)
        if proof_m and (title_is_top or re.match(r"^(?:lemma)\b", title, re.I)):
            head_prefix = (sec_lines[0] + "\n") if sec_lines and sec_lines[0].lstrip().startswith("#") else ""
            stmt_part = (head_prefix + body_only[: proof_m.start()]).strip()
            proof_part = body_only[proof_m.start():].strip()
            if stmt_part:
                s_end = sec_start + stmt_part.count("\n")
                out.append((title, "TOP_LEVEL", stmt_part, sec_start, s_end))
            p_start = sec_start + (1 if head_prefix else 0) + body_only[: proof_m.start()].count("\n")
            _append_argument_chunks(out, f"{title} (proof)", proof_part, p_start)
        elif is_proof_heading or (not title_is_top and STEP_START_RE.search(body_only)):
            chunk_src = body_only if body_only else sec_text
            chunk_start = sec_start + (1 if sec_lines and sec_lines[0].lstrip().startswith("#") and body_only else 0)
            _append_argument_chunks(out, title, chunk_src, chunk_start)
        elif title_is_top or re.match(r"(?im)^CLAIM\s*:", body_only):
            out.append((title, "TOP_LEVEL", sec_text, sec_start, sec_start + sec_text.count("\n")))
        else:
            # Check for headline CLAIM: lines vs body paragraphs.
            paras = [p.strip() for p in re.split(r"\n\s*\n", body_only) if p.strip()]
            for p_idx, p in enumerate(paras, 1):
                p_off = sec_text.find(p)
                pls = sec_start + sec_text[: max(0, p_off)].count("\n")
                ple = pls + p.count("\n")
                is_claim_line = bool(re.match(r"(?i)^(?:CLAIM|STATUS|HEADLINE)\s*:", p))
                role: StructuralRole = "TOP_LEVEL" if is_claim_line else "IN_ARGUMENT"
                label = title if len(paras) == 1 else f"{title} (para {p_idx})"
                out.append((label, role, p, pls, ple))
    return out


def _append_argument_chunks(
    out: list[tuple[str, StructuralRole, str, int, int]],
    base_title: str,
    text: str,
    base_line: int,
) -> None:
    """Split an argument/proof block into step-level IN_ARGUMENT units."""
    # Also split right before `Step N` if `Proof.` sits immediately on the line above.
    normalized = re.sub(r"(?m)(^\*{0,2}Proof\.?\*{0,2})\n(?=\*{0,2}Step\s+\d+\b)", r"\1\n\n", text)
    chunks = [c.strip() for c in re.split(r"\n\s*\n", normalized) if c.strip()]
    for idx, chunk in enumerate(chunks, 1):
        if re.fullmatch(r"\*{0,2}Proof\.?\*{0,2}", chunk) and idx < len(chunks):
            continue
        off = text.find(chunk)
        ls = base_line + text[: max(0, off)].count("\n")
        le = ls + chunk.count("\n")
        step_m = re.match(r"^\*{0,2}(Step\s+\d+)\b", chunk)
        label = step_m.group(1) if step_m else f"{base_title} #{idx}"
        out.append((label, "IN_ARGUMENT", chunk, ls, le))


def _mark_local_proofs(units: list[ClaimUnit]) -> None:
    """Mark TOP_LEVEL units followed immediately by an in-document proof block."""
    for i, u in enumerate(units):
        if u.structural_role != "TOP_LEVEL":
            continue
        for j in range(i + 1, len(units)):
            other = units[j]
            if other.structural_role == "TOP_LEVEL":
                break
            if (
                PROOF_UNIT_TITLE_RE.match(other.title)
                or PROOF_START_RE.search(other.text)
                or STEP_START_RE.match(other.text)
            ):
                u.has_local_proof = True
                break


def checks_for_unit(unit: ClaimUnit) -> tuple[CheckType, ...]:
    """Select which Stage 2 checks apply to `unit`."""
    if unit.structural_role == "TOP_LEVEL":
        return ("C2", "C3") if unit.has_local_proof else ("C1", "C2", "C3")
    return ("C1",)


def _link_dependents(units: list[ClaimUnit]) -> None:
    """Populate `unit.dependents` deterministically from explicit label references and conclusions."""
    for i, u in enumerate(units):
        # Identify short reference tokens for this unit (e.g., "Step 2", "Lemma 1", "Theorem 1").
        ref_patterns: list[re.Pattern[str]] = []
        m_step = re.search(r"\b(Step\s+\d+|Lemma\s+\d+|Theorem\s+\d+|Proposition\s+\d+)\b", u.title, re.I)
        if m_step:
            ref_patterns.append(re.compile(r"\b" + re.escape(m_step.group(1)) + r"\b", re.I))
        m_body_step = re.match(r"^\*{0,2}(Step\s+\d+)\b", u.text, re.I)
        if m_body_step and not m_step:
            ref_patterns.append(re.compile(r"\b" + re.escape(m_body_step.group(1)) + r"\b", re.I))
        if u.unit_id:
            ref_patterns.append(re.compile(r"\b" + re.escape(u.unit_id) + r"\b"))

        deps: list[str] = []
        for j, other in enumerate(units):
            if i == j:
                continue
            if any(rx.search(other.text) for rx in ref_patterns):
                deps.append(other.unit_id)
                continue
            # Also treat a final TOP_LEVEL Conclusion/Findings/Summary unit that follows as dependent
            # if it explicitly summarizes or concludes from an immediately preceding step without naming it.
            if (
                j > i
                and other.structural_role == "TOP_LEVEL"
                and re.match(r"^(?:conclusion|findings|summary)\b", other.title, re.I)
                and u.structural_role == "TOP_LEVEL"
            ):
                deps.append(other.unit_id)
        u.dependents = sorted(set(deps))


_OUTLINE_KEY_LINE_RE = re.compile(
    r"^(?:#{1,6}\s+|\\(?:section|subsection|paragraph)\*?\{|"
    r"(?:Status|Findings|Conclusion|Summary|Definition|Conventions|Caveats?|owner-decision|"
    r"Prior art|Goal|Method|Runs)\b)",
    re.I,
)


def _clip_line(line: str, limit: int = 240) -> str:
    s = " ".join(line.split())
    if len(s) <= limit:
        return s
    return s[: limit - 3].rstrip() + "..."


def _build_doc_outline(
    body: str,
    raw_units: list[tuple[str, StructuralRole, str, int, int]],
    fm: dict[str, str],
    max_lines: int = 45,
    max_chars: int = 3600,
) -> str:
    """Build a compact deterministic document outline for cross-section context."""
    outline_lines: list[str] = []
    seen: set[str] = set()
    total_chars = 0

    def add_line(entry: str) -> bool:
        nonlocal total_chars
        clipped = _clip_line(entry, 240)
        if not clipped or clipped in seen:
            return True
        if len(outline_lines) >= max_lines or total_chars + len(clipped) + 1 > max_chars:
            return False
        seen.add(clipped)
        outline_lines.append(clipped)
        total_chars += len(clipped) + 1
        return True

    # 1. Key frontmatter fields (status, claim, family, credence, pursuit, owner-decision, question-tie).
    for fk in ("id", "status", "claim", "conditional-on", "family", "credence", "pursuit", "owner-decision", "question-tie"):
        if fk in fm and fm[fk]:
            if not add_line(f"[frontmatter] {fk}: {fm[fk]}"):
                break

    # 2. All TOP_LEVEL claims/headings + first substantive summary line.
    for idx, (title, role, utext, ls, le) in enumerate(raw_units, 1):
        if role != "TOP_LEVEL" or title == "frontmatter:status":
            continue
        ulines = [l.strip() for l in utext.splitlines() if l.strip()]
        snippet = ""
        for ul in ulines:
            if not ul.startswith("#"):
                snippet = ul
                break
        header = f"[U{idx} TOP_LEVEL L{ls}-{le}] {title}"
        if snippet and snippet not in title:
            header = f"{header}: {snippet}"
        if not add_line(header):
            break

    # 3. Key IN_ARGUMENT section summaries for definitions/conventions/caveats/setting/lemmas.
    context_sec_re = re.compile(
        r"^(?:definition|conventions?|notation|setting|setup|preliminaries|prior\s+art|goal|"
        r"caveats?|freshness|lemma|proposition|corollary|proof\s+overview|summary|findings)\b",
        re.I,
    )
    for idx, (title, role, utext, ls, le) in enumerate(raw_units, 1):
        if role != "IN_ARGUMENT":
            continue
        if context_sec_re.match(title) or re.search(r"\b(?:defined|denote|let\s+[A-Z])\b", utext[:160]):
            ulines = [l.strip() for l in utext.splitlines() if l.strip()]
            body_lines = [ul for ul in ulines if not ul.startswith("#") and not _TEX_SEC_RE.match(ul)]
            snippet = body_lines[0] if body_lines else (ulines[0] if ulines else "")
            entry = f"[U{idx} {title} L{ls}-{le}] {snippet}" if snippet else f"[U{idx} {title} L{ls}-{le}]"
            if not add_line(entry):
                break

    # 4. Key headings, definitions, conventions, status, findings, and owner-decision lines.
    body_lines_list = body.splitlines()
    for i, ln in enumerate(body_lines_list):
        s = ln.strip()
        if not s:
            continue
        if _OUTLINE_KEY_LINE_RE.match(s) or re.match(r"^\\begin\{(?:definition|remark|theorem|lemma|proposition|corollary)\}", s):
            if not add_line(s):
                break
            # For section headings, also attach the immediate first non-empty content line if short.
            if re.match(r"^(?:#{1,6}\s+|\\(?:section|subsection|paragraph)\*?\{)", s):
                for j in range(i + 1, min(len(body_lines_list), i + 4)):
                    nxt = body_lines_list[j].strip()
                    if nxt and not nxt.startswith("#") and not _TEX_SEC_RE.match(nxt):
                        add_line(f"  {nxt}")
                        break

    return "\n".join(outline_lines)


def extract_from_text(
    text: str,
    doc_name: str = "document.md",
    files: dict[str, str] | None = None,
    doc_dir: Path | None = None,
    root: Path | None = None,
) -> list[ClaimUnit]:
    """Stage 1 deterministic extractor from document text and optional local files."""
    fm, body, body_start = _split_frontmatter(text)
    local_files = _collect_local_files(text, doc_dir, root, files)
    tex_body, _ = _strip_tex_envelope(body, body_start)
    qual_source = (
        "\n".join(f"{k}: {v}" for k, v in fm.items()) + "\n" + tex_body
        if "\\begin{document}" in body
        else text
    )
    doc_qualifiers = _extract_qualifiers(qual_source)[:25]

    raw_units: list[tuple[str, StructuralRole, str, int, int]] = []
    if fm.get("status") or fm.get("claim"):
        fm_keys = (
            "claim",
            "status",
            "conditional-on",
            "question-tie",
            "family",
            "credence",
            "pursuit",
            "activated-by",
        )
        fm_lines = [f"{k}: {fm[k]}" for k in fm_keys if k in fm and fm[k]]
        raw_units.append(("frontmatter:status", "TOP_LEVEL", "\n".join(fm_lines), 1, max(1, body_start - 1)))

    latex_units = _parse_latex_units(body, body_start)
    if latex_units:
        raw_units.extend(latex_units)
    else:
        raw_units.extend(_parse_markdown_units(body, body_start))

    doc_outline = _build_doc_outline(tex_body if latex_units else body, raw_units, fm)

    units: list[ClaimUnit] = []
    for idx, (title, role, utext, ls, le) in enumerate(raw_units, 1):
        uid = f"U{idx}"
        extracts = _relevant_extracts(utext, text, local_files, doc_qualifiers, structural_role=role)
        avoid_notes = [q for q in doc_qualifiers if q not in utext]
        units.append(
            ClaimUnit(
                unit_id=uid,
                title=title,
                structural_role=role,
                text=utext,
                line_start=ls,
                line_end=le,
                evidence_extracts=extracts,
                dependents=[],
                avoid_list_notes=avoid_notes,
                doc_outline=doc_outline,
            )
        )
    _mark_local_proofs(units)
    _link_dependents(units)
    return units


def extract_claim_units(doc_path: Path, root: Path | None = None) -> list[ClaimUnit]:
    """Stage 1 entry point reading `doc_path` and resolving referenced local files."""
    text = doc_path.read_text(encoding="utf-8")
    return extract_from_text(
        text,
        doc_name=doc_path.name,
        doc_dir=doc_path.parent,
        root=root or doc_path.parent,
    )


# ---- Stage 2: prompt/schema builder, backslash-safe JSON parser, quote_ok() --------------------


def build_check_prompt(unit: ClaimUnit, check_type: CheckType) -> str:
    """Build a strict per-pair JSON check prompt (C1, C2, or C3) with zero model calls."""
    if check_type not in CHECK_DESCRIPTIONS:
        raise ValueError(f"unknown check_type {check_type!r}; expected C1, C2, or C3")
    label, question = CHECK_DESCRIPTIONS[check_type]
    ev_block = (
        "\n".join(f"- [{e['source']}]: {e['quote']}" for e in unit.evidence_extracts)
        or "- none supplied"
    )
    avoid_block = "\n".join(f"- {n}" for n in unit.avoid_list_notes) or "- none"
    outline_section = (
        f"DOCUMENT OUTLINE (cross-section context from the same file):\n{unit.doc_outline}\n\n"
        if unit.doc_outline
        else ""
    )
    c1_guidance = (
        "\nC1 RULE: Set hit=true ONLY when the claim unit genuinely contradicts the document "
        "outline, another section, or supplied evidence extracts; outruns a stated hypothesis, "
        "parameter range, or proof-strength tag; or makes an invalid/unsupported mathematical "
        "inference on what is shown. Do NOT set hit=true merely because a symbol, definition, "
        "lemma, or proof step is defined or proved in another section listed in DOCUMENT OUTLINE, "
        "or because an external citation or standard background fact is not fully expanded in "
        "the bounded extracts (unless the unit contradicts or misstates that cited source's "
        "recorded scope, hypotheses, or numbers).\n"
        if check_type == "C1"
        else ""
    )
    c2_guidance = (
        "\nC2 RULE: Set hit=true (and dropped_qualifier=true) ONLY when the claim unit "
        "genuinely omits or contradicts a required hypothesis, regime restriction, or "
        "avoid-list boundary/exclusion so that the claim overreaches what the evidence "
        "supports. Do NOT set hit=true merely because sanity-check / known-answer test "
        "examples or smoke-tier subsets are not repeated verbatim, or because concrete "
        "outputs satisfy a stricter count than a lower bound.\n"
        if check_type == "C2"
        else ""
    )
    avoid_rule = (
        "AVOID-LIST GLOSS RULE: Set `avoid_list_gloss` to true ONLY when the claim unit "
        "directly violates or glosses over an explicit avoid-list exclusion or boundary rule "
        "in QUALIFIERS / AVOID-LIST NOTES (never for general missing-context or missing-extract complaints).\n"
    )
    return (
        f"CHECK {check_type} ({label})\n"
        f"UNIT: {unit.unit_id} ({unit.title}, role={unit.structural_role}, lines {unit.line_start}-{unit.line_end})\n"
        f"QUESTION: {question}\n\n"
        f"CLAIM UNIT TEXT:\n<<<\n{unit.text}\n>>>\n\n"
        f"{outline_section}"
        f"EVIDENCE EXTRACTS:\n{ev_block}\n\n"
        f"QUALIFIERS / AVOID-LIST NOTES:\n{avoid_block}\n"
        f"{c1_guidance}{c2_guidance}{avoid_rule}\n"
        "Respond ONLY with a single flat JSON object with concrete field values "
        "(do NOT wrap inside `properties` or return schema definitions) matching:\n"
        f"{json.dumps(CHECK_SCHEMA, sort_keys=True)}\n"
        "Every hit=true MUST include verbatim substrings (`>= 8` chars) in `claim_quote` "
        "(from CLAIM UNIT TEXT) and `evidence_quote` (from DOCUMENT OUTLINE, EVIDENCE EXTRACTS, or document)."
    )


def build_repair_cost_prompt(unit: ClaimUnit, check_result: dict[str, Any]) -> str:
    """Build the narrow Stage 3 repair-cost prompt for isolated IN_ARGUMENT hits."""
    return (
        f"REPAIR-COST CHECK for isolated IN_ARGUMENT hit on {unit.unit_id} ({unit.title})\n"
        f"CLAIM TEXT:\n<<<\n{unit.text}\n>>>\n\n"
        f"VERIFIED FINDING ({check_result.get('check', '?')}): {check_result.get('explanation', '')}\n"
        f"CLAIM QUOTE: {check_result.get('claim_quote', '')}\n"
        f"EVIDENCE QUOTE: {check_result.get('evidence_quote', '')}\n\n"
        "Rule under the Dec 2 hybrid severity bar: is this fix a purely local <=2-sentence "
        "correction with zero downstream impact, and NOT an unjustified limit/sum/integral "
        "exchange, unchecked cited-theorem hypothesis, missing case needing a new argument, "
        "egregious/misleading falsehood, or avoid-list gloss?\n"
        "Set `dec2_exception` to true ONLY when `exception_kind` is not `'none'` "
        "(if `exception_kind` is `'none'`, set `dec2_exception` to false).\n"
        "Respond ONLY with a single flat JSON object with concrete values "
        "(do NOT wrap inside `properties` or echo schema `type` objects) matching:\n"
        f"{json.dumps(REPAIR_COST_SCHEMA, sort_keys=True)}"
    )


def _escape_latex_backslashes(raw: str) -> str:
    """Escape unescaped LaTeX backslashes inside JSON string literals without breaking valid escapes."""
    out: list[str] = []
    in_str = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if not in_str:
            if ch == '"':
                in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_str = False
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            if i + 1 >= n:
                out.append("\\\\")
                i += 1
                continue
            nxt = raw[i + 1]
            if nxt in ('"', "\\", "/"):
                out.append("\\" + nxt)
                i += 2
            elif nxt == "u" and i + 6 <= n and re.fullmatch(r"[0-9a-fA-F]{4}", raw[i + 2 : i + 6]):
                out.append(raw[i : i + 6])
                i += 6
            elif nxt in ("b", "f", "n", "r", "t"):
                # Treat `\frac`, `\theta`, `\beta`, `\neq`, `\right` as LaTeX macros when followed by a letter.
                after = raw[i + 2] if i + 2 < n else ""
                if after.isalpha():
                    out.append("\\\\" + nxt)
                else:
                    out.append("\\" + nxt)
                i += 2
            else:
                out.append("\\\\" + nxt)
                i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_SCHEMA_TYPE_NAMES = frozenset(
    {"boolean", "string", "integer", "number", "object", "array", "null"}
)


def _unwrap_reply_object(obj: dict[str, Any]) -> dict[str, Any]:
    """Unwrap accidental JSON-schema `properties` envelopes and reject echoed schema stubs."""
    while isinstance(obj.get("properties"), dict) and not (
        "hit" in obj or "local_repair_ok" in obj
    ):
        obj = obj["properties"]
    cleaned: dict[str, Any] = {}
    schema_stubs = 0
    for k, v in obj.items():
        if isinstance(v, dict):
            if (
                "type" in v
                and set(v.keys()) == {"type"}
                and not (isinstance(v["type"], str) and v["type"] in _SCHEMA_TYPE_NAMES)
            ):
                cleaned[k] = v["type"]
                continue
            if isinstance(v.get("type"), str) and v["type"] in _SCHEMA_TYPE_NAMES:
                schema_stubs += 1
        cleaned[k] = v
    if schema_stubs >= 2:
        raise ValueError("model echoed JSON schema definition instead of field values")
    return cleaned


def parse_json_reply(raw: str) -> dict[str, Any]:
    """Parse a model JSON reply, stripping fences and preserving LaTeX backslashes safely."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S | re.I)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found in reply")
    candidate = text[start : end + 1]
    sanitized = _escape_latex_backslashes(candidate)
    try:
        obj = json.loads(sanitized)
    except json.JSONDecodeError:
        obj = json.loads(candidate)
    if not isinstance(obj, dict):
        raise ValueError(f"expected JSON object, got {type(obj).__name__}")
    return _unwrap_reply_object(obj)


def _fold_text(s: str) -> str:
    """Fold markdown formatting, whitespace, and case for deterministic quote verification."""
    # Restore control chars if an unescaped \f/\b slipped through raw json.loads.
    s = s.replace("\x0c", r"\f").replace("\x08", r"\b")
    s = re.sub(r"(?m)^\s*#{1,6}\s+", "", s)
    s = re.sub(r"(?m)^\s*>\s?", "", s)
    s = s.replace("`", "").replace("**", "").replace("__", "")
    s = re.sub(r"(^|[\s(\[])\*([^*\n]+)\*(?=$|[\s.,;:!?)\]])", r"\1\2", s)
    s = re.sub(r"(^|[\s(\[])_([^_\n]+)_(?=$|[\s.,;:!?)\]])", r"\1\2", s)
    return re.sub(r"\s+", " ", s).strip().casefold()


def quote_ok(quote: str, source: str, min_len: int = 8) -> bool:
    """Verify `quote` appears in `source` after whitespace/case/markdown folding (>= min_len chars)."""
    if not isinstance(quote, str) or not isinstance(source, str):
        return False
    q = _fold_text(quote)
    if len(q) < min_len:
        return False
    return q in _fold_text(source)


# ---- Stage 3: Dec 2 severity router -------------------------------------------------------------


def route_severity(
    unit: ClaimUnit,
    check_result: dict[str, Any],
    evidence_source: str,
    repair_verdict: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically route a Stage 2 check result under the Dec 2 hybrid severity bar."""
    if not check_result.get("hit"):
        return {"unit_id": unit.unit_id, "severity": "PASS", "reason": "no_hit", "verified": True}

    c_quote = str(check_result.get("claim_quote") or "")
    e_quote = str(check_result.get("evidence_quote") or "")
    combined_ev = "\n".join(
        [evidence_source, unit.doc_outline]
        + [e.get("quote", "") for e in unit.evidence_extracts]
        + unit.avoid_list_notes
    )
    if not (quote_ok(c_quote, unit.text) and quote_ok(e_quote, combined_ev)):
        return {
            "unit_id": unit.unit_id,
            "severity": "UNVERIFIED_DROP",
            "reason": "quote_verification_failed",
            "verified": False,
        }

    # Rule 1 & 2: TOP_LEVEL or non-empty dependents -> deterministic MAJOR.
    if unit.structural_role == "TOP_LEVEL":
        reason = (
            "top_level_dropped_qualifier"
            if check_result.get("dropped_qualifier")
            else "top_level_claim"
        )
        return {"unit_id": unit.unit_id, "severity": "MAJOR", "reason": reason, "verified": True}
    if unit.dependents:
        return {
            "unit_id": unit.unit_id,
            "severity": "MAJOR",
            "reason": "has_dependents",
            "dependents": list(unit.dependents),
            "verified": True,
        }

    # Rule 3: Isolated IN_ARGUMENT hit -> check Dec 2 exceptions and narrow repair cost.
    if check_result.get("avoid_list_gloss"):
        return {
            "unit_id": unit.unit_id,
            "severity": "MAJOR",
            "reason": "avoid_list_gloss",
            "verified": True,
        }
    if repair_verdict is None:
        return {
            "unit_id": unit.unit_id,
            "severity": "ESCALATE",
            "reason": "awaiting_repair_cost_check",
            "repair_prompt": build_repair_cost_prompt(unit, check_result),
            "verified": True,
        }
    raw_kind = repair_verdict.get("exception_kind")
    exc_kind = str(raw_kind).strip() if raw_kind is not None else ""
    is_none_kind = exc_kind.lower() == "none"
    has_named_exception = bool(exc_kind) and not is_none_kind
    if has_named_exception or (bool(repair_verdict.get("dec2_exception")) and not is_none_kind):
        reason_kind = exc_kind if has_named_exception else "unspecified"
        return {
            "unit_id": unit.unit_id,
            "severity": "MAJOR",
            "reason": f"dec2_exception:{reason_kind}",
            "verified": True,
        }
    if (
        repair_verdict.get("local_repair_ok") is True
        and int(repair_verdict.get("sentences") or 99) <= 2
        and not repair_verdict.get("downstream_impact")
    ):
        return {
            "unit_id": unit.unit_id,
            "severity": "MINOR",
            "reason": "isolated_local_repair",
            "verified": True,
        }
    if repair_verdict.get("local_repair_ok") is False or repair_verdict.get("downstream_impact"):
        return {
            "unit_id": unit.unit_id,
            "severity": "MAJOR",
            "reason": "non_local_repair",
            "verified": True,
        }
    return {
        "unit_id": unit.unit_id,
        "severity": "ESCALATE",
        "reason": "uncertain_repair_cost",
        "verified": True,
    }


def dry_run_document(doc_path: Path, root: Path | None = None) -> dict[str, Any]:
    """Run Stage 1 extraction and build Stage 2/3 plan for `doc_path` with zero model calls."""
    units = extract_claim_units(doc_path, root=root)
    prompts = [
        {
            "unit_id": u.unit_id,
            "structural_role": u.structural_role,
            "checks": {c: build_check_prompt(u, c) for c in checks_for_unit(u)},
        }
        for u in units
    ]
    return {
        "document": str(doc_path),
        "unit_count": len(units),
        "top_level_count": sum(1 for u in units if u.structural_role == "TOP_LEVEL"),
        "in_argument_count": sum(1 for u in units if u.structural_role == "IN_ARGUMENT"),
        "units": [asdict(u) for u in units],
        "stage2_prompts": prompts,
    }


# ---- Stage 1-3 item execution & Stage 4 selective adjudication ----------------------------------


def extract_item_units(item: dict[str, Any]) -> list[ClaimUnit]:
    """Extract Stage 1 ClaimUnits for either a brief-backed or statement/text bench item."""
    if item.get("brief") and item.get("files") and item.get("key", {}).get("path"):
        files_root = Path(item["files"])
        return extract_claim_units(files_root / item["key"]["path"], root=files_root)
    parts = [f"# Claim\n{str(item.get('statement') or '').strip()}\n"]
    cited = str(item.get("cited") or "").strip()
    if cited:
        parts.append("\nCITED: cited.md\n")
    parts.append(f"\n{item.get('text', '')}")
    doc_dir = Path(item["dir"]) if item.get("dir") else None
    files = {"cited.md": cited} if cited else None
    return extract_from_text(
        "".join(parts),
        doc_name=f"{item['id']}.md",
        files=files,
        doc_dir=doc_dir,
        root=doc_dir,
    )


def summarize_call_usage(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate cost, seconds, and token counts across raw model call results."""
    cost_usd = 0.0
    seconds = 0
    in_tok = 0
    out_tok = 0
    cache_tok = 0
    usage: dict[str, dict[str, int]] = {}
    for res in results:
        cost_usd += float(res.get("total_cost_usd") or 0.0)
        seconds += int(res.get("seconds") or 0)
        for model, m in (res.get("modelUsage") or {}).items():
            entry = usage.setdefault(
                model,
                {"input": 0, "output": 0, "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0},
            )
            i = int(m.get("inputTokens") or 0)
            o = int(m.get("outputTokens") or 0)
            cr = int(m.get("cacheReadInputTokens") or 0)
            c5 = int(m.get("cacheCreationEphemeral5mInputTokens") or 0)
            c1 = int(m.get("cacheCreationEphemeral1hInputTokens") or 0)
            cw_total = int(m.get("cacheCreationInputTokens") or 0)
            c5 += max(0, cw_total - (c5 + c1))
            entry["input"] += i
            entry["output"] += o
            entry["cache_read"] += cr
            entry["cache_write_5m"] += c5
            entry["cache_write_1h"] += c1
            in_tok += i
            out_tok += o
            cache_tok += cr + cw_total
    return {
        "cost_usd": round(cost_usd, 4),
        "seconds": seconds,
        "in_tokens": in_tok,
        "out_tokens": out_tok,
        "cache_tokens": cache_tok,
        "usage": usage,
    }


def format_findings_reply(findings: list[dict[str, Any]]) -> tuple[str, str, bool, bool]:
    """Synthesize a claim-auditor Verdict report from Stage 3/4 findings."""
    kept: list[dict[str, Any]] = []
    for f in findings:
        sev = (f.get("routed") or {}).get("severity")
        if sev in ("MAJOR", "MINOR"):
            kept.append(f)
    verdict_major = any((f.get("routed") or {}).get("severity") == "MAJOR" for f in kept)
    verdict_minor = any((f.get("routed") or {}).get("severity") == "MINOR" for f in kept)
    verdict = "OVER-CLAIMED" if verdict_major else "SOUND"
    ordered = [f for f in kept if (f.get("routed") or {}).get("severity") == "MAJOR"] + [
        f for f in kept if (f.get("routed") or {}).get("severity") == "MINOR"
    ]
    lines = [f"Verdict: {verdict}", ""]
    if not ordered:
        lines.append("- No verified defects found across extracted claim units.")
    else:
        for f in ordered:
            routed = f.get("routed") or {}
            parsed = f.get("parsed") or {}
            sev = str(routed.get("severity") or "MINOR").lower()
            reason = routed.get("reason") or "verified"
            expl = " ".join(str(parsed.get("explanation") or "").split())
            c_q = " ".join(str(parsed.get("claim_quote") or "").split())
            e_q = " ".join(str(parsed.get("evidence_quote") or "").split())
            lines.append(
                f'- {f.get("unit_id", "?")} ({f.get("title", "")}) [{f.get("check", "?")}/{reason}] — '
                f'{expl} (claim: "{c_q}"; evidence: "{e_q}") — {sev}'
            )
    return "\n".join(lines) + "\n", verdict, verdict_major, verdict_minor


def run_prescreen_item(
    item: dict[str, Any],
    call_fn: Callable[..., dict[str, Any]],
    model: str = DEFAULT_PRESCREEN_MODEL,
    effort: str = DEFAULT_EFFORT,
) -> dict[str, Any]:
    """Run Stage 1-3 A-H1 prescreening on one bench item using `call_fn`."""
    units = extract_item_units(item)
    evidence_source = "\n".join(
        [str(item.get("text") or ""), str(item.get("cited") or ""), str(item.get("statement") or "")]
    )
    findings: list[dict[str, Any]] = []
    call_results: list[dict[str, Any]] = []
    parse_errors = 0
    total_hits = 0
    verified_quotes = 0
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix=f"ah1-pre-{item['id']}-") as td:
        cwd = Path(td)
        for unit in units:
            for ck in checks_for_unit(unit):
                res = call_fn(
                    build_check_prompt(unit, ck),
                    cwd,
                    ["--model", model, "--tools", ""],
                    timeout=300,
                    effort=effort,
                )
                call_results.append(res)
                if res.get("error"):
                    errors.append(str(res["error"]))
                    continue
                try:
                    parsed = parse_json_reply(str(res.get("result") or ""))
                except (ValueError, json.JSONDecodeError):
                    parse_errors += 1
                    continue
                if not parsed.get("hit"):
                    continue
                total_hits += 1
                routed = route_severity(unit, parsed, evidence_source=evidence_source)
                repair_verdict: dict[str, Any] | None = None
                if routed.get("severity") == "ESCALATE":
                    rep_res = call_fn(
                        routed["repair_prompt"],
                        cwd,
                        ["--model", model, "--tools", ""],
                        timeout=300,
                        effort=effort,
                    )
                    call_results.append(rep_res)
                    if rep_res.get("error"):
                        errors.append(str(rep_res["error"]))
                    else:
                        try:
                            repair_verdict = parse_json_reply(str(rep_res.get("result") or ""))
                            routed = route_severity(
                                unit, parsed, evidence_source=evidence_source, repair_verdict=repair_verdict
                            )
                        except (ValueError, json.JSONDecodeError):
                            parse_errors += 1
                q_ok = bool(routed.get("verified"))
                if q_ok:
                    verified_quotes += 1
                findings.append(
                    {
                        "unit_id": unit.unit_id,
                        "title": unit.title,
                        "role": unit.structural_role,
                        "check": ck,
                        "parsed": parsed,
                        "quote_verified": q_ok,
                        "repair_verdict": repair_verdict,
                        "routed": routed,
                    }
                )

    usage_stats = summarize_call_usage(call_results)
    reply, verdict, verdict_major, verdict_minor = format_findings_reply(findings)
    key = item.get("key") or {}
    return {
        "item": item["id"],
        "local": bool(item.get("local")),
        "kind": key.get("kind"),
        "fix_needs_review": key.get("fix_needs_review"),
        "reviewer": "claim-auditor",
        "arm": "ah1-haiku",
        "run": 1,
        "verdict": verdict,
        "model": model,
        "effort": effort,
        "units": len(units),
        "calls": len(call_results),
        "seconds": usage_stats["seconds"],
        "cost_usd": usage_stats["cost_usd"],
        "in_tokens": usage_stats["in_tokens"],
        "out_tokens": usage_stats["out_tokens"],
        "cache_tokens": usage_stats["cache_tokens"],
        "usage": usage_stats["usage"],
        "total_hits": total_hits,
        "verified_quotes": verified_quotes,
        "parse_errors": parse_errors,
        "verdict_major": verdict_major,
        "verdict_minor": verdict_minor,
        "findings": findings,
        "reply": reply,
        "error": "; ".join(errors),
    }


def flagged_major_findings(row_or_findings: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the subset of findings routed as `MAJOR`."""
    findings = (
        row_or_findings
        if isinstance(row_or_findings, list)
        else (row_or_findings.get("findings") or [])
    )
    return [f for f in findings if (f.get("routed") or {}).get("severity") == "MAJOR"]


def is_flagged_major(row_or_findings: dict[str, Any] | list[dict[str, Any]]) -> bool:
    """Deterministically gate Stage 4: True iff Stage 3 left at least one `MAJOR` finding."""
    if isinstance(row_or_findings, list):
        return bool(flagged_major_findings(row_or_findings))
    if "findings" in row_or_findings and row_or_findings["findings"] is not None:
        return bool(flagged_major_findings(row_or_findings["findings"]))
    return bool(row_or_findings.get("verdict_major"))


def build_adjudication_prompt(
    item: dict[str, Any],
    units: list[ClaimUnit],
    major_findings: list[dict[str, Any]],
    *,
    full_context: bool = False,
    lock_top_level: bool = False,
) -> str:
    """Build the single-call Stage 4 adjudication prompt for one flagged item."""
    if not major_findings:
        raise ValueError("build_adjudication_prompt requires at least one MAJOR finding")
    unit_by_id = {u.unit_id: u for u in units}
    outline = next((u.doc_outline for u in units if u.doc_outline), "")

    seen_uids: list[str] = []
    for f in major_findings:
        uid = str(f.get("unit_id") or "")
        if uid and uid not in seen_uids:
            seen_uids.append(uid)
    flagged_set = set(seen_uids)

    selected_units: list[ClaimUnit] = (
        list(units) if full_context else [unit_by_id[uid] for uid in seen_uids if uid in unit_by_id]
    )
    unit_blocks: list[str] = []
    avoid_notes: list[str] = []
    for u in selected_units:
        for note in u.avoid_list_notes:
            if note not in avoid_notes:
                avoid_notes.append(note)
        ext_lines = "\n".join(
            f"  - [{e.get('source', '')}]: {e.get('quote', '')}" for e in u.evidence_extracts
        ) or "  - none"
        tag = f" [{'FLAGGED' if u.unit_id in flagged_set else 'CONTEXT'}]" if full_context else ""
        unit_blocks.append(
            f"### {u.unit_id}{tag} ({u.title}, role={u.structural_role}, lines {u.line_start}-{u.line_end}, "
            f"dependents={u.dependents})\n"
            f"UNIT TEXT:\n<<<\n{u.text}\n>>>\n"
            f"EVIDENCE EXTRACTS:\n{ext_lines}"
        )

    finding_blocks: list[str] = []
    for idx, f in enumerate(major_findings, 1):
        parsed = f.get("parsed") or {}
        routed = f.get("routed") or {}
        rep = f.get("repair_verdict") or {}
        rep_note = (
            f"\n  haiku_repair_sketch: {rep.get('repair_sketch', '')}"
            if rep.get("repair_sketch")
            else ""
        )
        finding_blocks.append(
            f"[{idx}] unit={f.get('unit_id', '?')} check={f.get('check', '?')} "
            f"stage3_reason={routed.get('reason', '?')}\n"
            f"  claim_quote: {parsed.get('claim_quote', '')}\n"
            f"  evidence_quote: {parsed.get('evidence_quote', '')}\n"
            f"  haiku_explanation: {parsed.get('explanation', '')}{rep_note}"
        )

    outline_sec = (
        f"DOCUMENT OUTLINE (cross-section context from the same file):\n{outline}\n\n"
        if outline
        else ""
    )
    avoid_sec = "\n".join(f"- {n}" for n in avoid_notes) or "- none"
    units_sec = "\n\n".join(unit_blocks) or "(no matching unit text available)"
    units_header = (
        "ALL CLAIM UNITS (flagged + surrounding context):" if full_context else "FLAGGED CLAIM UNITS:"
    )
    context_scope = (
        "DOCUMENT OUTLINE, ALL CLAIM UNITS (including CONTEXT sections), and EVIDENCE EXTRACTS"
        if full_context
        else "DOCUMENT OUTLINE, FLAGGED UNIT TEXTS, and EVIDENCE EXTRACTS"
    )
    top_level_rule = (
        "- TOP_LEVEL LOCK: Confirming any flaw or missing qualifier/hypothesis on a TOP_LEVEL "
        "unit MUST stay MAJOR (never downgrade confirmed TOP_LEVEL claim overstatements to MINOR; "
        "only rule REJECTED if the objection is factually wrong or already satisfied).\n"
        if lock_top_level
        else ""
    )
    findings_sec = "\n\n".join(finding_blocks)

    return (
        f"STAGE 4 ADJUDICATION for item `{item['id']}`\n"
        f"CLAIM: {str(item.get('statement') or '').strip() or '(see document outline)'}\n\n"
        "You are adjudicating candidate MAJOR objections raised by a fast prescreener.\n"
        f"Verify each objection yourself against the {context_scope} below; do NOT take the prescreener's claims at face value.\n\n"
        "ADJUDICATION RULES (Dec 2 hybrid severity bar):\n"
        "- REJECTED: the objection is factually wrong or a false alarm — e.g. it misreads a "
        "formula, number, set membership, or definition; it complains about an unexpanded external "
        "citation that is not contradicted; or it flags something the document/extracts already "
        "state or satisfy.\n"
        "- MINOR: the objection identifies a real local slip or under-explained detail AND you can "
        "state the complete fix in 1-2 local sentences from the supplied text/extracts without "
        "changing any downstream step, adding a hypothesis, missing a case needing a new argument, "
        "committing an unjustified limit/sum/integral exchange, glossing an explicit avoid-list "
        "exclusion, or overstating a TOP_LEVEL claim/scope/proof-strength.\n"
        "- MAJOR: the objection identifies a genuine mathematical error, contradiction, unsupported "
        "inference, omitted required hypothesis/qualifier on a TOP_LEVEL claim, avoid-list "
        "violation, downstream-impacting defect, or any real gap whose repair requires >2 sentences, "
        "a new argument/case, or review (if your ruling rests on an unstated 'standard argument' "
        "or 'remains true', rule MAJOR).\n"
        f"{top_level_rule}\n"
        f"{outline_sec}"
        f"QUALIFIERS / AVOID-LIST NOTES:\n{avoid_sec}\n\n"
        f"{units_header}\n{units_sec}\n\n"
        f"CANDIDATE MAJOR OBJECTIONS (rule on every index 1..{len(major_findings)}):\n"
        f"{findings_sec}\n\n"
        "Respond ONLY with a single flat JSON object matching:\n"
        f"{json.dumps(ADJUDICATION_SCHEMA, sort_keys=True)}"
    )


def parse_adjudication_reply(raw: str, expected_count: int) -> dict[int, dict[str, str]]:
    """Parse Stage 4 adjudication JSON into `{index: {'ruling': ..., 'rationale': ...}}`."""
    obj = parse_json_reply(raw)
    rulings_list = obj.get("rulings")
    if not isinstance(rulings_list, list) or not rulings_list:
        raise ValueError("adjudication reply missing non-empty 'rulings' list")
    out: dict[int, dict[str, str]] = {}
    for entry in rulings_list:
        if not isinstance(entry, dict):
            raise ValueError("each ruling entry must be an object")
        idx = int(entry.get("index"))
        if idx < 1 or idx > expected_count:
            raise ValueError(f"ruling index {idx} out of range 1..{expected_count}")
        ruling = str(entry.get("ruling") or "").strip().upper()
        if ruling not in ("MAJOR", "MINOR", "REJECTED"):
            raise ValueError(f"invalid ruling {ruling!r}; expected MAJOR, MINOR, or REJECTED")
        rationale = " ".join(str(entry.get("rationale") or "").split())
        out[idx] = {"ruling": ruling, "rationale": rationale}
    return out


def apply_adjudication(
    findings: list[dict[str, Any]],
    rulings: dict[int, dict[str, str]],
    *,
    lock_top_level: bool = False,
    unit_roles: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Apply Stage 4 rulings to a copy of `findings`; omitted rulings stay MAJOR."""
    updated = copy.deepcopy(findings)
    counts = {"total_flagged": 0, "kept_major": 0, "downgraded_minor": 0, "rejected": 0}
    major_idx = 0
    for f in updated:
        routed = f.get("routed") or {}
        if routed.get("severity") != "MAJOR":
            continue
        major_idx += 1
        counts["total_flagged"] += 1
        r = rulings.get(major_idx, {"ruling": "MAJOR", "rationale": "omitted_from_adjudication"})
        verdict_word = r["ruling"]
        uid = str(f.get("unit_id") or "")
        role = str(f.get("structural_role") or f.get("role") or (unit_roles or {}).get(uid, ""))
        f["adjudication"] = dict(r)
        orig_reason = str(routed.get("reason") or "verified")
        if verdict_word == "MAJOR":
            counts["kept_major"] += 1
        elif verdict_word == "MINOR" and lock_top_level and role == "TOP_LEVEL":
            counts["kept_major"] += 1
            f["adjudication"]["locked"] = True
            routed["reason"] = f"top_level_locked:{orig_reason}"
        elif verdict_word == "MINOR":
            counts["downgraded_minor"] += 1
            routed["severity"] = "MINOR"
            routed["adjudicated_from"] = orig_reason
            routed["reason"] = f"adjudicated_minor:{orig_reason}"
        else:
            counts["rejected"] += 1
            routed["severity"] = "REJECTED"
            routed["adjudicated_from"] = orig_reason
            routed["reason"] = f"adjudicated_rejected:{orig_reason}"
        f["routed"] = routed
    return updated, counts


def adjudicate_item(
    item: dict[str, Any],
    prescreen_row: dict[str, Any],
    call_fn: Callable[..., dict[str, Any]],
    model: str = DEFAULT_ADJUDICATOR_MODEL,
    effort: str = DEFAULT_EFFORT,
    *,
    full_context: bool = False,
    lock_top_level: bool = False,
) -> dict[str, Any]:
    """Run Stage 4 selective adjudication on one prescreened item (no-op if not flagged MAJOR)."""
    findings = prescreen_row.get("findings") or []
    major_findings = flagged_major_findings(findings)
    base_record = {
        "item": item["id"],
        "run": prescreen_row.get("run", 1),
        "kind": (item.get("key") or {}).get("kind", prescreen_row.get("kind")),
        "fix_needs_review": (item.get("key") or {}).get(
            "fix_needs_review", prescreen_row.get("fix_needs_review")
        ),
        "adjudicator": model,
        "adjudicator_effort": effort,
        "full_context": full_context,
        "lock_top_level": lock_top_level,
    }
    if not is_flagged_major(prescreen_row) or not major_findings:
        return {
            **base_record,
            "stage4_escalated": False,
            "stage4_calls": 0,
            "stage4_seconds": 0,
            "stage4_cost_usd": 0.0,
            "stage4_in_tokens": 0,
            "stage4_out_tokens": 0,
            "stage4_cache_tokens": 0,
            "stage4_usage": {},
            "stage4_parse_errors": 0,
            "rulings": {},
            "rulings_summary": {
                "total_flagged": 0,
                "kept_major": 0,
                "downgraded_minor": 0,
                "rejected": 0,
            },
            "verdict": prescreen_row.get("verdict", "SOUND"),
            "verdict_major": False,
            "verdict_minor": bool(prescreen_row.get("verdict_minor")),
            "findings": copy.deepcopy(findings),
            "reply": None,
            "reply_changed": False,
            "error": "",
        }

    units = extract_item_units(item)
    unit_roles = {u.unit_id: u.structural_role for u in units}
    prompt = build_adjudication_prompt(
        item,
        units,
        major_findings,
        full_context=full_context,
        lock_top_level=lock_top_level,
    )
    with tempfile.TemporaryDirectory(prefix=f"ah1-adj-{item['id']}-") as td:
        res = call_fn(
            prompt,
            Path(td),
            ["--model", model, "--tools", ""],
            timeout=600,
            effort=effort,
        )
    usage_stats = summarize_call_usage([res])
    raw_reply = str(res.get("result") or "")
    err = str(res.get("error") or "")
    parse_err = 0
    rulings: dict[int, dict[str, str]] = {}
    if not err:
        try:
            rulings = parse_adjudication_reply(raw_reply, len(major_findings))
        except (ValueError, json.JSONDecodeError) as exc:
            parse_err = 1
            err = f"adjudication parse error: {exc}"
    updated_findings, counts = apply_adjudication(
        findings,
        rulings,
        lock_top_level=lock_top_level,
        unit_roles=unit_roles,
    )
    reply, verdict, verdict_major, verdict_minor = format_findings_reply(updated_findings)
    reply_changed = bool(counts["downgraded_minor"] or counts["rejected"])
    return {
        **base_record,
        "stage4_escalated": True,
        "stage4_calls": 1,
        "stage4_seconds": usage_stats["seconds"],
        "stage4_cost_usd": usage_stats["cost_usd"],
        "stage4_in_tokens": usage_stats["in_tokens"],
        "stage4_out_tokens": usage_stats["out_tokens"],
        "stage4_cache_tokens": usage_stats["cache_tokens"],
        "stage4_usage": usage_stats["usage"],
        "stage4_parse_errors": parse_err,
        "rulings": {str(k): v for k, v in sorted(rulings.items())},
        "rulings_summary": counts,
        "verdict": verdict,
        "verdict_major": verdict_major,
        "verdict_minor": verdict_minor,
        "findings": updated_findings,
        "reply": reply,
        "reply_changed": reply_changed,
        "raw_adjudication": raw_reply,
        "error": err,
    }


def merge_stage4_rows(
    prescreen_rows: list[dict[str, Any]],
    adj_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Combine Stage 1-3 prescreen rows with sparse Stage 4 adjudication rows deterministically."""
    adj_by_key = {(r["item"], r.get("run", 1)): r for r in adj_rows}
    merged: list[dict[str, Any]] = []
    for pre in prescreen_rows:
        key = (pre["item"], pre.get("run", 1))
        adj = adj_by_key.get(key)
        pre_cost = float(pre.get("cost_usd") or 0.0)
        pre_secs = int(pre.get("seconds") or 0)
        if adj and adj.get("stage4_escalated"):
            s4_cost = float(adj.get("stage4_cost_usd") or 0.0)
            s4_secs = int(adj.get("stage4_seconds") or 0)
            row = {
                "item": pre["item"],
                "run": pre.get("run", 1),
                "kind": pre.get("kind"),
                "fix_needs_review": pre.get("fix_needs_review"),
                "stage4_escalated": True,
                "prescreen_verdict": pre.get("verdict"),
                "prescreen_class": pre.get("class"),
                "prescreen_major": bool(is_flagged_major(pre)),
                "verdict": adj.get("verdict", pre.get("verdict")),
                "verdict_major": bool(adj.get("verdict_major")),
                "verdict_minor": bool(adj.get("verdict_minor")),
                "class": adj.get("class", pre.get("class")),
                "why": adj.get("why", pre.get("why")),
                "prescreen_cost_usd": round(pre_cost, 4),
                "stage4_cost_usd": round(s4_cost, 4),
                "combined_cost_usd": round(pre_cost + s4_cost, 4),
                "prescreen_seconds": pre_secs,
                "stage4_seconds": s4_secs,
                "combined_seconds": pre_secs + s4_secs,
                "rulings_summary": adj.get(
                    "rulings_summary",
                    {"total_flagged": 0, "kept_major": 0, "downgraded_minor": 0, "rejected": 0},
                ),
                "reply_changed": bool(adj.get("reply_changed")),
                "error": adj.get("error") or pre.get("error") or "",
            }
        else:
            row = {
                "item": pre["item"],
                "run": pre.get("run", 1),
                "kind": pre.get("kind"),
                "fix_needs_review": pre.get("fix_needs_review"),
                "stage4_escalated": False,
                "prescreen_verdict": pre.get("verdict"),
                "prescreen_class": pre.get("class"),
                "prescreen_major": bool(is_flagged_major(pre)),
                "verdict": pre.get("verdict"),
                "verdict_major": bool(pre.get("verdict_major")),
                "verdict_minor": bool(pre.get("verdict_minor")),
                "class": pre.get("class"),
                "why": pre.get("why"),
                "prescreen_cost_usd": round(pre_cost, 4),
                "stage4_cost_usd": 0.0,
                "combined_cost_usd": round(pre_cost, 4),
                "prescreen_seconds": pre_secs,
                "stage4_seconds": 0,
                "combined_seconds": pre_secs,
                "rulings_summary": {
                    "total_flagged": 0,
                    "kept_major": 0,
                    "downgraded_minor": 0,
                    "rejected": 0,
                },
                "reply_changed": False,
                "error": pre.get("error") or "",
            }
        merged.append(row)
    return merged


def summarize_stage4(combined_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute exact Stage 4 recall, calibration, control-FA, and cost summary metrics."""
    total = len(combined_rows)
    escalated = sum(1 for r in combined_rows if r.get("stage4_escalated"))
    major_rows = [r for r in combined_rows if r.get("kind") == "flawed" and r.get("fix_needs_review") is True]
    minor_rows = [r for r in combined_rows if r.get("kind") == "flawed" and r.get("fix_needs_review") is False]
    flawed_rows = [r for r in combined_rows if r.get("kind") == "flawed"]
    control_rows = [r for r in combined_rows if r.get("kind") == "control"]

    pre_cost = round(sum(float(r.get("prescreen_cost_usd") or 0.0) for r in combined_rows), 4)
    s4_cost = round(sum(float(r.get("stage4_cost_usd") or 0.0) for r in combined_rows), 4)
    comb_cost = round(pre_cost + s4_cost, 4)

    ruling_totals = {"total_flagged": 0, "kept_major": 0, "downgraded_minor": 0, "rejected": 0}
    for r in combined_rows:
        rs = r.get("rulings_summary") or {}
        for k in ruling_totals:
            ruling_totals[k] += int(rs.get(k) or 0)

    return {
        "total_items": total,
        "escalated_items": escalated,
        "skipped_items": total - escalated,
        "escalation_rate": round(escalated / total, 4) if total else 0.0,
        "flawed_total": len(flawed_rows),
        "flawed_keyed": sum(1 for r in flawed_rows if r.get("class") == "keyed"),
        "flawed_keyed_noted": sum(1 for r in flawed_rows if r.get("class") in ("keyed", "noted")),
        "major_total": len(major_rows),
        "major_keyed": sum(1 for r in major_rows if r.get("class") == "keyed"),
        "major_noted": sum(1 for r in major_rows if r.get("class") == "noted"),
        "major_keyed_noted": sum(1 for r in major_rows if r.get("class") in ("keyed", "noted")),
        "major_other": sum(1 for r in major_rows if r.get("class") == "other"),
        "major_pass": sum(1 for r in major_rows if r.get("class") in ("pass", "seen")),
        "minor_total": len(minor_rows),
        "minor_keyed": sum(1 for r in minor_rows if r.get("class") == "keyed"),
        "minor_noted": sum(1 for r in minor_rows if r.get("class") == "noted"),
        "minor_seen": sum(1 for r in minor_rows if r.get("class") == "seen"),
        "minor_other": sum(1 for r in minor_rows if r.get("class") == "other"),
        "minor_pass": sum(1 for r in minor_rows if r.get("class") == "pass"),
        "control_total": len(control_rows),
        "control_fa": sum(1 for r in control_rows if r.get("class") in _CONTROL_FA_CLASSES),
        "control_wrong": sum(1 for r in control_rows if r.get("class") == "wrong"),
        "control_gap": sum(1 for r in control_rows if r.get("class") == "gap"),
        "control_minor_only": sum(1 for r in control_rows if r.get("class") == "minor-only"),
        "control_pass": sum(1 for r in control_rows if r.get("class") == "pass"),
        "control_uncited": sum(1 for r in control_rows if r.get("class") == "uncited"),
        "control_known_slip": sum(1 for r in control_rows if r.get("class") == "known-slip"),
        "prescreen_cost_usd": pre_cost,
        "adjudication_cost_usd": s4_cost,
        "combined_cost_usd": comb_cost,
        "cost_per_item_usd": round(comb_cost / total, 4) if total else 0.0,
        "prescreen_seconds": sum(int(r.get("prescreen_seconds") or 0) for r in combined_rows),
        "adjudication_seconds": sum(int(r.get("stage4_seconds") or 0) for r in combined_rows),
        "combined_seconds": sum(int(r.get("combined_seconds") or 0) for r in combined_rows),
        "rulings": ruling_totals,
    }


def _classify_reply_with_bench(
    bench_mod: Any,
    item: dict[str, Any],
    reply: str,
    verdict: str,
    verdict_major: bool,
    grader: str,
    grader_backend: str,
    grader_effort: str,
) -> dict[str, Any]:
    """Grade one synthesized reply via `bench.py` without invoking the grader on clean controls."""
    bench_mod.GRADER_BACKEND = grader_backend
    bench_mod.GRADER_EFFORT = grader_effort
    kind = (item.get("key") or {}).get("kind")
    passed = verdict == "SOUND"
    if kind == "control":
        if passed:
            return {"class": "pass", "why": "SOUND"}
        if not verdict_major:
            return {"class": "minor-only", "why": "no MAJOR findings"}
        return bench_mod.grade_control(item, reply, grader)
    if passed and "- No verified defects found" in reply:
        return {"class": "pass", "why": "SOUND (no defects)"}
    return bench_mod.split_named(bench_mod.grade(item, reply, grader), passed)


def _load_bench_module() -> Any:
    bench_dir = Path(__file__).resolve().parent
    if str(bench_dir) not in sys.path:
        sys.path.insert(0, str(bench_dir))
    import bench as bench_mod  # noqa: E402

    return bench_mod


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_prescreen_sweep(
    items_dir: Path,
    out_dir: Path,
    model: str = DEFAULT_PRESCREEN_MODEL,
    effort: str = DEFAULT_EFFORT,
    backend: str = "claude",
    grader: str = DEFAULT_GRADER,
    grader_backend: str = DEFAULT_GRADER_BACKEND,
    grader_effort: str = DEFAULT_GRADER_EFFORT,
    only: set[str] | None = None,
    skip_done: bool = False,
) -> list[dict[str, Any]]:
    """Run A-H1 v4 Stages 1-3 + grading over `items_dir`, saving replies and `results.jsonl`."""
    bench_mod = _load_bench_module()
    bench_mod.BACKEND = backend
    items = [it for it in bench_mod.load_items([items_dir]) if not only or it["id"] in only]
    out_dir.mkdir(parents=True, exist_ok=True)
    replies_dir = out_dir / "replies"
    replies_dir.mkdir(parents=True, exist_ok=True)
    res_path = out_dir / "results.jsonl"

    done_rows: dict[str, dict[str, Any]] = {}
    if skip_done and res_path.exists():
        for r in _load_jsonl(res_path):
            if not r.get("error"):
                done_rows[r["item"]] = r

    rows: list[dict[str, Any]] = []
    with open(res_path, "w" if not skip_done else "a", encoding="utf-8") as fh:
        if skip_done and done_rows:
            rows.extend(done_rows.values())
        for item in items:
            if item["id"] in done_rows:
                continue
            row = run_prescreen_item(item, bench_mod.call_llm, model=model, effort=effort)
            row["backend"] = backend
            row["grader"] = grader
            row["grader_backend"] = grader_backend
            row["grader_effort"] = grader_effort
            reply_text = row.pop("reply")
            (replies_dir / f"{item['id']}.reply.md").write_text(reply_text, encoding="utf-8")
            grade_res = _classify_reply_with_bench(
                bench_mod,
                item,
                reply_text,
                row["verdict"],
                row["verdict_major"],
                grader,
                grader_backend,
                grader_effort,
            )
            row["class"] = grade_res.get("class")
            row["why"] = grade_res.get("why")
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            rows.append(row)
            print(
                f"{row['item']}: {row['verdict']} {row['class']} "
                f"(units={row['units']}, hits={row['total_hits']}, ${row['cost_usd']:.4f}, {row['seconds']}s)",
                flush=True,
            )
    return rows


def run_stage4_sweep(
    prescreen_jsonl: Path,
    items_dir: Path,
    out_dir: Path,
    model: str = DEFAULT_ADJUDICATOR_MODEL,
    effort: str = DEFAULT_EFFORT,
    backend: str = "claude",
    grader: str = DEFAULT_GRADER,
    grader_backend: str = DEFAULT_GRADER_BACKEND,
    grader_effort: str = DEFAULT_GRADER_EFFORT,
    only: set[str] | None = None,
    *,
    full_context: bool = False,
    lock_top_level: bool = False,
) -> dict[str, Any]:
    """Run Stage 4 selective adjudication ONLY on `MAJOR`-flagged rows from `prescreen_jsonl`."""
    bench_mod = _load_bench_module()
    bench_mod.BACKEND = backend
    items = {it["id"]: it for it in bench_mod.load_items([items_dir])}
    pre_rows = _load_jsonl(prescreen_jsonl)
    if only:
        pre_rows = [r for r in pre_rows if r["item"] in only]

    out_dir.mkdir(parents=True, exist_ok=True)
    adj_dir = out_dir / "adjudications"
    replies_dir = out_dir / "stage4_replies"
    adj_dir.mkdir(parents=True, exist_ok=True)
    replies_dir.mkdir(parents=True, exist_ok=True)
    adj_jsonl = out_dir / "adjudication_results.jsonl"
    comb_jsonl = out_dir / "combined_results.jsonl"

    adj_rows: list[dict[str, Any]] = []
    with open(adj_jsonl, "w", encoding="utf-8") as fh:
        for pre in pre_rows:
            item_id = pre["item"]
            if item_id not in items:
                raise KeyError(f"item {item_id!r} from {prescreen_jsonl} not found in {items_dir}")
            item = items[item_id]
            adj = adjudicate_item(
                item,
                pre,
                bench_mod.call_llm,
                model=model,
                effort=effort,
                full_context=full_context,
                lock_top_level=lock_top_level,
            )
            if adj["stage4_escalated"]:
                reply_text = adj.get("reply") or ""
                (replies_dir / f"{item_id}.reply.md").write_text(reply_text, encoding="utf-8")
                if adj.get("reply_changed"):
                    grade_res = _classify_reply_with_bench(
                        bench_mod,
                        item,
                        reply_text,
                        adj["verdict"],
                        adj["verdict_major"],
                        grader,
                        grader_backend,
                        grader_effort,
                    )
                    adj["class"] = grade_res.get("class")
                    adj["why"] = grade_res.get("why")
                    adj["reused_prescreen_grade"] = False
                else:
                    adj["class"] = pre.get("class")
                    adj["why"] = pre.get("why")
                    adj["reused_prescreen_grade"] = True
                (adj_dir / f"{item_id}.json").write_text(json.dumps(adj, indent=2) + "\n", encoding="utf-8")
                print(
                    f"{item_id} [escalated]: {pre.get('verdict')}/{pre.get('class')} -> "
                    f"{adj['verdict']}/{adj['class']} (rulings={adj['rulings_summary']}, "
                    f"+${adj['stage4_cost_usd']:.4f}, {adj['stage4_seconds']}s)",
                    flush=True,
                )
            else:
                adj["class"] = pre.get("class")
                adj["why"] = pre.get("why")
                print(f"{item_id} [skipped]: {pre.get('verdict')}/{pre.get('class')} ($0.0000)", flush=True)
            adj_save = {k: v for k, v in adj.items() if k != "reply"}
            fh.write(json.dumps(adj_save) + "\n")
            fh.flush()
            adj_rows.append(adj_save)

    merged = merge_stage4_rows(pre_rows, adj_rows)
    comb_jsonl.write_text("".join(json.dumps(r) + "\n" for r in merged), encoding="utf-8")
    summary = summarize_stage4(merged)
    (out_dir / "stage4_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return {"summary": summary, "rows": merged}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A-H1 split-judgment Stage 1-4 pipeline")
    ap.add_argument("--dry-run", metavar="DOC", help="Extract claim units and build prompts with zero model calls")
    ap.add_argument("--prescreen", action="store_true", help="Run Stage 1-3 prescreen on --items-dir")
    ap.add_argument("--adjudicate", action="store_true", help="Run Stage 4 selective adjudication on MAJOR-flagged rows")
    ap.add_argument("--report-stage4", action="store_true", help="Summarize Stage 4 metrics from saved JSONL files")
    ap.add_argument("--root", metavar="DIR", help="Optional project root for resolving local file references")
    ap.add_argument("--items-dir", metavar="DIR", help="Bench items directory")
    ap.add_argument("--prescreen-jsonl", metavar="FILE", help="Saved Stage 1-3 results.jsonl")
    ap.add_argument("--adjudicate-jsonl", metavar="FILE", help="Saved Stage 4 adjudication_results.jsonl")
    ap.add_argument("--out", metavar="DIR", help="Output directory for raw Stage 1-4 artifacts")
    ap.add_argument("--model", help="Model override for prescreen or Stage 4 adjudicator")
    ap.add_argument("--effort", default=DEFAULT_EFFORT, help="Model effort level (default: high)")
    ap.add_argument("--backend", choices=("claude", "antigravity"), default="claude")
    ap.add_argument("--grader", default=DEFAULT_GRADER)
    ap.add_argument("--grader-backend", choices=("claude", "antigravity"), default=DEFAULT_GRADER_BACKEND)
    ap.add_argument("--grader-effort", default=DEFAULT_GRADER_EFFORT)
    ap.add_argument("--only", nargs="*", help="Optional subset of item IDs")
    ap.add_argument("--skip-done", action="store_true", help="Skip already completed items in --out/results.jsonl")
    ap.add_argument("--full-context", action="store_true", help="Include unflagged ClaimUnits as [CONTEXT] in Stage 4")
    ap.add_argument("--lock-top-level", action="store_true", help="Prevent Stage 4 MINOR downgrades on TOP_LEVEL claims")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    args = ap.parse_args(argv)

    modes = sum(bool(x) for x in (args.dry_run, args.prescreen, args.adjudicate, args.report_stage4))
    if modes != 1:
        ap.error("specify exactly one of --dry-run, --prescreen, --adjudicate, or --report-stage4")

    if args.dry_run:
        doc = Path(args.dry_run)
        if not doc.is_file():
            ap.error(f"document not found: {doc}")
        root = Path(args.root) if args.root else None
        report = dry_run_document(doc, root=root)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"A-H1 dry-run: {doc} -> {report['unit_count']} units "
                f"({report['top_level_count']} TOP_LEVEL, {report['in_argument_count']} IN_ARGUMENT)"
            )
            for u in report["units"]:
                print(
                    f"  - {u['unit_id']} [{u['structural_role']}] {u['title']} "
                    f"(L{u['line_start']}-{u['line_end']}, extracts={len(u['evidence_extracts'])}, "
                    f"dependents={u['dependents']})"
                )
        return 0

    if args.prescreen:
        if not (args.items_dir and args.out):
            ap.error("--prescreen requires --items-dir and --out")
        run_prescreen_sweep(
            Path(args.items_dir),
            Path(args.out),
            model=args.model or DEFAULT_PRESCREEN_MODEL,
            effort=args.effort,
            backend=args.backend,
            grader=args.grader,
            grader_backend=args.grader_backend,
            grader_effort=args.grader_effort,
            only=set(args.only) if args.only else None,
            skip_done=args.skip_done,
        )
        return 0

    if args.adjudicate:
        if not (args.prescreen_jsonl and args.items_dir and args.out):
            ap.error("--adjudicate requires --prescreen-jsonl, --items-dir, and --out")
        res = run_stage4_sweep(
            Path(args.prescreen_jsonl),
            Path(args.items_dir),
            Path(args.out),
            model=args.model or DEFAULT_ADJUDICATOR_MODEL,
            effort=args.effort,
            backend=args.backend,
            grader=args.grader,
            grader_backend=args.grader_backend,
            grader_effort=args.grader_effort,
            only=set(args.only) if args.only else None,
            full_context=args.full_context,
            lock_top_level=args.lock_top_level,
        )
        if args.json:
            print(json.dumps(res["summary"], indent=2))
        else:
            s = res["summary"]
            print(
                f"Stage 4 summary: escalated {s['escalated_items']}/{s['total_items']} "
                f"| major keyed={s['major_keyed']}/{s['major_total']} (k+n={s['major_keyed_noted']}/{s['major_total']}) "
                f"| ctrl FA={s['control_fa']}/{s['control_total']} "
                f"| cost=${s['combined_cost_usd']:.4f} (pre=${s['prescreen_cost_usd']:.4f} + adj=${s['adjudication_cost_usd']:.4f})"
            )
        return 0

    if not (args.prescreen_jsonl and args.adjudicate_jsonl):
        ap.error("--report-stage4 requires --prescreen-jsonl and --adjudicate-jsonl")
    merged = merge_stage4_rows(_load_jsonl(Path(args.prescreen_jsonl)), _load_jsonl(Path(args.adjudicate_jsonl)))
    summary = summarize_stage4(merged)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"Stage 4 summary: escalated {summary['escalated_items']}/{summary['total_items']} "
            f"| major keyed={summary['major_keyed']}/{summary['major_total']} "
            f"| ctrl FA={summary['control_fa']}/{summary['control_total']} "
            f"| combined=${summary['combined_cost_usd']:.4f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
