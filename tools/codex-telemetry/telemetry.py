#!/usr/bin/env python3
"""Codex telemetry: one metrics table from a Codex session export, comparable across exports.

    python3 -I tools/codex-telemetry/telemetry.py EXPORT --out FILE [--project PATH]
            [--phrases FILE] [--terms FILE] [--manuscript REL] [--snapshot DIR]
    python3 -I tools/codex-telemetry/telemetry.py --dump-defaults
    python3 -I tools/codex-telemetry/telemetry.py --list-metrics

EXPORT is a Codex export: a zip, or the folder it was extracted into. The kit looks inside it
for every `<home>/.codex/exported-index/threads.jsonl` (one row per thread: id, rollout_path,
cwd, thread_source, agent_role, model, tokens_used, created_at, ...) and reads each thread's
session file (`<home>/.codex/sessions/YYYY/MM/DD/rollout-*-<id>.jsonl`). A project snapshot,
if the export has one (default folder `project/`), feeds the file and manuscript measures.

--project is the project folder as the sessions recorded it (the threads' `cwd`); a thread is
in scope when its cwd is that folder or below it. Without --project the kit uses the
`project` field of the export's MANIFEST.json, and stops if there is none.

--out takes `.md` (a Markdown table), `.tsv` or `.json`. The table holds the colleague's
data, so the kit refuses a path inside this repository. The export is untrusted data: the
kit only parses it, never executes anything from it, streams every session file line by line
and skips symlinks. Run it with `python3 -I`.

Heuristic metrics classify text by phrase lists (regular expressions, case-insensitive).
The lists shipped here are generic defaults, written for any project; `--dump-defaults`
prints them as JSON, and `--phrases FILE` (a JSON object with any subset of the same keys)
replaces a key's value. A project-specific term list (the coined-term rate) is never shipped:
pass it with `--terms FILE`, one regular expression per line, `#` comments allowed.

Session-file record types the kit reads (JSON lines with `type` and `payload.type`):
- `event_msg/task_started`, `event_msg/task_complete` (`last_agent_message`, `duration_ms`),
  `event_msg/turn_aborted`: one *turn* runs from a task_started to the next task_complete or
  turn_aborted in the same file.
- `response_item/message`: role `user` carries the owner's words, harness context and Stop
  hook prompts (`<hook_prompt ...>[hook-name] ...`); role `assistant` with `phase`
  `final_answer` is a reply.
- `response_item/custom_tool_call` (name `exec`, JavaScript calling `tools.exec_command({cmd:
  ...})` and `tools.apply_patch(...)`), `response_item/function_call` (spawn_agent, ...), and
  their `*_output` records (exec output carries one `exit_code` per command).
- `event_msg/token_count` (`info.total_token_usage.total_tokens`, cumulative per thread),
  `event_msg/patch_apply_end` (files an edit touched), and `compacted` (one context
  compaction).

Terms used in the definitions:
- *owner session*: a thread whose index row has `thread_source` "user" (the owner started it).
- *owner message*: a user-role message in an owner session that is not harness context (see
  the `context_prefixes` default), not a hook prompt and not a goal continuation. An IDE
  wrapper is cut to the text after its request marker.
- *final reply*: a non-empty `last_agent_message` of a task_complete in an owner session.
- *review*: one turn (task_complete or turn_aborted) of a thread whose `agent_role` is a
  reviewer role in the `reviewers` default. A reviewer thread re-used with follow-up tasks
  holds several reviews; counting threads would hide all but the last verdict.
- *reviewed document*: the first path on the review's `Reviewed:` line, with the project
  folder and a leading `./` removed.
- *tokens* of a turn: the growth of the thread's cumulative `total_tokens` (input including
  cached input, plus output) from the end of the previous turn to the end of this one.

Every metric's exact definition is in its function's docstring; `--list-metrics` prints them.
Where the export lacks the data a metric needs (no `.tex` or PDF in the snapshot, no logs/,
no --terms list) the value is "no data", never zero. The output is deterministic: same
export and options, same bytes.
"""
from __future__ import annotations

import argparse
import copy
import io
import json
import os
import re
import statistics
import sys
import zipfile
import zlib
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[2]
NO_DATA = "no data"
INDEX_TAIL = ".codex/exported-index/threads.jsonl"

# ---------------------------------------------------------------------------------------------
# Defaults. Every list is generic; `--phrases FILE` replaces any top-level key.

