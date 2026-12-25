"""Shared runtime for this project's hooks (stdlib only).

Every hook is one Python script that works under any supported harness. The harness
passes a JSON payload on stdin; the registration adds `--harness claude|codex`.
`read_event()` normalizes it into an Event:

    event       PreToolUse | PostToolUse | PostToolUseFailure | Stop | SessionStart |
                SubagentStop | SubagentStart (Codex) | SessionEnd (Claude)
    action      shell | edit | spawn | ask | wakeup | other | None (Stop etc.)
    tool_name   the harness's own tool name
    command     shell command (shell), or patch text (Codex apply_patch)
    paths       files an edit touches
    prompt      a spawned agent's brief (spawn); "" when the harness hides it
    prompt_hidden  True when the harness passed the brief encrypted (Codex does: a hook
                sees the agent type but never the brief's text — probe 2026-10-08)
    agent_type  a spawned agent's type (spawn, SubagentStart/Stop), or the type of the
                subagent a call comes from (both harnesses add it, with `agent_id`, to a
                subagent's own calls: Codex probe 2026-10-08, Claude probe 2026-11-25); ""
                on the main thread's calls
    report      the subagent's final reply (SubagentStop)
    background  True if a shell call was launched in the background
    transcript_path  or None — every hook must work without it
    cwd, root   working dir and the project root
    raw         the original payload

Responses:
    block(reason)            refuse the tool call (exit 2, reason to the agent)
    nudge_once(ev, key, msg) refuse ONCE per distinct key; re-issuing proceeds
    stop_continue(ev, msg)   at Stop: ask the agent to keep going (once per key)
    allow()                  exit 0

Failure policy (docs/discipline/hook-authoring.md): a hook that crashes fails OPEN (the
tool call proceeds) but never SILENTLY — `run(main)` prints a warning on stderr and
appends the traceback to logs/state/hook-errors.log.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path


def _reexec_modern() -> None:
    """Hooks need Python >= 3.11 (tomllib). A harness starts them with the first `python3` on
    the path, which can be older (macOS's /usr/bin/python3 is 3.8 or 3.9), and every hook that
    reads project.toml would crash before its fail-open wrapper ran. Re-run the same hook, with
    the same arguments and the unread stdin, under the newest Python >= 3.11 found (the same
    search as bin/_py311.py); with none found, say so on stderr and carry on."""
    if sys.version_info >= (3, 11):
        os.environ.pop("HOOK_PY_REEXEC", None)  # so a hook or script this one starts can re-run too
        return
    if os.environ.get("HOOK_PY_REEXEC"):
        return
    import shutil
    names = ("python3.14", "python3.13", "python3.12", "python3.11")
    cands = [os.environ.get("HOOK_PYTHON", "")] + [shutil.which(n) or "" for n in names]
    cands += [f"{d}/{n}" for d in ("/opt/homebrew/bin", "/usr/local/bin") for n in names]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            os.environ["HOOK_PY_REEXEC"] = "1"
            os.execv(c, [c, sys.argv[0]] + sys.argv[1:])
    print(f"WARNING: hook {sys.argv[0]} runs under Python {sys.version.split()[0]} and no "
          "Python >= 3.11 was found (set HOOK_PYTHON); hooks that read project.toml will "
          "crash and be skipped", file=sys.stderr)


_reexec_modern()

# Harness tool names -> semantic action.
_ACTIONS = {
    "Bash": "shell", "shell": "shell", "exec_command": "shell", "local_shell": "shell",
    "run_command": "shell",
    "Write": "edit", "Edit": "edit", "MultiEdit": "edit", "NotebookEdit": "edit",
    "apply_patch": "edit", "write_file": "edit", "edit_file": "edit",
    "Agent": "spawn", "Task": "spawn", "spawn_agent": "spawn",
    # Codex 0.161 names the multi-agent tools "collaboration" + tool (probe 2026-10-08)
    "collaborationspawn_agent": "spawn",
    "invoke_subagent": "spawn",
    "AskUserQuestion": "ask", "ask_question": "ask",
    "ScheduleWakeup": "wakeup", "schedule": "wakeup",
    "Skill": "skill",
    "search_web": "web", "WebSearch": "web", "WebFetch": "web",
}
_PATCH_PATH = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
_PATCH_MOVE = re.compile(r"^\*\*\* Move to: (.+)$", re.M)
# Codex passes a spawned agent's brief as an opaque token (Fernet-style, "gAAAAA...").
_OPAQUE = re.compile(r"^gAAAAA[A-Za-z0-9_=-]{20,}$")


@dataclass
class Event:
    harness: str
    event: str
    action: str | None
    tool_name: str = ""
    command: str = ""
    paths: list[str] = field(default_factory=list)
    prompt: str = ""
    prompt_hidden: bool = False
    agent_type: str = ""
    report: str = ""
    background: bool = False
    transcript_path: str | None = None
    cwd: str = ""
    root: str = ""
    session_id: str = ""
    raw: dict = field(default_factory=dict)


def _harness_from_argv(argv: list[str]) -> str:
    for i, a in enumerate(argv):
        if a == "--harness" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--harness="):
            return a.split("=", 1)[1]
    return "unknown"


def project_root(cwd: str = "") -> str:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return env
    here = Path(__file__).resolve()
    if here.parent.name == "hooks" and (here.parents[1] / "project.toml").is_file():
        return str(here.parents[1])
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd or None,
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd or os.getcwd()


_SHELLS = {"sh", "bash", "zsh", "dash"}


def _argv_to_command(argv: list) -> str:
    """An argv-list command as the shell text that runs: `[bash, -lc, SCRIPT]` -> SCRIPT,
    anything else shell-quoted (so an argument with spaces stays one argument)."""
    argv = [str(a) for a in argv]
    if len(argv) >= 3 and os.path.basename(argv[0]) in _SHELLS and argv[1] in ("-c", "-lc", "-ic"):
        return argv[2]
    return shlex.join(argv)


def _ag_tool_input(tool: str, raw_args: dict) -> dict:
    """Translate Antigravity toolCall.args into Claude-shaped tool_input."""
    ti = dict(raw_args)
    if tool == "run_command":
        if "CommandLine" in raw_args:
            ti["command"] = raw_args["CommandLine"]
        wba = raw_args.get("WaitMsBeforeAsync")
        ti["run_in_background"] = bool(
            raw_args.get("IsDaemon")
            or (isinstance(wba, (int, float)) and not isinstance(wba, bool) and wba <= 1000)
        )
    elif tool == "write_file":
        if "Path" in raw_args:
            ti["file_path"] = raw_args["Path"]
        if "Content" in raw_args:
            ti["content"] = raw_args["Content"]
    elif tool == "edit_file":
        if "Path" in raw_args:
            ti["file_path"] = raw_args["Path"]
        if "Target" in raw_args:
            ti["old_string"] = raw_args["Target"]
        if "Replacement" in raw_args:
            ti["new_string"] = raw_args["Replacement"]
        if isinstance(raw_args.get("Edits"), list):
            ti["edits"] = [
                {"old_string": e.get("Target", ""), "new_string": e.get("Replacement", "")}
                for e in raw_args["Edits"] if isinstance(e, dict)
            ]
    elif tool == "invoke_subagent":
        if "Prompt" in raw_args:
            ti["prompt"] = raw_args["Prompt"]
        if "TypeName" in raw_args:
            ti["subagent_type"] = raw_args["TypeName"]
        if "Role" in raw_args:
            ti["description"] = raw_args["Role"]
    elif tool == "swarm" and raw_args.get("action") == "add":
        if "brief" in raw_args:
            ti["prompt"] = raw_args["brief"]
        if "name" in raw_args:
            name = str(raw_args["name"])
            ti["description"] = name
            ti["subagent_type"] = re.sub(r"-\d+$", "", name)
        if raw_args.get("model"):
            ti["model"] = str(raw_args["model"])
        if raw_args.get("workspace"):
            ti["workspace"] = str(raw_args["workspace"])
    elif tool == "ask_question" and isinstance(raw_args.get("questions"), list):
        qs = []
        for q in raw_args["questions"]:
            if not isinstance(q, dict):
                continue
            opts = []
            for o in q.get("options") or []:
                if isinstance(o, dict):
                    opts.append(o)
                else:
                    s = str(o)
                    opts.append({"label": s, "description": s})
            qs.append({
                "question": q.get("question", ""),
                "multiSelect": bool(q.get("is_multi_select", q.get("multiSelect", False))),
                "options": opts,
            })
        ti["questions"] = qs
    elif tool == "schedule":
        if "DurationSeconds" in raw_args:
            ti["delaySeconds"] = raw_args["DurationSeconds"]
        if "Prompt" in raw_args:
            ti["prompt"] = raw_args["Prompt"]
    return ti


AG_SESSIONS = "antigravity-sessions.json"
AG_PENDING_S = 300
AG_KEEP = 200
_AG_CHILD_CID = re.compile(r"(?:agent|conversation)[_ ]?id[\"'\\]*\s*[:=]\s*[\"'\\]*([A-Za-z0-9_-]{6,})", re.I)
_AG_USER_REQ = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)


def ag_user_text(content) -> str | None:
    """Extract the human message from an Antigravity USER_INPUT content field."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = [str(b.get("text") or "") for b in content
                 if isinstance(b, dict) and b.get("type") in ("text", "input_text")]
        text = "\n".join(parts)
    else:
        return None
    m = _AG_USER_REQ.search(text)
    if m:
        text = m.group(1)
    else:
        s = text.lstrip()
        if not s or s.startswith("<") or s.startswith("# AGENTS.md instructions"):
            return None
    return text.strip() or None


