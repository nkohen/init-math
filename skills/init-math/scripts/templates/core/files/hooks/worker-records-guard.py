#!/usr/bin/env python3
"""worker-records-guard (PreToolUse, edit and shell): refuse, once, a worker-tier agent's
write to a record the coordinator keeps. A worker returns its findings; the coordinator
records them.

Which agents: those named in project.toml's [tiers] worker_agents (written at init from the
agents' tiers; without the key: worker, exp-worker, lean-worker, lit-search). The harness says
which agent made a call: a call from inside a subagent carries `agent_type` (Claude Code,
probe 2026-11-25 on Write and Bash; Codex, probe 2026-10-08 on shell). A call from the
coordinator carries none and is never touched.

Which writes:
  * any edit under the research questions (project.toml [questions] dir, default
    wiki/questions), the attempt ledger ([attempts] dir, when that module is on) or .gates/;
  * in a conjecture file ([conjectures] dir, default wiki/conjectures), an added or changed
    `status:` line or owner-lever line (`@priority`, `owner-decision:`, `owner-override:`,
    `approved-by:`); other edits to a conjecture file pass;
  * a shell command that runs one of [tiers] worker_refused_commands (the scripts that write
    these records, with their writing subcommands; without the key: bin/gate-stamp). Other
    shell writes (redirections, sed -i) are not parsed.

Refuses once per agent and set of writes; re-issuing the same call proceeds. If the hook
itself breaks, the call goes through and the error is logged (logs/state/hook-errors.log).
Codex: its subagents' edits (apply_patch) are unmeasured; the shell part rests on the probe.
Bypass: WORKER_RECORDS_OK=1 (logged to logs/feedback.jsonl) or HOOKS_QUIET=1.
"""
from __future__ import annotations

import importlib.util
import os
import posixpath
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "worker-records-guard"
DEFAULT_WORKERS = ("exp-worker", "lean-worker", "lit-search", "worker")
CONJ_LINE = re.compile(r"^\s*(?:[-*]\s*)?`?(?:status:|@priority\b|owner-decision:|owner-override:|approved-by:)", re.I)
DEFAULT_COMMANDS = ("bin/gate-stamp",)
# A command starts the line or follows ; & | ( ` or a newline, after any VAR=value words and an
# optional python3 / env / time / exec: `cat bin/x` or `grep -n x bin/x` is a read, not a run.
CMD_POS = r"(?:^|[;&|(`\n])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:python3?|env|time|exec)\s+)?"


def config(root: str) -> tuple[set, list, str, str, str]:
    """(worker-tier agents, refused commands, attempts dir or "", questions dir, conjectures dir)."""
    cfg: dict = {}
    try:
        import tomllib
        with open(Path(root) / "project.toml", "rb") as f:
            cfg = tomllib.load(f)
    except (ImportError, OSError, ValueError):
        pass
    tiers = cfg.get("tiers", {})
    workers = tiers.get("worker_agents")
    if not isinstance(workers, list):
        workers = list(DEFAULT_WORKERS)
    commands = tiers.get("worker_refused_commands")
    if not isinstance(commands, list):
        commands = list(DEFAULT_COMMANDS)
    dirs = [str(cfg.get(k, {}).get("dir", d)).strip("/")
            for k, d in (("attempts", ""), ("questions", "wiki/questions"),
                         ("conjectures", "wiki/conjectures"))]
    return {str(w) for w in workers}, [str(c) for c in commands if str(c).strip()], *dirs


def command_rx(command: str):
    """`bin/x sub` matches a run of `bin/x sub`, `./bin/x  sub` or `/abs/bin/x sub`."""
    words = command.split()
    return re.compile(CMD_POS + r"(?:\S*/)?" + r"\s+".join(re.escape(w) for w in words) + r"(?![\w-])")


def _edits(ev: _payload.Event) -> list:
    """[(project-relative path, added lines, text after)], parsed as owner-lever-check does."""
    spec = importlib.util.spec_from_file_location(
        "owner_lever_check", Path(__file__).resolve().parent / "owner-lever-check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.edits(ev)


def _under(rel: str, d: str) -> bool:
    rel = posixpath.normpath(rel)
    return bool(d) and (rel == d or rel.startswith(d + "/"))


def found_writes(ev: _payload.Event, commands: list, adir: str, qdir: str, cdir: str) -> list[str]:
    out = []
    if ev.action == "edit":
        for rel, added, _ in _edits(ev):
            rel = posixpath.normpath(rel)
            if _under(rel, adir):
                out.append(f"{rel} (the attempt ledger)")
            elif _under(rel, qdir):
                out.append(f"{rel} (a research question)")
            elif _under(rel, ".gates"):
                out.append(f"{rel} (the gate records)")
            elif _under(rel, cdir):
                lines = [ln.strip() for ln in added if CONJ_LINE.match(ln)]
                if lines:
                    out.append(f"{rel} (a conjecture's status or owner-lever line: `{lines[0][:80]}`)")
    elif ev.action == "shell" and ev.command:
        for c in commands:
            if command_rx(c).search(ev.command):
                out.append(f"`{c}` (a command that writes the records)")
    return out


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse" or ev.action not in ("edit", "shell") or not ev.agent_type:
        return
    workers, commands, adir, qdir, cdir = config(ev.root)
    if ev.agent_type not in workers:
        return
    writes = found_writes(ev, commands, adir, qdir, cdir)
    if not writes:
        return
    if os.environ.get("WORKER_RECORDS_OK") == "1":
        _payload.log(ev.root, "feedback", {"kind": "bypass", "text": f"{HOOK}: WORKER_RECORDS_OK=1",
                                           "agent": ev.agent_type, "writes": writes})
        return
    agent_id = str(ev.raw.get("agent_id") or "")
    key = "\n".join([ev.session_id, agent_id or ev.agent_type, *sorted(writes)])
    _payload.nudge_once(
        ev, HOOK, key,
        f"This call from {ev.agent_type} (a worker-tier agent) writes {'; '.join(writes)}. "
        "The coordinator keeps these records: put the change in your return instead (the file, "
        "the line or entry, and the evidence) and the coordinator makes it. Re-issue only if "
        "your brief asks for exactly this write.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