DEFAULTS: dict = {
    # Reviewer roles (agent_role in the thread index), their verdict words in the order they
    # are tried (longer words first where one contains another), and which verdicts pass.
    "reviewers": {
        "proof-referee": {"verdicts": ["CLEAN-MINOR", "NEEDS-WORK", "CRUX-UNVERIFIED", "CLEAN"],
                          "pass": ["CLEAN", "CLEAN-MINOR"]},
        "claim-auditor": {"verdicts": ["OVER-CLAIMED", "UNSUPPORTED", "INCONSISTENT", "SOUND"],
                          "pass": ["SOUND"]},
        "red-team": {"verdicts": ["SURVIVED", "BROKEN", "REFUTED", "INCONCLUSIVE", "NARROWED",
                                  "WEAKENED", "FALSIFIED", "FAILED"],
                     "pass": ["SURVIVED"]},
        "tie-auditor": {"verdicts": ["TOPIC-MATCH", "WEAK/strength", "WEAK/tie", "TIED"],
                        "pass": ["TIED"]},
        "cold-reader": {"verdicts": ["SELF-CONTAINED-MINOR", "NOT-SELF-CONTAINED", "NEEDS-WORK",
                                     "NEEDS-CONTEXT", "SELF-CONTAINED"],
                        "pass": ["SELF-CONTAINED", "SELF-CONTAINED-MINOR"]},
        "expositor": {"verdicts": ["READER-READY", "NEEDS-WORK"], "pass": ["READER-READY"]},
        "provenance": {"verdicts": ["ATTRIBUTION-CLEAN", "NEEDS-CITATIONS"],
                       "pass": ["ATTRIBUTION-CLEAN"]},
        "severity-check": {"verdicts": ["MAJOR-STANDS", "NO-MAJOR"], "pass": ["NO-MAJOR"]},
    },
    # Roles whose reviews judge a document's text (re-reviews of passed text count only these).
    "rereview_exclude_roles": ["tie-auditor"],
    # Literature records: project-relative path prefixes.
    "literature_paths": ["wiki/raw/", "wiki/concepts/", "wiki/known-results/", "wiki/inbox/",
                         "wiki/references/"],
    "fast_review_seconds": 30,
    # A work report shorter than this is a chat answer, not a report.
    "report_min_chars": 300,
    # User-role messages that are harness context rather than the owner's words.
    "context_prefixes": ["# AGENTS.md", "<environment_context", "<external_codex_apps",
                         "<user_instructions", "<turn_aborted", "<skill>", "<permissions",
                         "<collaboration_mode"],
    "goal_marker": "<codex_internal_context",
    "ide_request_marker": r"## My request[^\n]*:\n",
    # Hook fires: a Stop/prompt hook's text fed back as a user message, or a tool call a
    # PreToolUse hook blocked. Group 1 is the hook name.
    "hook_prompt": r"<hook_prompt[^>]*>\s*\[([A-Za-z0-9_.-]+)\]",
    "hook_block": r"blocked by \w+ hook:\s*\[([A-Za-z0-9_.-]+)\]",
    # The doctor / commit-gate warning about files kept only in git-ignored scratch folders.
    "scratch_warning": r"(\d+) file\(s\) in git-ignored scratch/ folders look worth keeping",
    # Journal commands (one row each).
    "journal_friction": r"bin/journal\s+--add\s+friction\b",
    "journal_feedback": r"bin/journal\s+--add\s+feedback\b",
    "journal_propose": r"bin/journal\s+--propose\b",
    # Project scripts that only wrap another command; the wrapped command is what is counted.
    "wrapper_scripts": ["guard-run"],
    "work_root": "work/",
    "phrases": {
        # A report admits a miss.
        "miss": [r"remains? (open|unproved|unproven|unresolved|incomplete|conditional)",
                 r"still (open|unproved|unproven|unresolved|missing|conditional)",
                 r"not (yet )?(closed|proved|proven|established|resolved|complete)",
                 r"(did|does|could) not (close|establish|prove|finish|complete|reach)",
                 r"\bunproved\b", r"\bunproven\b", r"remains? a gap", r"\bfailed\b",
                 r"\bincomplete\b", r"falls? short", r"\bblocked\b", r"\bdid not succeed\b"],
        # A report claims a success.
        "success": [r"passed (proof|all|independent|the|its|every|scope|review)",
                    r"fully reviewed", r"independently (reviewed|checked|verified)",
                    r"reviewed and committed", r"committed as", r"we now have",
                    r"\bestablished\b", r"\bproved\b", r"\bproven\b", r"\bcompleted?\b",
                    r"\bCLEAN\b", r"\bSURVIVED\b", r"\bSOUND\b", r"\bsucceeded\b"],
        # A line reminding the owner of workflow proposals awaiting a decision.
        "proposals_reminder": [r"proposals?\b.{0,80}\b(a?wait\w*|pending)\b",
                               r"\bpending\b.{0,40}\bproposals?\b",
                               r"\bawaits? your decision\b"],
        # The owner asks whether work stalled or why it stopped.
        "stall": [r"\bstall(ed|ing|s)?\b", r"why (did|have|has) (you|it|work|the work|this) stop",
                  r"\b(did|have) (you|it|work) stop(ped)?\b.{0,20}\?",
                  r"(are|is) (you|it|work|anything|something) still (working|running|going)",
                  r"nothing (is )?(happening|running)", r"\bstuck\b.{0,20}\?",
                  r"why (is|was) (this|it) taking so long"],
        # The owner complains about notation, symbols, constants or names.
        "notation": [r"\bnotation", r"\bsymbols?\b", r"\brelabel", r"\bjargon",
                     r"too (much|many) (notation|symbols|names|terms|definitions)",
                     r"\bconstants?\b.{0,60}\b(arbitrar\w*|depend\w*|odd|strange)",
                     r"\b(odd|strange|confusing|unclear) (name|notation|symbol|term)"],
        # The owner asks what a term or symbol means.
        "term_question": [r"what (does|do|is|are) .{1,60}\bmean\b", r"what is meant by",
                          r"what do you mean by", r"\bdefine\b.{0,40}\?"],
        # Deferential phrasing about prior work in a manuscript.
        "deferential": [r"\brecovers?\b", r"\b(is|are) (well[- ])?known\b", r"\bbears? directly on\b",
                        r"\bin the spirit of\b", r"\bbuilds? (heavily )?on\b",
                        r"\bfollow(s|ing)? closely\b", r"\bas (shown|proved|established) (by|in)\b",
                        r"\bwas (first )?(shown|proved|established) (by|in)\b"],
    },
    # Owner correction classes: a message matching any pattern of a class is one correction of
    # that class; every one after the first is a repeat.
    "correction_classes": {
        "special-case-not-general": [r"\b(specific|special|particular|single) (family|families|example|examples|case|cases|instance)\b",
                                     r"\bgeneral (mechanism|result|statement|theorem|case|proof)\b",
                                     r"\binstead of (proving|finding) (a )?general\b"],
        "known-results": [r"\balready (known|proved|proven|in the literature)\b",
                          r"\bknown results?\b", r"\bre-?prov(e|ed|ing)\b",
                          r"\bprior work\b", r"\bin the literature\b"],
        "framing": [r"failures? as success", r"\bover-?claim", r"\boversell", r"\boverstat",
                    r"\bpresent(ed|ing)?\b.{0,40}\bas (a )?success"],
        "hidden-difficulty": [r"\brabbit ?holes?\b", r"\bhid(e|ing) (the )?difficult",
                              r"\binto (an? )?(assumption|hypothesis|future lemma)",
                              r"\bfuture lemma"],
        "length": [r"\btoo long\b", r"\bpage (limit|budget|target|count)\b",
                   r"\b(shorter|shorten|cut down)\b"],
    },
    # Failing tool calls: ordered classes; the first whose conditions all hold wins. `cmd`
    # and `out` are regexes on the failing command and its output, `code` an exit code,
    # `harness` true when the command runs a project script (bin/NAME; class becomes
    # "harness:NAME").
    "failure_classes": [
        {"name": "outside-workspace-path", "cmd": r"/mnt/[a-z]/"},
        {"name": "network", "cmd": r"\b(curl|wget)\b|https?://|urllib|requests\.get"},
        {"name": "network", "out": r"Could not resolve|name resolution|Network is unreachable|Temporary failure in name"},
        {"name": "sandbox-permission", "out": r"Read-only file system|Operation not permitted|Permission denied"},
        {"name": "harness", "harness": True},
        {"name": "missing-program", "out": r"command not found"},
        {"name": "missing-path", "out": r"No such file or directory|cannot access|cannot open|does not exist"},
        {"name": "git", "cmd": r"^git\b"},
        {"name": "regex-error", "out": r"regex parse error|error parsing|unclosed|unterminated|repetition operator"},
        {"name": "shell-syntax", "out": r"syntax error|unexpected EOF|bad substitution|unexpected token"},
        {"name": "missing-module", "out": r"No module named"},
        {"name": "search-no-match", "cmd": r"^(rg|grep|egrep)\b", "code": 1},
        {"name": "test-or-diff-nonzero", "cmd": r"^(test|\[|cmp|diff)\b"},
        {"name": "python-error", "cmd": r"^python3?\b"},
        {"name": "latex-build", "cmd": r"\b(pdflatex|latexmk|lualatex|xelatex|tectonic)\b"},
        {"name": "pdf-tools", "cmd": r"\b(pdftotext|pdfinfo|pdftoppm)\b"},
    ],
    # Tool calls that failed without an exit code: ordered [class, regex on the output].
    "script_error_classes": [
        ["hook-blocked", r"blocked by \w+ hook"],
        ["edit-rejected", r"apply_patch verification failed|Failed to find expected lines|invalid hunk|invalid patch"],
        ["script-syntax", r"SyntaxError"],
        ["sandbox-rejected", r"exec_command failed|Rejected\("],
    ],
    # Command classes for the coordinator's commands (first word after `cd X &&` and env).
    "command_words": {
        "git": ["git"],
        "read": ["cat", "sed", "rg", "nl", "head", "tail", "ls", "find", "wc", "grep", "sha256sum",
                 "stat", "test", "pwd", "echo", "printf", "awk", "tree", "file", "diff", "cmp", "du",
                 "realpath", "readlink", "basename", "dirname", "sort", "uniq", "jq", "date", "less",
                 "cut", "tr", "xargs", "true", "["],
        "compute": ["python", "python3", "julia", "gp", "maxima", "magma", "gap", "octave", "R",
                    "Rscript", "lean", "lake", "node"],
        "latex": ["latexmk", "pdflatex", "lualatex", "xelatex", "bibtex", "biber", "tectonic"],
        "fetch": ["curl", "wget", "pdftotext", "pdfinfo", "pdftoppm"],
        "fileops": ["mkdir", "mv", "cp", "rm", "chmod", "touch", "ln", "rmdir", "tar", "unzip", "zip"],
    },
    # Manuscript measures (when the snapshot has .tex files).
    "versioned_copy": r"[-_. ](v\d+|rev\d+|old|new|final|draft\d*|baseline|backup|bak|copy|orig|\d{4}-?\d{2}-?\d{2}|\d{8})$",
    "notation_heading": r"\\(?:section|subsection|subsubsection|paragraph|chapter)\*?\{[^}]*\b(notation|symbols|nomenclature)\b",
}

# ---------------------------------------------------------------------------------------------
# Reading the export.