def ag_planner_text(rec: dict) -> str:
    """Extract visible assistant text from an Antigravity PLANNER_RESPONSE record."""
    if rec.get("type") != "PLANNER_RESPONSE":
        return ""
    for key in ("content", "response", "text"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, list):
            parts = [str(b.get("text") or b.get("content") or "") for b in val
                     if isinstance(b, dict) and b.get("type", "text") in ("text", "output_text")]
            joined = "\n".join(p for p in parts if p)
            if joined.strip():
                return joined
    parts = rec.get("parts")
    if isinstance(parts, list):
        texts = [str(b.get("text") or "") for b in parts
                 if isinstance(b, dict) and isinstance(b.get("text"), str)]
        joined = "\n".join(t for t in texts if t)
        if joined.strip():
            return joined
    return ""


def _ag_last_assistant_text(transcript_path: str | None) -> str:
    if not transcript_path:
        return ""
    p = Path(transcript_path)
    if not p.is_file():
        return ""
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2_000_000))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    recs = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            recs.append(r)
    start = max((i for i, r in enumerate(recs)
                 if r.get("type") == "USER_INPUT" and ag_user_text(r.get("content"))), default=-1) + 1
    final = ""
    for r in recs[start:]:
        t = ag_planner_text(r)
        if t:
            final = t
    return final


