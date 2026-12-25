#!/usr/bin/env python3
"""worker-records-guard (PreToolUse, edit and shell): refuse once when a worker-tier agent
edits coordinator-kept records (`.gates/`, `docs/design/owner/`, or directories listed in
`project.toml [records] protected_dirs`) or runs commands in `[tiers] worker_refused_commands`.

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
DEFAULT_WORKERS = ("worker", "fix-worker")
DEFAULT_DIRS = (".gates", "docs/design/owner")
CMD_POS = r"(?:^|[;&|(`\n])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:python3?|env|time|exec)\s+)?"


def config(root: str) -> tuple[set[str], list[str], list[str]]:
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
        commands = []
    pdirs = (cfg.get("records") or {}).get("protected_dirs")
    dirs = list(DEFAULT_DIRS)
    if isinstance(pdirs, list):
        for d in pdirs:
            s = str(d).strip("/")
            if s and s not in dirs:
                dirs.append(s)
    return {str(w) for w in workers}, [str(c) for c in commands if str(c).strip()], dirs


def command_rx(command: str):
    words = command.split()
    return re.compile(CMD_POS + r"(?:\S*/)?" + r"\s+".join(re.escape(w) for w in words) + r"(?![\w-])")


def _edits(ev: _payload.Event) -> list:
    spec = importlib.util.spec_from_file_location(
        "owner_lever_check", Path(__file__).resolve().parent / "owner-lever-check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.edits(ev)


def _under(rel: str, d: str) -> bool:
    rel = posixpath.normpath(rel)
    return bool(d) and (rel == d or rel.startswith(d + "/"))


def found_writes(ev: _payload.Event, commands: list[str], dirs: list[str]) -> list[str]:
    out = []
    if ev.action == "edit":
        for rel, _, _ in _edits(ev):
            rel = posixpath.normpath(rel)
            for d in dirs:
                if _under(rel, d):
                    out.append(f"{rel} (coordinator/owner record under {d}/)")
                    break
    elif ev.action == "shell" and ev.command:
        for c in commands:
            if command_rx(c).search(ev.command):
                out.append(f"`{c}` (a command that writes protected records)")
    return out


def main(ev: _payload.Event) -> None:
    if ev.event != "PreToolUse" or ev.action not in ("edit", "shell") or not ev.agent_type:
        return
    workers, commands, dirs = config(ev.root)
    if ev.agent_type not in workers:
        return
    writes = found_writes(ev, commands, dirs)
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
        "The coordinator keeps these records: put the change in your return instead. "
        "Re-issue only if your brief explicitly asks for this write.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