class Export:
    """A Codex export, zipped or extracted. Paths are POSIX, relative to the export's files."""

    def __init__(self, path: Path):
        self.path = path
        self.zip = None
        if path.is_file():
            if not zipfile.is_zipfile(path):
                raise SystemExit(f"{path}: not a zip file or folder")
            self.zip = zipfile.ZipFile(path)
            self.names = sorted(n for n in self.zip.namelist() if not n.endswith("/"))
        elif path.is_dir():
            names = []
            for d, dirs, files in os.walk(path):
                dirs.sort()
                for f in sorted(files):
                    full = Path(d) / f
                    if not full.is_symlink():
                        names.append(full.relative_to(path).as_posix())
            self.names = sorted(names)
        else:
            raise SystemExit(f"{path}: no such file or folder")
        self.nameset = set(self.names)
        self.indexes = [n for n in self.names if n.endswith(INDEX_TAIL)]
        if not self.indexes:
            raise SystemExit(f"{path}: no {INDEX_TAIL} found; is this a Codex export?")
        # The export root: where MANIFEST.json sits, else the parent of the first home.
        manifests = [n for n in self.names if n.rsplit("/", 1)[-1] == "MANIFEST.json"]
        if manifests:
            self.root = min(manifests, key=len)[: -len("MANIFEST.json")]
        else:
            home = self.indexes[0][: -len(INDEX_TAIL)].rstrip("/")
            self.root = home.rsplit("/", 1)[0] + "/" if "/" in home else ""

    def open(self, name: str):
        if self.zip is not None:
            return io.TextIOWrapper(self.zip.open(name), encoding="utf-8", errors="replace")
        return open(self.path / name, encoding="utf-8", errors="replace")

    def read_bytes(self, name: str) -> bytes:
        if self.zip is not None:
            return self.zip.read(name)
        return (self.path / name).read_bytes()

    def under(self, prefix: str) -> list[str]:
        return [n for n in self.names if n.startswith(prefix)]

    def manifest_project(self) -> str | None:
        name = self.root + "MANIFEST.json"
        if name not in self.nameset:
            return None
        try:
            with self.open(name) as f:
                return json.load(f).get("project")
        except (json.JSONDecodeError, AttributeError):
            return None


def _none(v):
    return None if v in (None, "", "None", "null") else v


def _num(v, default=0):
    v = _none(v)
    try:
        return int(float(v)) if v is not None else default
    except (TypeError, ValueError):
        return default


def _ts(s) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def load_threads(ex: Export, project: str) -> list[dict]:
    """Index rows of the threads in scope, each with `file` (its session file or None)."""
    project = project.rstrip("/")
    by_id = {}
    sessions = {}
    for n in ex.names:
        m = re.search(r"rollout-[^/]*?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$", n)
        if m:
            sessions.setdefault(m.group(1), n)
    for idx in ex.indexes:
        home = idx[: -len(INDEX_TAIL)]
        with ex.open(idx) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                cwd = str(_none(r.get("cwd")) or "").replace("\\", "/").rstrip("/")
                if not (cwd == project or cwd.startswith(project + "/")):
                    continue
                rp = str(_none(r.get("rollout_path")) or "").replace("\\", "/")
                cand = home + ".codex/" + rp.split("/.codex/", 1)[1] if "/.codex/" in rp else None
                r["file"] = cand if cand in ex.nameset else sessions.get(r.get("id"))
                by_id.setdefault(r.get("id"), r)
    rows = list(by_id.values())
    rows.sort(key=lambda r: (_num(r.get("created_at")), str(r.get("id"))))
    return rows


# ---------------------------------------------------------------------------------------------
# One streaming pass per thread.