def _antigravity_sessions(ev: Event, is_child: bool) -> Event:
    try:
        import fcntl
    except ImportError:
        fcntl = None
    now = time.time()
    tid = str(ev.raw.get("tool_use_id") or "")
    try:
        with open(state_dir(ev.root) / AG_SESSIONS, "a+", encoding="utf-8") as fh:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_EX)
            fh.seek(0)
            try:
                st = json.loads(fh.read() or "{}")
            except ValueError:
                st = {}
            pending = [p for p in st.get("pending", []) if now - p.get("t", 0) < AG_PENDING_S]
            sub = dict(st.get("sub", {}))
            if ev.event == "PreToolUse" and ev.action == "spawn" and not is_child:
                if not tid or not any(p.get("id") == tid for p in pending):
                    pending.append({"agent": ev.agent_type, "t": now, "id": tid})
            elif ev.event == "PostToolUse" and ev.action == "spawn" and not is_child:
                if tid:
                    pending = [p for p in pending if p.get("id") != tid]
                resp = ev.raw.get("tool_response")
                if resp:
                    m = _AG_CHILD_CID.search(resp if isinstance(resp, str) else json.dumps(resp))
                    if m:
                        sub[m.group(1)] = ev.agent_type or "subagent"
            elif is_child and ev.session_id and ev.session_id not in sub and pending:
                # LIFO fallback: a PreToolUse-denied spawn stays in `pending`, so popping newest
                # avoids misattributing an earlier denied call to the newly started child.
                sub[ev.session_id] = pending.pop()["agent"] or "subagent"
            sub = dict(list(sub.items())[-AG_KEEP:])
            fh.seek(0)
            fh.truncate()
            fh.write(json.dumps({"pending": pending, "sub": sub}, sort_keys=True) + "\n")
    except OSError:
        sub = {}
    if is_child:
        agent = sub.get(ev.session_id) or "subagent"
        if not ev.agent_type:
            ev.agent_type = agent
        ev.raw["agent_id"] = ev.session_id
        ev.raw["agent_type"] = agent
        if ev.event == "Stop":
            ev.event = "SubagentStop"
            ev.report = str(
                ev.raw.get("last_assistant_message")
                or ev.raw.get("result")
                or _ag_last_assistant_text(ev.transcript_path)
                or ""
            )
        elif ev.event == "SessionStart":
            ev.event = "SubagentStart"
    return ev