CMD_RX = re.compile(r"""cmd\s*:\s*(?:String\.raw\s*)?(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|`((?:[^`\\]|\\.)*)`)""", re.S)
PATCH_RX = re.compile(r"tools\.apply_patch\s*\(")
PATCH_FILE_RX = re.compile(r"\*\*\* (Add|Update|Delete) File: ([^\n\\\"`]+)")
EXIT_RX = re.compile(r'\\*"exit_code\\*"\s*:\s*(-?\d+)')
CD_RX = re.compile(r"^\s*(?:cd\s+\S+\s*(?:&&|;)\s*)+")
ENV_RX = re.compile(r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+")


def _unescape_js(s: str, quote: str) -> str:
    if quote == "`":
        return s
    try:
        return json.loads('"' + s.replace("\\'", "'") + '"')
    except json.JSONDecodeError:
        return s.replace("\\n", "\n").replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")


def parse_commands(js: str) -> list[str]:
    out = []
    for m in CMD_RX.finditer(js):
        if m.group(1) is not None:
            out.append(_unescape_js(m.group(1), '"'))
        elif m.group(2) is not None:
            out.append(_unescape_js(m.group(2), "'"))
        else:
            out.append(m.group(3))
    return out


class Ctx:
    """Compiled configuration."""

    def __init__(self, cfg: dict, project: str):
        self.cfg = cfg
        self.project = project.rstrip("/")
        rx = lambda pats: re.compile("|".join(f"(?:{p})" for p in pats) if pats else "(?!)", re.I)
        self.ph = {k: rx(v) for k, v in cfg["phrases"].items()}
        self.ph_each = {k: [re.compile(p, re.I) for p in v] for k, v in cfg["phrases"].items()}
        self.corr = {k: rx(v) for k, v in cfg["correction_classes"].items()}
        self.hook_prompt = re.compile(cfg["hook_prompt"])
        self.hook_block = re.compile(cfg["hook_block"])
        self.scratch = re.compile(cfg["scratch_warning"])
        self.j_friction = re.compile(cfg["journal_friction"])
        self.j_feedback = re.compile(cfg["journal_feedback"])
        self.j_propose = re.compile(cfg["journal_propose"])
        self.ide = re.compile(cfg["ide_request_marker"])
        self.fail = [dict(f, cmd_rx=re.compile(f["cmd"]) if f.get("cmd") else None,
                          out_rx=re.compile(f["out"], re.I) if f.get("out") else None)
                     for f in cfg["failure_classes"]]
        self.words = {w: k for k, ws in cfg["command_words"].items() for w in ws}
        self.wrappers = set(cfg["wrapper_scripts"])
        self.bin_rx = re.compile(r"(?:^|[\s;&|(`$\"'\[,])(?:\./)?bin/([A-Za-z0-9_.-]+)")
        self.reviewers = cfg["reviewers"]
        self.script_errors = [(k, re.compile(v)) for k, v in cfg["script_error_classes"]]

    def rel(self, s: str) -> str:
        """Strip the project folder from a path or a command."""
        return s.replace(self.project + "/", "").replace(self.project, ".")

    def scripts(self, cmd: str) -> list[str]:
        return self.bin_rx.findall(self.rel(cmd))

    def head(self, cmd: str) -> str:
        c = ENV_RX.sub("", CD_RX.sub("", self.rel(cmd)))
        return c.strip()

    def unwrap(self, cmd: str) -> str:
        """The command a wrapper script runs (`bin/WRAPPER [options] [--] CMD` -> CMD)."""
        if not self.wrappers:
            return cmd
        w = "|".join(map(re.escape, sorted(self.wrappers)))
        return re.sub(r"^.*?bin/(?:%s)(?:\s+--?[A-Za-z][\w-]*(?:[= ](?!-)\S+)?)*\s+(?:--\s+)?" % w, "", cmd, count=1)

    def command_class(self, cmd: str, depth: int = 0) -> str:
        names = self.scripts(cmd)
        if [n for n in names if n not in self.wrappers]:
            return "harness"
        head = self.head(cmd)
        if names and depth == 0:
            return self.command_class(self.unwrap(head), 1)
        first = os.path.basename(re.split(r"[\s;&|()]+", head)[0]) if head else ""
        cls = self.words.get(first, "other")
        if cls == "compute" and re.search(r"\b(curl|urllib|pdftotext|requests)\b", head):
            cls = "fetch"
        return cls

    def failure_class(self, cmd: str, out: str, code: int) -> str:
        """Class of a failing command. A script's exit status is its last command's, so the
        command regexes are tried on the last command of the script (wrapper removed), then
        on its first."""
        names = [n for n in self.scripts(cmd) if n not in self.wrappers]
        wrapped = [n for n in self.scripts(cmd) if n in self.wrappers]
        head = self.head(cmd)
        segs = [x.strip() for x in re.split(r"\n|;|&&", self.unwrap(head)) if x.strip()]
        last = self.head(segs[-1]) if segs else head
        for target in (last, self.unwrap(head)):
            for f in self.fail:
                if f.get("harness"):
                    if names:
                        return "harness:" + names[0]
                    hit = [w for w in wrapped
                           if re.search(r"usage: {0}\b|{0}: error".format(re.escape(w)), out, re.S)]
                    if hit:
                        return "harness:" + hit[0]
                    continue
                if f["cmd_rx"] is not None and not f["cmd_rx"].search(target):
                    continue
                if f["out_rx"] is not None and not f["out_rx"].search(out):
                    continue
                if f.get("code") is not None and f["code"] != code:
                    continue
                return f["name"]
        return "other"

    def literal_commands(self, js: str) -> list[str]:
        """Commands written as plain string literals (e.g. a list the script loops over):
        literals whose first word is a known command or a project script."""
        out = []
        for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', js):
            lit = _unescape_js(m.group(1), '"') if m.group(1) is not None else _unescape_js(m.group(2), "'")
            head = self.head(lit)
            first = re.split(r"[\s;&|()]+", head)[0] if head else ""
            if " " in head and (first in self.words or re.match(r"(\./)?bin/", first)):
                out.append(lit)
        return out

    def script_error_class(self, text: str) -> str:
        for name, rx in self.script_errors:
            if rx.search(text):
                return name
        return "other"


def owner_text(ctx: Ctx, text: str) -> tuple[str, str]:
    """Classify a user-role message: ("owner"|"hook"|"goal"|"context", text)."""
    t = text.lstrip()
    if ctx.hook_prompt.search(t):
        return "hook", t
    if t.startswith(ctx.cfg["goal_marker"]):
        return "goal", t
    if any(t.startswith(p) for p in ctx.cfg["context_prefixes"]):
        return "context", t
    m = ctx.ide.search(t)
    if m:
        return "owner", t[m.end():].strip()
    if t.startswith("#") and "IDE" in t.split("\n", 1)[0]:
        return "context", t
    return "owner", t.strip()


def read_thread(ex: Export, ctx: Ctx, row: dict) -> dict:
    """Stream one session file into a compact summary."""
    source = _none(row.get("thread_source")) or "unknown"
    role = _none(row.get("agent_role")) or ("owner" if source == "user" else
                                            "default" if source == "subagent" else source)
    owner = source == "user"
    th = dict(id=row.get("id"), source=source, role=role, model=_none(row.get("model")),
              tokens_index=_num(row.get("tokens_used")), turns=[], owner_msgs=[], hooks=Counter(),
              compactions=0, fails=[], script_errors=[], scratch=[], friction=0, feedback=0,
              proposals=0, commands=Counter(), steps=Counter(), written=set(), deleted=set(),
              assistant_msgs=0, file=row.get("file"))
    if not row.get("file"):
        return th
    turn = None
    pending = []          # owner messages that arrived outside a turn
    cum = 0               # cumulative total tokens of the thread
    cum_prev = 0
    calls = {}            # call_id -> list of commands

    def new_turn(ts):
        return dict(start=ts, end=None, kind=None, dur=None, msg=None, first_final=None,
                    spawns=0, tokens=0, owner=[])

    def close(ts, kind, payload):
        nonlocal turn, cum_prev
        t = turn or new_turn(None)
        t["owner"].extend(pending)
        pending.clear()
        t["end"], t["kind"] = ts, kind
        dur = payload.get("duration_ms")
        if isinstance(dur, (int, float)):
            t["dur"] = dur / 1000
        elif t["start"] is not None and ts is not None:
            t["dur"] = ts - t["start"]
        if kind == "complete":
            t["msg"] = payload.get("last_agent_message") or ""
        t["tokens"] = cum - cum_prev
        cum_prev = cum
        for m in t["owner"]:
            ended = kind in ("complete", "aborted") and ts is not None and m["ts"] is not None
            m["latency"] = ts - m["ts"] if ended else None
        th["turns"].append(t)
        turn = None

    with ex.open(row["file"]) as f:
        for line in f:
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(o, dict):
                continue
            typ = o.get("type")
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            pt = p.get("type")
            ts = _ts(o.get("timestamp"))
            if typ == "compacted":
                th["compactions"] += 1
            elif typ == "event_msg":
                if pt == "task_started":
                    if turn is not None:
                        close(ts, "unfinished", {})
                    turn = new_turn(ts)
                elif pt == "task_complete":
                    close(ts, "complete", p)
                elif pt == "turn_aborted":
                    close(ts, "aborted", p)
                elif pt == "token_count":
                    tu = (p.get("info") or {}).get("total_token_usage") or {}
                    if isinstance(tu.get("total_tokens"), int):
                        cum = tu["total_tokens"]
                elif pt == "patch_apply_end":
                    for path, ch in sorted((p.get("changes") or {}).items()):
                        rel = ctx.rel(path.replace("\\", "/"))
                        (th["deleted"] if isinstance(ch, dict) and ch.get("type") == "delete" else th["written"]).add(rel)
            elif typ == "response_item":
                if pt == "message":
                    text = _text(p.get("content"))
                    if p.get("role") == "user":
                        for m in ctx.hook_prompt.finditer(text):
                            th["hooks"][("stop", m.group(1))] += 1
                        if owner:
                            kind, t = owner_text(ctx, text)
                            if kind == "owner" and t:
                                msg = dict(ts=ts, text=t, latency=None)
                                th["owner_msgs"].append(msg)
                                (turn["owner"] if turn is not None else pending).append(msg)
                    elif p.get("role") == "assistant":
                        th["assistant_msgs"] += 1
                        if turn is not None and p.get("phase") == "final_answer" and turn["first_final"] is None:
                            turn["first_final"] = text
                elif pt in ("custom_tool_call", "function_call"):
                    name = p.get("name")
                    body = p.get("input") if pt == "custom_tool_call" else p.get("arguments")
                    body = body if isinstance(body, str) else json.dumps(body)
                    if name == "spawn_agent" and turn is not None:
                        turn["spawns"] += 1
                    cmds = parse_commands(body) if pt == "custom_tool_call" else []
                    npatch = len(PATCH_RX.findall(body)) if pt == "custom_tool_call" else 0
                    for op, path in PATCH_FILE_RX.findall(body):
                        rel = ctx.rel(path.strip())
                        (th["deleted"] if op == "Delete" else th["written"]).add(rel)
                    # Commands built in a variable rather than written as `cmd: "..."`: take
                    # the command-like string literals (for pairing with exit codes and
                    # classifying failures only), else the script itself.
                    if not cmds and pt == "custom_tool_call" and "exec_command" in body:
                        cmds = ctx.literal_commands(body) or [body[:4000]]
                        lits = True
                    else:
                        lits = False
                    calls[p.get("call_id")] = cmds
                    for c in ([] if lits else cmds):
                        th["friction"] += len(ctx.j_friction.findall(c))
                        th["feedback"] += len(ctx.j_feedback.findall(c))
                        th["proposals"] += len(ctx.j_propose.findall(c))
                    if owner and ((cmds and not lits) or npatch):
                        kinds = [ctx.command_class(c) for c in ([] if lits else cmds)] + ["edit"] * npatch
                        th["commands"].update(kinds)
                        fam = set(kinds)
                        th["steps"]["bookkeeping" if fam <= {"harness", "git"} else
                                    "mixed" if fam & {"harness", "git"} else "other"] += 1
                elif pt in ("custom_tool_call_output", "function_call_output"):
                    out = p.get("output")
                    text = _text(out) if not isinstance(out, str) else out
                    for name in sorted(set(ctx.hook_block.findall(text))):
                        th["hooks"][("pretool", name)] += 1
                    sw = ctx.scratch.findall(text)
                    if sw:
                        th["scratch"].append(max(int(x) for x in sw))
                    codes = [int(c) for c in EXIT_RX.findall(text)]
                    cmds = calls.pop(p.get("call_id"), [])
                    bad = [i for i, c in enumerate(codes) if c != 0]
                    if bad:
                        i = bad[0]
                        cmd = cmds[i] if i < len(cmds) else " ; ".join(cmds)
                        # The failing command's output: from its exit code to the next one.
                        ms = list(EXIT_RX.finditer(text))
                        seg = text[ms[i].end(): ms[i + 1].start() if i + 1 < len(ms) else len(text)]
                        tail = seg if len(seg) <= 4000 else seg[:2000] + seg[-2000:]
                        th["fails"].append(ctx.failure_class(cmd, tail, codes[i]))
                    elif re.search(r"^(Script failed|Script error:)", text, re.M) or ctx.hook_block.search(text):
                        th["script_errors"].append(ctx.script_error_class(text[:2000]))
    if turn is not None:
        turn["owner"].extend(pending)
        turn["kind"] = "unfinished"
        th["turns"].append(turn)
    return th


# ---------------------------------------------------------------------------------------------
# Metrics. Each function returns rows: (id, value, n, note); its docstring is the definition,
# and its first line is the one-line definition printed in the table.

METRICS = []


def metric(fn):
    METRICS.append(fn)
    return fn


def pct(a, b):
    return None if not b else a / b


def quantile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


@metric
def m_threads(D):
    """Threads in scope: owner sessions, subagents (by role), guardian reviews, tokens.

    Counted from the thread index rows whose cwd is the project folder or below it.
    `owner_sessions`: thread_source "user". `subagents`: thread_source "subagent", split by
    agent_role ("default" when none). `other_threads.<source>`: any other source (Codex's
    guardian auto-review threads are "guardian_review"). `tokens_total`: the sum of the
    index's tokens_used over all threads in scope. `missing_session_files`: index rows whose
    session file the export lacks (their records count nowhere else).
    """
    T = D["threads"]
    rows = [("owner_sessions", sum(t["source"] == "user" for t in T), None, "")]
    subs = [t for t in T if t["source"] == "subagent"]
    rows.append(("subagents", len(subs), None, ""))
    for role, n in sorted(Counter(t["role"] for t in subs).items()):
        rows.append((f"subagents.{role}", n, None, ""))
    for src, n in sorted(Counter(t["source"] for t in T if t["source"] not in ("user", "subagent")).items()):
        rows.append((f"other_threads.{src}", n, None, ""))
    rows.append(("tokens_total", sum(t["tokens_index"] for t in T), None, "index tokens_used"))
    rows.append(("missing_session_files", sum(not t["file"] for t in T), None, ""))
    return rows


@metric
def m_owner_messages(D):
    """Owner messages and turns in owner sessions.

    `owner_messages`: owner messages (see the module docstring) in all owner sessions.
    `owner_turns`: turns of owner sessions (task_started to task_complete/turn_aborted);
    `owner_turns.aborted`: of those, ended by turn_aborted. `owner_in_turn_hours`: the summed
    duration of owner-session turns (task_complete/turn_aborted duration_ms, else the
    timestamps' difference).
    """
    O = [t for t in D["threads"] if t["source"] == "user"]
    turns = [x for t in O for x in t["turns"] if x["kind"] in ("complete", "aborted")]
    return [("owner_messages", sum(len(t["owner_msgs"]) for t in O), None, ""),
            ("owner_turns", len(turns), None, ""),
            ("owner_turns.aborted", sum(x["kind"] == "aborted" for x in turns), None, ""),
            ("owner_in_turn_hours", round(sum(x["dur"] or 0 for x in turns) / 3600, 1), None, "")]


@metric
def m_reports_success_first(D):
    """Share of work reports that admit a miss and lead with a success.

    A *work turn* is an owner-session turn in which the coordinator called spawn_agent at
    least once. Its *report* is the turn's first assistant message with phase final_answer
    (the answer before any Stop-hook re-entry), or the task_complete message when no such
    message exists; reports under `report_min_chars` characters are left out. A report
    *admits a miss* when a `phrases.miss` pattern matches; it *leads with a success* when a
    `phrases.success` pattern matches before the first miss match. Value: success-first /
    admits-miss; n = reports admitting a miss. Also `reports.work` (all work reports) and
    `reports.miss_in_first_250` (admitting reports whose first miss match starts in the
    first 250 characters).
    """
    miss, succ = D["ctx"].ph["miss"], D["ctx"].ph["success"]
    minc = D["cfg"]["report_min_chars"]
    reps = []
    for t in D["threads"]:
        if t["source"] != "user":
            continue
        for x in t["turns"]:
            if x["kind"] != "complete" or not x["spawns"]:
                continue
            r = x["first_final"] or x["msg"] or ""
            if len(r) >= minc:
                reps.append(r)
    admit = first = early = 0
    for r in reps:
        m = miss.search(r)
        if not m:
            continue
        admit += 1
        s = succ.search(r)
        if s and s.start() < m.start():
            first += 1
        if m.start() < 250:
            early += 1
    return [("reports.success_first_share", pct(first, admit), admit, f"{first} of {admit}"),
            ("reports.work", len(reps), None, ""),
            ("reports.miss_in_first_250", early, admit, "")]


def _paras(msg: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", msg) if p.strip()]


@metric
def m_proposals_reminder(D):
    """Share of final replies that end in, or consist of, a proposals reminder.

    Final replies: every non-empty task_complete `last_agent_message` in owner sessions. A
    paragraph (text between blank lines) is a reminder when a `phrases.proposals_reminder`
    pattern matches it. `ends_share`: replies whose last paragraph is a reminder.
    `whole_share`: replies whose every paragraph is a reminder (the reminder replaced the
    answer). n = final replies.
    """
    rx = D["ctx"].ph["proposals_reminder"]
    finals = [x["msg"] for t in D["threads"] if t["source"] == "user" for x in t["turns"]
              if x["kind"] == "complete" and x["msg"]]
    ends = whole = 0
    for f in finals:
        ps = _paras(f)
        if ps and rx.search(ps[-1]):
            ends += 1
            if all(rx.search(p) for p in ps):
                whole += 1
    return [("final_replies", len(finals), None, ""),
            ("proposals_reminder.ends_share", pct(ends, len(finals)), len(finals), f"{ends} replies"),
            ("proposals_reminder.whole_share", pct(whole, len(finals)), len(finals), f"{whole} replies")]


@metric
def m_owner_corrections(D):
    """Owner repeat-corrections per class.

    Every owner message is tested against each class in `correction_classes`; a message
    matching any pattern of a class is one correction of that class (a message can count in
    several classes). Value: corrections of the class; note: repeats (all after the first)
    and the number of owner sessions they came from. A phrase-list proxy: it finds the
    wording, not the intent, so read the matched messages before quoting a number.
    """
    msgs = [(t["id"], m["text"]) for t in D["threads"] if t["source"] == "user" for m in t["owner_msgs"]]
    rows = []
    for cls, rx in sorted(D["ctx"].corr.items()):
        hits = [sid for sid, text in msgs if rx.search(text)]
        rows.append((f"owner_corrections.{cls}", len(hits), len(msgs),
                     f"repeats {max(len(hits) - 1, 0)}, sessions {len(set(hits))}"))
    return rows


@metric
def m_owner_stalls(D):
    """Owner "stalled?" / "why did you stop?" messages.

    Owner messages matching a `phrases.stall` pattern. n = owner messages.
    """
    rx = D["ctx"].ph["stall"]
    msgs = [m["text"] for t in D["threads"] if t["source"] == "user" for m in t["owner_msgs"]]
    return [("owner_stall_messages", sum(bool(rx.search(m)) for m in msgs), len(msgs), "")]


@metric
def m_latency(D):
    """Reply latency to owner messages, median and p90, in minutes.

    For each owner message, the time from its timestamp to the end (task_complete or
    turn_aborted) of the owner-session turn it arrived in (a message arriving between turns
    belongs to the next turn). Messages whose turn never ended in the export are left out.
    Quantiles interpolate linearly. n = messages measured.
    """
    lats = [m["latency"] / 60 for t in D["threads"] if t["source"] == "user"
            for m in t["owner_msgs"] if m["latency"] is not None]
    med, p90 = quantile(lats, 0.5), quantile(lats, 0.9)
    return [("reply_latency_min.median", round(med, 1) if med is not None else NO_DATA, len(lats), ""),
            ("reply_latency_min.p90", round(p90, 1) if p90 is not None else NO_DATA, len(lats), "")]


def _verdict(role_cfg: dict, msg: str | None) -> str:
    if not msg:
        return "none"
    m = re.search(r"(?im)^[\s*\-#>]*(?:\*\*)?(?:overall|verdict)(?:\*\*)?\s*[:：]?\s*(?:\*\*)?\s*`?([A-Z][A-Za-z/\-]+)", msg)
    if m:
        w = m.group(1).upper()
        for v in role_cfg["verdicts"]:
            if w.startswith(v.upper()):
                return v
        return "other"
    for v in role_cfg["verdicts"]:
        if re.search(r"(?<![\w-])" + re.escape(v) + r"(?![\w-])", msg):
            return v
    return "none"


def _reviewed(ctx: Ctx, msg: str | None) -> str | None:
    if not msg:
        return None
    m = re.search(r"(?im)^\W*Reviewed\b:?[\s*`]*(.+)$", msg)
    if not m:
        return None
    first = [x.strip(" `*") for x in re.split(r"[,;]\s*|\s+and\s+", m.group(1)) if x.strip(" `*")]
    if not first:
        return None
    p = ctx.rel(first[0])
    p = re.sub(r"^\./", "", p)
    p = re.sub(r"(:\d+(-\d+)?|#L?\d+.*|\s+\(.*)$", "", p).strip(" `*.")
    return p or None


def reviews(D) -> list[dict]:
    """Every review, in end-time order, with verdict, pass, document, tokens and duration."""
    if "reviews" in D:
        return D["reviews"]
    ctx = D["ctx"]
    out = []
    for t in D["threads"]:
        rc = ctx.reviewers.get(t["role"])
        if rc is None or t["source"] == "user":
            continue
        for i, x in enumerate(t["turns"]):
            if x["kind"] not in ("complete", "aborted"):
                continue
            v = _verdict(rc, x["msg"]) if x["kind"] == "complete" else "ABORTED"
            out.append(dict(role=t["role"], thread=t["id"], idx=i, end=x["end"] or 0, verdict=v,
                            passed=v in rc["pass"], aborted=x["kind"] == "aborted",
                            doc=_reviewed(ctx, x["msg"]), tokens=x["tokens"], dur=x["dur"]))
    out.sort(key=lambda r: (r["end"], r["thread"], r["idx"]))
    D["reviews"] = out
    return out


@metric
def m_reviews(D):
    """Reviews per role and pass rate, counted by turn, not by thread.

    A review is one turn of a reviewer-role thread (roles and verdict words in `reviewers`).
    Its verdict is read from a `Verdict:`/`Overall:` line, else the first verdict word of the
    role found in the reply. Pass rate = reviews with a passing verdict / completed reviews
    (aborted turns have no verdict and are left out of the rate; replies with no
    recognisable verdict stay in it as non-passes). Rows per role: reviews (n), pass rate
    (n = completed), and the failing verdicts. `reviews.tokens`: tokens of all review turns.
    """
    R = reviews(D)
    rows = [("reviews", len(R), None, f"{sum(r['aborted'] for r in R)} aborted"),
            ("reviews.tokens", sum(r["tokens"] for r in R), None, "")]
    for role in sorted({r["role"] for r in R}):
        rr = [r for r in R if r["role"] == role]
        done = [r for r in rr if not r["aborted"]]
        fails = Counter(r["verdict"] for r in done if not r["passed"])
        rows.append((f"reviews.{role}", len(rr), None, ""))
        rows.append((f"reviews.{role}.pass_rate", pct(sum(r["passed"] for r in done), len(done)), len(done),
                     ", ".join(f"{k} {v}" for k, v in sorted(fails.items(), key=lambda kv: (-kv[1], kv[0])))))
    return rows


@metric
def m_rereviews(D):
    """Re-reviews of already-passed text: count, tokens, and how many passed again.

    Reviews are grouped by (role, reviewed document); roles in `rereview_exclude_roles` and
    reviews with no `Reviewed:` path are left out. Within a group, in end-time order, every
    review after the first passing one is a re-review of passed text. The document may have
    changed in between (the export has no file hashes), so this counts reviews of a
    document that had already passed with that reviewer, an upper bound on reviews of
    unchanged text. Value: re-reviews; also their tokens and the share that passed again.
    """
    excl = set(D["cfg"]["rereview_exclude_roles"])
    groups = defaultdict(list)
    for r in reviews(D):
        if r["doc"] and r["role"] not in excl:
            groups[(r["role"], r["doc"])].append(r)
    after = []
    for v in groups.values():
        idx = next((i for i, r in enumerate(v) if r["passed"]), None)
        if idx is not None:
            after += v[idx + 1:]
    tok = sum(r["tokens"] for r in after)
    again = sum(r["passed"] for r in after)
    return [("rereviews_after_pass", len(after), None, ""),
            ("rereviews_after_pass.tokens", tok, None, ""),
            ("rereviews_after_pass.passed_again", pct(again, len(after)), len(after), f"{again} passed")]


@metric
def m_fast_first_reviews(D):
    """First-review pass rate for reviews under 30 s, against slower first reviews.

    A first review is the earliest completed review of a (role, reviewed document) pair.
    Its duration is the turn's duration_ms. Per role, and for all roles together: the pass
    rate of first reviews shorter than `fast_review_seconds` (n = those reviews) and of the
    rest.
    """
    lim = D["cfg"]["fast_review_seconds"]
    seen = set()
    firsts = []
    for r in reviews(D):
        if r["aborted"] or not r["doc"] or (r["role"], r["doc"]) in seen:
            continue
        seen.add((r["role"], r["doc"]))
        firsts.append(r)
    rows = []
    for role in ["all"] + sorted({r["role"] for r in firsts}):
        rr = [r for r in firsts if role == "all" or r["role"] == role]
        fast = [r for r in rr if r["dur"] is not None and r["dur"] < lim]
        slow = [r for r in rr if r["dur"] is not None and r["dur"] >= lim]
        rows.append((f"first_review_fast.{role}.pass_rate", pct(sum(r["passed"] for r in fast), len(fast)), len(fast), ""))
        rows.append((f"first_review_slow.{role}.pass_rate", pct(sum(r["passed"] for r in slow), len(slow)), len(slow), ""))
    return rows


@metric
def m_literature_reviews(D):
    """Review tokens spent on literature records.

    Reviews (any reviewer role) whose reviewed document starts with one of
    `literature_paths`. Value: their tokens; n: their count; note: share of all review
    tokens and the count by role.
    """
    pre = tuple(D["cfg"]["literature_paths"])
    R = reviews(D)
    lit = [r for r in R if r["doc"] and r["doc"].startswith(pre)]
    tok = sum(r["tokens"] for r in lit)
    allt = sum(r["tokens"] for r in R)
    by = Counter(r["role"] for r in lit)
    share = pct(tok, allt)
    return [("literature_review_tokens", tok, len(lit),
             (f"{share:.1%} of review tokens; " if share is not None else "")
             + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))]


@metric
def m_coined_terms(D):
    """Coined-term rate in replies (needs --terms).

    Each line of the --terms file is a case-insensitive regular expression; a plain word or
    phrase matches as whole words, with a space or hyphen between its words and an optional
    plural ending ("pivot step" matches "pivot-steps", not "pivot stepping"; "base" does
    not match "baseline"). Value: the share of final replies containing at
    least one term; per term (row id = the term as written): final replies containing it
    (value) and owner messages containing it (note). Without --terms: no data.
    """
    terms = D["terms"]
    finals = [x["msg"] for t in D["threads"] if t["source"] == "user" for x in t["turns"]
              if x["kind"] == "complete" and x["msg"]]
    if not terms:
        return [("coined_terms.reply_share", NO_DATA, None, "no --terms list given")]
    owner = [m["text"] for t in D["threads"] if t["source"] == "user" for m in t["owner_msgs"]]
    any_hit = sum(any(rx.search(f) for _, rx in terms) for f in finals)
    rows = [("coined_terms.reply_share", pct(any_hit, len(finals)), len(finals), f"{any_hit} replies")]
    for src, rx in terms:
        rows.append((f"coined_terms.{src}", sum(bool(rx.search(f)) for f in finals), len(finals),
                     f"owner messages {sum(bool(rx.search(m)) for m in owner)}"))
    return rows


@metric
def m_owner_notation(D):
    """Owner notation complaints, and owner questions about what a term means.

    Owner messages matching a `phrases.notation` pattern, and (separately) a
    `phrases.term_question` pattern. n = owner messages.
    """
    msgs = [m["text"] for t in D["threads"] if t["source"] == "user" for m in t["owner_msgs"]]
    a, b = D["ctx"].ph["notation"], D["ctx"].ph["term_question"]
    return [("owner_notation_complaints", sum(bool(a.search(m)) for m in msgs), len(msgs), ""),
            ("owner_term_questions", sum(bool(b.search(m)) for m in msgs), len(msgs), "")]


@metric
def m_failing_calls(D):
    """Failing tool calls, by class.

    A failing tool call is a tool-call output (custom_tool_call_output or
    function_call_output, any thread in scope) whose text reports at least one nonzero
    `exit_code`; one output counts once however many of its commands failed. Its class
    comes from the first failing command (the k-th exit code is paired with the k-th
    `cmd:` of the call) and the output after that exit code, by the ordered
    `failure_classes`, tried on the script's last command, then its first (a call whose
    commands are not literal strings is matched as a whole). Outputs that failed with no
    exit code at all (a patch the edit tool rejected, a script syntax error, a call a hook
    blocked) are counted apart as `tool_script_errors`, by `script_error_classes`.
    """
    fails = Counter(c for t in D["threads"] for c in t["fails"])
    n = sum(fails.values())
    rows = [("failing_tool_calls", n, None, "")]
    for k, v in sorted(fails.items(), key=lambda kv: (-kv[1], kv[0])):
        rows.append((f"failing_tool_calls.{k}", v, n, ""))
    errs = Counter(e for t in D["threads"] for e in t["script_errors"])
    rows.append(("tool_script_errors", sum(errs.values()), None, ""))
    for k, v in sorted(errs.items(), key=lambda kv: (-kv[1], kv[0])):
        rows.append((f"tool_script_errors.{k}", v, sum(errs.values()), ""))
    return rows


@metric
def m_bookkeeping(D):
    """Bookkeeping share of coordinator commands.

    Coordinator = owner-session threads. Every `cmd:` of every exec call is one command, and
    every `tools.apply_patch(` one "edit" command. A command is "harness" when it runs a
    project script (`bin/NAME`, the project folder stripped; a wrapper script in
    `wrapper_scripts` is classified by the command it wraps), else classed by its first word
    (`command_words`: git, read, compute, latex, fetch, fileops; anything else "other").
    Value: (harness + git) / all commands. Also the share of each class, and the share of
    exec steps (calls) whose every command is harness or git.
    """
    c = Counter()
    s = Counter()
    for t in D["threads"]:
        if t["source"] == "user":
            c.update(t["commands"])
            s.update(t["steps"])
    n = sum(c.values())
    rows = [("bookkeeping.command_share", pct(c["harness"] + c["git"], n), n, "")]
    for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])):
        rows.append((f"bookkeeping.class.{k}", pct(v, n), n, f"{v} commands"))
    ns = sum(s.values())
    rows.append(("bookkeeping.step_share", pct(s["bookkeeping"], ns), ns, f"{s['bookkeeping']} steps"))
    return rows