def normalize(payload: dict, harness: str) -> Event:
    global _ACTIVE_HARNESS, _ACTIVE_EVENT
    if harness == "antigravity":
        ev_name = str(payload.get("hookEventName") or payload.get("event") or "")
        if ev_name:
            _ACTIVE_EVENT = ev_name
        tc = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool = str(tc.get("name") or payload.get("tool_name") or "")
        raw_args = tc.get("args") if isinstance(tc.get("args"), dict) else (payload.get("tool_input") or {})
        if not isinstance(raw_args, dict):
            raw_args = {"command": str(raw_args)}
        ti = _ag_tool_input(tool, raw_args)
        syn = dict(payload)
        syn["_ag"] = payload
        if tool and "tool_name" not in syn:
            syn["tool_name"] = tool
        syn["tool_input"] = ti
        if "result" in payload and "tool_response" not in syn:
            syn["tool_response"] = payload.get("result", "")
        if tc.get("id") and "tool_use_id" not in syn:
            syn["tool_use_id"] = str(tc["id"])
        cid = str(payload.get("conversationId") or payload.get("session_id") or "")
        root_cid = str(payload.get("rootConversationId") or "")
        if cid and "session_id" not in syn:
            syn["session_id"] = cid
        if "model" not in syn:
            syn["model"] = str(payload.get("modelName") or "")
        if "prompt" not in syn:
            syn["prompt"] = str(payload.get("lastUserInput") or "")
        exec_num = payload.get("executionNum") or 0
        syn["stop_hook_active"] = bool(payload.get("continuationActive") or (isinstance(exec_num, int) and exec_num > 0))
        payload_for_fields = syn
    else:
        ev_name = payload.get("hook_event_name") or payload.get("event") or ""
        tool = payload.get("tool_name") or ""
        ti = payload.get("tool_input") or {}
        if not isinstance(ti, dict):
            ti = {"command": str(ti)}
        payload_for_fields = payload

    action = _ACTIONS.get(tool, "other") if tool else None
    if tool == "swarm":
        action = "spawn" if raw_args.get("action") == "add" else "other"
    command, paths, prompt, background, hidden = "", [], "", False, False
    agent_type = str(payload_for_fields.get("agent_type") or "")
    if action == "shell":
        cmd = ti.get("command", "")
        command = _argv_to_command(cmd) if isinstance(cmd, list) else str(cmd)
        background = bool(ti.get("run_in_background"))
    elif action == "edit":
        if tool == "apply_patch":
            command = str(ti.get("command") or ti.get("patch") or ti.get("input") or "")
            paths = _PATCH_PATH.findall(command) + _PATCH_MOVE.findall(command)
        else:
            fp = ti.get("file_path") or ti.get("notebook_path") or ti.get("path")
            if fp:
                paths = [str(fp)]
    elif action == "spawn":
        prompt = str(ti.get("prompt") or ti.get("message") or ti.get("task") or ti.get("instructions") or "")
        if _OPAQUE.match(prompt.strip()):
            prompt, hidden = "", True
        agent_type = str(ti.get("subagent_type") or ti.get("agent_type") or ti.get("agent") or "")
    cwd = payload_for_fields.get("cwd") or payload_for_fields.get("working_dir") or os.getcwd()
    tp = payload_for_fields.get("transcript_path") or payload_for_fields.get("transcriptPath") or None
    ev = Event(
        harness=harness, event=ev_name, action=action, tool_name=tool, command=command,
        paths=paths, prompt=prompt, prompt_hidden=hidden, agent_type=agent_type,
        report=str(payload_for_fields.get("last_assistant_message") or "") if ev_name == "SubagentStop" else "",
        background=background,
        transcript_path=tp, cwd=cwd,
        root=project_root(cwd), session_id=str(payload_for_fields.get("session_id") or ""), raw=payload_for_fields,
    )
    if harness == "antigravity":
        root_cid = str(payload.get("rootConversationId") or "")
        is_child = bool(root_cid and ev.session_id and root_cid != ev.session_id)
        ev = _antigravity_sessions(ev, is_child)
    _ACTIVE_HARNESS = ev.harness
    _ACTIVE_EVENT = ev.event
    return ev