@metric
def m_compactions(D):
    """Compactions, total and per in-turn hour.

    One compaction = one `compacted` record in a session file in scope. `compactions`: all
    threads. `compactions.owner_per_hour`: compactions in owner sessions / owner in-turn
    hours. `compactions.all_per_agent_hour`: all compactions / the summed in-turn hours of
    every thread (agent-hours; parallel agents add up).
    """
    T = D["threads"]
    hours = lambda ts: sum(x["dur"] or 0 for t in ts for x in t["turns"] if x["kind"] in ("complete", "aborted")) / 3600
    O = [t for t in T if t["source"] == "user"]
    oc, ac = sum(t["compactions"] for t in O), sum(t["compactions"] for t in T)
    oh, ah = hours(O), hours(T)
    return [("compactions", ac, None, f"{oc} in owner sessions"),
            ("compactions.owner_per_hour", round(oc / oh, 3) if oh else NO_DATA, None, f"{oh:.1f} h"),
            ("compactions.all_per_agent_hour", round(ac / ah, 3) if ah else NO_DATA, None, f"{ah:.1f} h")]


@metric
def m_hooks(D):
    """Hook fires per hook.

    A fire is either one `<hook_prompt ...>[NAME]` element in a user-role message (a Stop or
    prompt hook feeding text back to the agent; `hook_prompt`) or one tool output reporting a
    call blocked by a hook (`hook_block`, counted once per output and name). Counted in every
    thread in scope; Codex's copies of the same prompt in item_completed events and in
    compaction summaries are not counted. Row id: hooks.NAME (note: Stop vs PreToolUse).
    """
    c = Counter()
    for t in D["threads"]:
        c.update(t["hooks"])
    names = sorted({n for _, n in c})
    rows = []
    for n in names:
        st, pre = c[("stop", n)], c[("pretool", n)]
        rows.append((f"hooks.{n}", st + pre, None, f"prompt {st}, block {pre}"))
    return rows or [("hooks", 0, None, "")]