def read_event(argv: list[str] | None = None, stdin=None) -> Event:
    argv = sys.argv[1:] if argv is None else argv
    data = (stdin or sys.stdin).read()
    payload = json.loads(data) if data.strip() else {}
    if not isinstance(payload, dict):
        raise ValueError("hook payload is not a JSON object")
    return normalize(payload, _harness_from_argv(argv))


# --- briefs kept in a file ---------------------------------------------------
# A dispatch prompt often points at its brief instead of holding it ("brief: work/x/scratch/
# brief.md", "Read and follow scratch/brief-review.md"). The dispatch hooks read that file as
# part of the brief, so a tie block, a scoping line or a target line written there counts.
# A brief file is one the prompt names after "brief:", or a .md/.txt path named like a brief
# (brief*, *-task*, a briefs/ folder: the names bin/doctor's scratch rule treats as briefs).
# One outside the project is read only when named like a brief (agents keep briefs in a
# scratchpad). At most three files, about 200 KB each.
_BRIEF_NAMED = re.compile(r"\bbrief(?: file)?\s*(?::|is in|at)\s*`?([A-Za-z0-9_./~-]+\.(?:md|txt))", re.I)
_PATHISH = re.compile(r"(?<![\w/.~-])[A-Za-z0-9_./~-]*[A-Za-z0-9_-]\.(?:md|txt)\b")
_BRIEF_STEM = re.compile(r"(?:^|[-_.])(?:brief|task)(?:[-_.]|$)", re.I)
BRIEF_CAP = 200_000
# A reviewer brief names its target on a line of its own ("Reviewed: <path>", the gate-chain
# brief form; FILE: and Target: also count). Other paths in it are cited evidence.
TARGET_LINE = re.compile(r"^\s*(?:\*\*|__)?(?:Reviewed|Target|FILE)(?:\*\*|__)?\s*:(?:\*\*|__)?(.*)$", re.I | re.M)
_NEGATED = re.compile(r"\b(?:do not|don't|never)\s+(?:open|edit|read|review)\b", re.I)


def brief_files(prompt: str, root: str) -> list[Path]:
    base = Path(root).resolve()
    named = [m.group(1) for m in _BRIEF_NAMED.finditer(prompt)]
    out: list[Path] = []
    for tok in named + [m.group(0) for m in _PATHISH.finditer(prompt)]:
        p = Path(tok).expanduser()
        try:
            p = (p if p.is_absolute() else base / p).resolve()
        except (OSError, RuntimeError):
            continue
        briefish = bool(_BRIEF_STEM.search(p.stem)) or "briefs" in p.parts[:-1]
        inside = base in p.parents
        if not ((tok in named and inside) or briefish) or p in out or not p.is_file():
            continue
        out.append(p)
        if len(out) == 3:
            break
    return out


def brief_text(prompt: str, root: str) -> str:
    """The prompt plus the text of the brief files it points to."""
    text = prompt
    for p in brief_files(prompt, root):
        try:
            with open(p, "rb") as fh:
                text += "\n" + fh.read(BRIEF_CAP).decode("utf-8", "replace")
        except OSError:
            continue
    return text


def target_text(text: str) -> str:
    """The brief's target lines when it has any, else the whole text."""
    lines = TARGET_LINE.findall(text)
    return "\n".join(lines) if lines else text


# A brief that only applies a review's fixes or changes wording marks itself with a line
# `kind: fix` or `kind: wording`; the tie and scan nudges stay silent on it.
_FIX_KIND = re.compile(r"^[ \t>*_-]*kind[*_]*:[*_ \t]*(fix|wording)(?:[- ](?:round|only))?\b", re.I | re.M)


def fix_kind(text: str) -> str:
    """"fix" or "wording" when the brief marks itself as a fix round or a wording-only
    change, else ""."""
    m = _FIX_KIND.search(text)
    return m.group(1).lower() if m else ""