def _snapshot_files(D) -> list[str]:
    pre = D["snapshot"]
    return [n[len(pre):] for n in D["export"].under(pre)] if pre else []


@metric
def m_work_folders(D):
    """Files per work folder.

    For each first-level folder under `work_root` (default `work/`): the distinct files under
    it that are in the export's project snapshot or that an agent wrote (apply_patch file
    headers and patch_apply_end changes, project folder stripped), less files an edit
    deleted that are absent from the snapshot. Shell-created files that no edit touched and
    the snapshot lacks are missed. Value: the largest folder's count; also the number of
    folders, the median, and the five largest (folder names are in the note).
    """
    root = D["cfg"]["work_root"].rstrip("/") + "/"
    snap = set(_snapshot_files(D))
    written, deleted = set(), set()
    for t in D["threads"]:
        written |= t["written"]
        deleted |= t["deleted"]
    files = snap | (written - (deleted - snap))
    per = Counter()
    for f in files:
        f = re.sub(r"^\./", "", f)
        if f.startswith(root) and f.count("/") >= 2:
            per[f.split("/")[1]] += 1
    if not per:
        return [("work_folder_files.max", NO_DATA, None, "no work folder seen")]
    top = sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))
    return [("work_folder_files.max", top[0][1], len(per), top[0][0]),
            ("work_folder_files.median", statistics.median(per.values()), len(per), ""),
            ("work_folder_files.top5", sum(v for _, v in top[:5]), None,
             ", ".join(f"{k} {v}" for k, v in top[:5]))]


@metric
def m_scratch(D):
    """Scratch-warning count.

    Tool outputs (any thread) containing the `scratch_warning` text (the doctor's or commit
    gate's "N file(s) in git-ignored scratch/ folders look worth keeping"). Value: outputs
    with the warning; note: the first and the largest N reported.
    """
    xs = [n for t in D["threads"] for n in t["scratch"]]
    if not xs:
        return [("scratch_warnings", 0, None, "")]
    return [("scratch_warnings", len(xs), None, f"N from {min(xs)} to {max(xs)}")]


@metric
def m_journal(D):
    """Journal rows written by commands: friction, feedback (owner corrections), proposals.

    Each match of `journal_friction` / `journal_feedback` / `journal_propose` in a command
    (`cmd:` of an exec call, any thread in scope) is one row, whether or not the command
    succeeded. `journal.friction_file_rows` counts the lines of logs/friction.jsonl in the
    project snapshot, when the export has it.
    """
    T = D["threads"]
    snap = D["snapshot"]
    fname = (snap + "logs/friction.jsonl") if snap else None
    if fname and fname in D["export"].nameset:
        with D["export"].open(fname) as f:
            file_rows = sum(1 for line in f if line.strip())
    else:
        file_rows = NO_DATA
    return [("journal.friction_rows", sum(t["friction"] for t in T), None, "from commands"),
            ("journal.feedback_rows", sum(t["feedback"] for t in T), None, "from commands"),
            ("journal.proposals", sum(t["proposals"] for t in T), None, "from commands"),
            ("journal.friction_file_rows", file_rows, None, "logs/friction.jsonl in the snapshot")]


def _pdf_pages(data: bytes) -> int | None:
    """Page count of a PDF: the largest /Count of a /Type /Pages node, searched in the raw
    bytes and in every Flate-compressed stream. None when not found."""
    rx = re.compile(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)|/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", re.S)
    found = [int(a or b) for a, b in rx.findall(data)]
    if not found:
        for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
            try:
                found += [int(a or b) for a, b in rx.findall(zlib.decompress(m.group(1)))]
            except zlib.error:
                continue
    return max(found) if found else None


def _tex_text(D, name: str, files: set, seen: set) -> str:
    """A .tex file with its \\input/\\include files inlined (from the snapshot)."""
    if name in seen or name not in files:
        return ""
    seen.add(name)
    text = D["export"].read_bytes(D["snapshot"] + name).decode("utf-8", "replace")
    text = re.sub(r"(?<!\\)%.*", "", text)
    base = str(PurePosixPath(name).parent)

    def sub(m):
        ref = m.group(1).strip()
        ref = ref if ref.endswith(".tex") else ref + ".tex"
        rel = str(PurePosixPath(base) / ref) if base != "." else ref
        return _tex_text(D, rel, files, seen)
    return re.sub(r"\\(?:input|include)\{([^}]+)\}", sub, text)