def reviewer_names(root: str, base: frozenset = frozenset()) -> set:
    """The reviewer agents this project gates on: `base` plus every name in project.toml's
    [gates.verdicts] and [gates.failing] (so a harness-specific reviewer is named only where the
    project has it)."""
    names = set(base)
    try:
        import tomllib
        with open(os.path.join(root, "project.toml"), "rb") as fh:
            gates = tomllib.load(fh).get("gates", {})
    except (OSError, ValueError, ImportError):
        return names
    for table in ("verdicts", "failing"):
        names.update(k for k in (gates.get(table) or {}) if isinstance(k, str))
    return names


def negated(text: str, start: int) -> bool:
    """Whether the mention at `start` sits in a "do not open/edit/read/review" clause."""
    clause = max(text.rfind("\n", 0, start), text.rfind(";", 0, start), text.rfind(". ", 0, start)) + 1
    return bool(_NEGATED.search(text[clause:start]))


# --- responses -------------------------------------------------------------

# Active hook context (set by normalize/read_event/run) for allow()/block().
_ACTIVE_HARNESS = ""
_ACTIVE_EVENT = ""


def allow() -> None:
    if _ACTIVE_HARNESS == "antigravity" and _ACTIVE_EVENT in (
        "PostToolUse", "Stop", "SessionStart", "PreInvocation", "PostInvocation",
        "SubagentStop", "SubagentStart",
    ):
        print("{}")
    sys.exit(0)


def block(reason: str) -> None:
    if _ACTIVE_HARNESS == "antigravity":
        if _ACTIVE_EVENT == "PreToolUse":
            print(json.dumps({"decision": "deny", "reason": reason}))
        else:
            print("{}")
        sys.exit(0)
    print(reason, file=sys.stderr)
    sys.exit(2)


def post_nudge(ev: Event, hook: str, message: str) -> None:
    """Deliver a PostToolUse nudge: stderr+exit 2 on Claude/Codex, queued PreInvocation inject on Antigravity."""
    text = message if message.startswith(f"[{hook}]") else f"[{hook}] {message}"
    if ev.harness == "antigravity":
        cid = ev.session_id or "default"
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in cid)
        p = state_dir(ev.root) / "pending"
        p.mkdir(parents=True, exist_ok=True)
        with open(p / f"{safe}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"hook": hook, "message": text}) + "\n")
        allow()
    block(text)


def state_dir(root: str) -> Path:
    d = Path(root) / "logs" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _seen(root: str, hook: str, key: str) -> bool:
    """Record `key` for `hook`; return True if it was already recorded."""
    f = state_dir(root) / f"{hook}.seen"
    h = hashlib.sha256(key.encode()).hexdigest()[:16]
    try:
        seen = set(f.read_text().split())
    except FileNotFoundError:
        seen = set()
    if h in seen:
        return True
    with open(f, "a") as fh:
        fh.write(h + "\n")
    return False


def nudge_once(ev: Event, hook: str, key: str, message: str) -> None:
    """Refuse the first time `key` is seen; let an identical re-issue through."""
    if os.environ.get("HOOKS_QUIET") == "1":
        allow()
    if _seen(ev.root, hook, key):
        allow()
    log(ev.root, "nudges", {"hook": hook, "key": key[:200]})
    block(f"[{hook}] {message}\n(Nudge, not a ban: re-issue the same call to proceed.)")


def stop_continue(ev: Event, hook: str, key: str, message: str) -> None:
    """At a Stop event, ask the agent to continue — once per key. HOOKS_QUIET=1 silences it."""
    if os.environ.get("HOOKS_QUIET") == "1" or ev.event != "Stop":
        allow()
    if ev.harness == "antigravity" and ev.raw.get("stop_hook_active"):
        allow()
    if _seen(ev.root, hook, key):
        allow()
    log(ev.root, "nudges", {"hook": hook, "key": key[:200]})
    if ev.harness == "codex":
        print(json.dumps({"decision": "block", "reason": f"[{hook}] {message}"}))
        sys.exit(0)
    if ev.harness == "antigravity":
        print(json.dumps({"decision": "continue", "reason": f"[{hook}] {message}"}))
        sys.exit(0)
    block(f"[{hook}] {message}")


# The session of the event being handled (set by run()): rows a hook logs record the chat
# they came from, as bin/journal's rows do.
_SESSION = ""


def log(root: str, name: str, record: dict) -> None:
    """Append one JSON line to logs/<name>.jsonl (append-only), tagged with the payload's
    session id when there is one."""
    d = Path(root) / "logs"
    d.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **record}
    if _SESSION and "session" not in rec:
        rec.update(session=_SESSION, session_src="payload")
    with open(d / f"{name}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")


# --- the owner's last structured question ------------------------------------
# hooks/ask-owner-nudge.py records when a structured question reached the owner (PostToolUse
# on the ask tool). The ask nudges stay silent for OWNER_ASK_QUIET seconds after it, so a
# decision walkthrough the owner asked for is not refused question by question.
OWNER_ASKED = "owner-asked.last"
OWNER_ASK_QUIET = 30 * 60


def mark_owner_asked(root: str) -> None:
    try:
        (state_dir(root) / OWNER_ASKED).write_text(f"{time.time()}\n")
    except OSError:
        pass


def owner_asked_recently(root: str, window: float = OWNER_ASK_QUIET) -> bool:
    try:
        t = float((Path(root) / "logs" / "state" / OWNER_ASKED).read_text().strip())
    except (OSError, ValueError):
        return False
    return 0 <= time.time() - t < window


ALIVE = "harness-hooks-seen"


def _note_main_session(root: str, session: str, now: float) -> None:
    """Record this main session in logs/state/main-sessions.json on every harness (so concurrent
    Claude + Antigravity coordinators in one checkout see each other)."""
    if not session:
        return
    try:
        sf = state_dir(root) / "main-sessions.json"
        try:
            seen = json.loads(sf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        if not isinstance(seen, dict):
            seen = {}
        seen = {k: v for k, v in seen.items() if isinstance(v, (int, float)) and now - v < 3 * 86400}
        seen[session] = now
        sf.write_text(json.dumps(seen, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass


def mark_alive(ev: Event) -> None:
    """Record that the harness itself ran a hook in this project: when, in which session and,
    for the main thread, on which model. Stores per-harness entries under `by_harness` so
    dual-harness projects never mistake one harness's stamp for another's."""
    if not ev.session_id:
        return
    try:
        f = state_dir(ev.root) / ALIVE
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            rec = {}
        if not isinstance(rec, dict):
            rec = {}
        now = time.time()
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        by_h = rec.get("by_harness")
        if not isinstance(by_h, dict):
            by_h = {}
        hrec = dict(by_h.get(ev.harness) or {})
        hrec.update(harness=ev.harness, session=ev.session_id, epoch=now, ts=ts)
        is_main = not ev.agent_type and not ev.raw.get("agent_id")
        if is_main:
            hrec.update(main_session=ev.session_id, main_epoch=now,
                        main_model=str(ev.raw.get("model") or ""))
        by_h[ev.harness] = hrec
        rec["by_harness"] = by_h
        rec.update(harness=ev.harness, session=ev.session_id, epoch=now, ts=ts)
        if is_main:
            rec.update(main_session=ev.session_id, main_epoch=now,
                       main_model=str(ev.raw.get("model") or ""))
        f.write_text(json.dumps(rec, sort_keys=True) + "\n")
        if is_main:
            _note_main_session(ev.root, ev.session_id, now)
    except OSError:
        pass


def run(main, hook: str) -> None:
    """Run `main(event)`; on an unexpected error fail OPEN but loudly."""
    global _ACTIVE_HARNESS, _ACTIVE_EVENT
    _ACTIVE_HARNESS = _harness_from_argv(sys.argv[1:])
    _ACTIVE_EVENT = ""
    try:
        ev = read_event()
    except Exception:  # malformed payload: fail open, loudly
        _fail(hook, project_root(os.getcwd()))
        return
    mark_alive(ev)
    global _SESSION
    _SESSION = ev.session_id
    try:
        main(ev)
    except SystemExit:
        raise
    except Exception:
        _fail(hook, ev.root)
    allow()


def _fail(hook: str, root: str) -> None:
    tb = traceback.format_exc()
    print(f"WARNING: hook {hook} crashed and was skipped (failing open). "
          f"Traceback in logs/state/hook-errors.log", file=sys.stderr)
    try:
        with open(state_dir(root) / "hook-errors.log", "a") as f:
            f.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} {hook}\n{tb}\n")
    except OSError:
        print(tb, file=sys.stderr)
    if _ACTIVE_HARNESS == "antigravity" and _ACTIVE_EVENT in (
        "PostToolUse", "Stop", "SessionStart", "PreInvocation", "PostInvocation",
        "SubagentStop", "SubagentStart",
    ):
        print("{}")
    sys.exit(0)