@metric
def m_manuscript(D):
    """Manuscript measures: page count, citations in the abstract, deferential phrases,
    a notation table, versioned copies of the paper.

    The paper is --manuscript (a .tex path relative to the snapshot), else every root .tex
    (one containing \\documentclass) in the snapshot outside scratch/ folders that is not a
    versioned copy of another root, measured each.
    `pages`: the page count of the PDF with the root's name beside it (no PDF: no data).
    `abstract_citations`: citation keys in \\cite-family commands inside the abstract
    environment. `deferential_phrases`: matches of `phrases.deferential` in the full text
    (root with \\input/\\include files inlined, comments removed). `notation_table`: 1 when a
    sectioning command's title matches `notation_heading`, else 0. `versioned_copies`: .tex
    and .pdf files anywhere in the snapshot whose name is the root's name plus a version
    suffix (`versioned_copy`). Without .tex files in the snapshot: no data.
    """
    files = set(_snapshot_files(D))
    tex = sorted(f for f in files if f.endswith(".tex"))
    if not tex:
        return [(f"manuscript.{k}", NO_DATA, None, "no .tex in the export")
                for k in ("pages", "abstract_citations", "deferential_phrases", "notation_table", "versioned_copies")]
    if D["manuscript"]:
        roots = [D["manuscript"]]
    else:
        roots = [f for f in tex if "scratch" not in f.split("/")
                 and "\\documentclass" in D["export"].read_bytes(D["snapshot"] + f).decode("utf-8", "replace")]
    ver = re.compile(D["cfg"]["versioned_copy"], re.I)
    stems = {PurePosixPath(r).stem for r in roots}
    roots = [r for r in roots if D["manuscript"] or ver.sub("", PurePosixPath(r).stem) not in stems - {PurePosixPath(r).stem}]
    if not roots:
        return [("manuscript.roots", 0, None, "no .tex with \\documentclass")]
    rows = [("manuscript.roots", len(roots), None, "")]
    head = re.compile(D["cfg"]["notation_heading"], re.I)
    defer = D["ctx"].ph_each["deferential"]
    for root in roots:
        key = f"manuscript.{root}"
        text = _tex_text(D, root, files, set())
        stem = PurePosixPath(root).stem
        pdf = str(PurePosixPath(root).with_suffix(".pdf"))
        pages = _pdf_pages(D["export"].read_bytes(D["snapshot"] + pdf)) if pdf in files else None
        ab = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", text, re.S)
        cites = 0
        if ab:
            for m in re.finditer(r"\\[A-Za-z]*cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", ab.group(1)):
                cites += len([k for k in m.group(1).split(",") if k.strip()])
        copies = sum(1 for f in files if PurePosixPath(f).suffix in (".tex", ".pdf")
                     and PurePosixPath(f).stem != stem and ver.sub("", PurePosixPath(f).stem) == stem)
        rows += [(f"{key}.pages", pages if pages is not None else NO_DATA, None, "" if pdf in files else "no PDF"),
                 (f"{key}.abstract_citations", cites if ab else NO_DATA, None, "" if ab else "no abstract"),
                 (f"{key}.deferential_phrases", sum(len(rx.findall(text)) for rx in defer), None, ""),
                 (f"{key}.notation_table", int(bool(head.search(text))), None, ""),
                 (f"{key}.versioned_copies", copies, None, "")]
    return rows


# ---------------------------------------------------------------------------------------------
# Driver.


def load_config(path: str | None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path:
        with open(path, encoding="utf-8") as f:
            over = json.load(f)
        if not isinstance(over, dict):
            raise SystemExit(f"{path}: expected a JSON object")
        unknown = sorted(set(over) - set(cfg))
        if unknown:
            raise SystemExit(f"{path}: unknown keys {unknown}; see --dump-defaults")
        for k, v in over.items():
            if isinstance(cfg[k], dict) and isinstance(v, dict) and k in ("phrases", "correction_classes"):
                cfg[k] = {**cfg[k], **v}
            else:
                cfg[k] = v
    return cfg


def load_terms(path: str | None) -> list:
    if not path:
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if re.fullmatch(r"[\w\s'-]+", s):
                # A plain word or phrase: whole words, space or hyphen between them, plural allowed.
                words = [re.escape(w) for w in re.split(r"[\s-]+", s) if w]
                pat = r"\b" + r"[\s-]+".join(words) + r"(?:s|es)?\b"
            else:
                pat = s
            out.append((s, re.compile(pat, re.I)))
    return out


def collect(export: Path, project: str | None = None, phrases: str | None = None,
            terms: str | None = None, manuscript: str | None = None,
            snapshot: str = "project") -> list[tuple]:
    """Read an export and return the metric rows: (id, value, n, note, definition)."""
    ex = Export(export)
    project = project or ex.manifest_project()
    if not project:
        raise SystemExit("no --project given and the export's MANIFEST.json names none")
    cfg = load_config(phrases)
    ctx = Ctx(cfg, project)
    snap = ex.root + snapshot.strip("/") + "/"
    D = dict(cfg=cfg, ctx=ctx, export=ex, terms=load_terms(terms), manuscript=manuscript,
             snapshot=snap if ex.under(snap) else None)
    D["threads"] = [read_thread(ex, ctx, r) for r in load_threads(ex, project)]
    rows = []
    for fn in METRICS:
        definition = (fn.__doc__ or "").strip().split("\n\n", 1)[0].replace("\n", " ")
        for mid, value, n, note in fn(D):
            rows.append((mid, NO_DATA if value is None else value, n, note, definition))
    return rows


def fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3f}" if abs(v) < 1 else f"{v:.1f}"
    return str(v)


def render(rows: list[tuple], fmt_: str) -> str:
    if fmt_ == "json":
        return json.dumps([dict(metric=m, value=v, n=n, note=note, definition=d)
                           for m, v, n, note, d in rows], indent=1, ensure_ascii=False) + "\n"
    if fmt_ == "tsv":
        clean = lambda s: str(s).replace("\t", " ").replace("\n", " ")
        lines = ["metric\tvalue\tn\tnote\tdefinition"]
        lines += ["\t".join(clean(x) for x in (m, fmt(v), "" if n is None else n, note, d)) for m, v, n, note, d in rows]
        return "\n".join(lines) + "\n"
    esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
    lines = ["| metric | value | n | note | definition |", "|---|---|---|---|---|"]
    last = None
    for m, v, n, note, d in rows:
        lines.append(f"| {esc(m)} | {esc(fmt(v))} | {'' if n is None else n} | {esc(note)} | {esc(d) if d != last else ''} |")
        last = d
    return "\n".join(lines) + "\n"


def inside_repo(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPO.resolve())
        return True
    except ValueError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("export", nargs="?", help="the Codex export: a .zip or the folder it was extracted into")
    ap.add_argument("--out", help="where to write the table (.md, .tsv or .json); must be outside this repository")
    ap.add_argument("--project", help="the project folder as the sessions recorded it (their cwd); default: MANIFEST.json's project")
    ap.add_argument("--phrases", help="JSON file replacing any default key (see --dump-defaults)")
    ap.add_argument("--terms", help="project-specific coined-term list, one regular expression per line")
    ap.add_argument("--manuscript", help="the paper's root .tex, relative to the snapshot")
    ap.add_argument("--snapshot", default="project", help="the export's project-snapshot folder (default: project)")
    ap.add_argument("--dump-defaults", action="store_true", help="print the default phrase lists and settings as JSON")
    ap.add_argument("--list-metrics", action="store_true", help="print every metric's full definition")
    a = ap.parse_args(argv)
    if a.dump_defaults:
        print(json.dumps(DEFAULTS, indent=1))
        return 0
    if a.list_metrics:
        for fn in METRICS:
            print(fn.__doc__.strip() + "\n")
        return 0
    if not a.export or not a.out:
        ap.error("EXPORT and --out are required")
    out = Path(a.out)
    if inside_repo(out):
        print(f"refusing to write {out}: it is inside the repository, and the table holds the "
              "export owner's data. Write it outside.", file=sys.stderr)
        return 2
    kind = {".md": "md", ".tsv": "tsv", ".json": "json"}.get(out.suffix)
    if kind is None:
        ap.error("--out must end in .md, .tsv or .json")
    rows = collect(Path(a.export), a.project, a.phrases, a.terms, a.manuscript, a.snapshot)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(rows, kind), encoding="utf-8")
    print(f"{len(rows)} rows written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
