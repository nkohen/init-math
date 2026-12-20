"""Google Antigravity adapter (agy CLI, Antigravity App, Antigravity IDE).

Sources:
  * Antigravity built-in customization docs (agy-customizations SKILL.md, hooks.md,
    rules.md, skills.md, plugins.md, migrate-agent-settings/SKILL.md).
  * Phase 1 P0 live probe (tests/probe/antigravity-probe.md) run 2026-12-09 on
    Antigravity 2.0 / agy 1.5.26; captured payloads in tests/payloads/antigravity/.
  * `agy plugin validate --strict --json` schema checks run 2026-12-09.

Key P0 facts this file relies on:
  * `PreToolUse` returning `{}` DENIES the tool call with an empty reason; empty stdout +
    exit 0 allows cleanly without bypassing user permission prompts. Never emit
    `{"decision": "allow"}`.
  * `PreToolUse` `block()` prints `{"decision": "deny", "reason": ...}` and exits 0
    (user/workspace hooks fail open on non-zero exit codes).
  * `PostToolUse` DOES carry `"result"` in stdin (`"Command exited with code N..."`),
    contrary to hooks.md L283, and outputs `{}` (or `overwriteResult`). Nudges from
    `PostToolUse` queue into `logs/state/pending/<cid>.jsonl` and drain in `PreInvocation`.
  * Matcher alternation uses bare `|` (`"write_file|edit_file"`), NOT `\\|` (hooks.md L115).
  * Hook commands run with cwd = `<project>/.agents/`, so commands use `python3 ../<script>`.
  * `Stop` `continuationActive` stayed `false` at `executionNum: 1` after `decision: continue`;
    `_payload.py` guards with `executionNum > 0` and per-key `_seen`.
  * Agent `model:` in `.agents/plugins/<slug>-agents/agents/*.md` ONLY accepts model tiers
    (`inherit`, `pro`, `flash`, `flash_lite`); concrete model IDs are skipped by the loader.
    Omitted `tools:` defaults to a small read-only set, so every agent emits explicit `tools:`.
"""
from __future__ import annotations

import json
import shlex

from .base import Adapter, Agent, HookReg

# Antigravity native tool names for agent `tools:` frontmatter (migrate-agent-settings + P0).
ALL_AGENT_TOOLS = (
    "read_file",
    "edit_file",
    "write_file",
    "run_command",
    "manage_task",
    "search_web",
)

AGENT_TOOL_MAP = {
    "Read": ("read_file",),
    "Glob": ("read_file",),
    "Grep": ("read_file",),
    "Edit": ("edit_file",),
    "MultiEdit": ("edit_file",),
    "Write": ("write_file",),
    "NotebookEdit": ("edit_file",),
    "Bash": ("run_command", "manage_task"),
    "WebSearch": ("search_web",),
    "WebFetch": ("search_web",),
}

# Heavy hooks that scan transcripts, git diffs, or multiple files get a 60s timeout
# (Antigravity's default is 30s).
_HEAVY_HOOKS = frozenset({
    "hooks/guard.py",
    "hooks/lit-search-gate.py",
    "hooks/stale-scan-after-edit.py",
    "hooks/stale-scan-predispatch.py",
    "hooks/usage-log.py",
})

_FLAT_EVENTS = frozenset({"SessionStart", "PreInvocation", "PostInvocation", "Stop"})
_GROUPED_EVENTS = frozenset({"PreToolUse", "PostToolUse"})


def _map_agent_tools(tools: list[str]) -> list[str]:
    if not tools:
        return list(ALL_AGENT_TOOLS)
    out: list[str] = []
    for t in tools:
        mapped = AGENT_TOOL_MAP.get(t, (t,))
        for m in mapped:
            if m not in out:
                out.append(m)
    return out


class AntigravityAdapter(Adapter):
    name = "antigravity"
    CAPS = {
        "background_callback": True,   # run_command background tasks + completion notice
        "resume_subagent": True,       # send_message to subagent conversationId
        "schedule_wakeup": True,       # schedule one-shot timer
        "ask_tool": True,              # ask_question (captured P0)
        "ask_async": False,            # ask_question waits for answer
        "transcripts": True,           # transcript_full.jsonl / transcript.jsonl (captured P0)
        "hook_spawn": True,            # PreToolUse on invoke_subagent (documented)
        "spawn_brief_visible": True,   # invoke_subagent Prompt is plain text (documented)
        "tool_allowlist": True,        # explicit agent `tools:` frontmatter (validated)
        "subagents": True,             # .agents/plugins/<slug>-agents/agents/*.md (validated)
    }
    VERIFIED = {
        "background_callback": False,
        "resume_subagent": False,
        "schedule_wakeup": True,
        "ask_tool": True,
        "ask_async": True,
        "transcripts": True,
        "hook_spawn": True,
        "spawn_brief_visible": True,
        "tool_allowlist": False,
        "subagents": True,
    }
    MATCHERS = {
        "shell": "run_command",
        "edit": "write_file|edit_file",
        "spawn": "invoke_subagent|swarm",
        "ask": "ask_question",
        "wakeup": "schedule",
        "skill": None,    # Antigravity reads SKILL.md via read_file; no dedicated Skill tool
        "search": None,   # Antigravity has no native grep/glob tool
        "web": "search_web",
    }
    SUPPORTED_EVENTS = ("SessionStart", "PreToolUse", "PostToolUse",
                        "PreInvocation", "PostInvocation", "Stop")
    skills_dir = ".agents/skills"
    context_files = ("AGENTS.md",)
    coordinator_file = "COORDINATOR.md"

    def _plugin_dir(self) -> str:
        return f".agents/plugins/{self.project_slug}-agents"

    def extra_files(self) -> dict[str, str]:
        manifest = {
            "name": f"{self.project_slug}-agents",
            "version": "0.1.0",
            "description": f"Research agents for {self.project_name}",
        }
        return {f"{self._plugin_dir()}/plugin.json": json.dumps(manifest, indent=2) + "\n"}

    def agent_path(self, agent: Agent) -> str:
        return f"{self._plugin_dir()}/agents/{agent.name}.md"

    def render_agent(self, agent: Agent) -> str:
        body = agent.body.lstrip("\n")
        if agent.sandbox == "read-only":
            body = (
                "You are READ-ONLY: do not create, edit, or delete files and do not run "
                "commands that change repository state.\n\n" + body
            )
        mapped_tools = _map_agent_tools(agent.tools)
        lines = [
            "---",
            f"name: {agent.name}",
            f"description: {' '.join(agent.description.split())}",
            f"model: {self.agent_model(agent)}",
            "subagent: true",
            "mainAgent: false",
            f"tools: [{', '.join(mapped_tools)}]",
        ]
        if "effort" in agent.pinned.get(self.name, {}):
            lines.append(f"effort: {agent.pinned[self.name]['effort']}")
        lines.append("---")
        return "\n".join(lines) + "\n" + body

    def hook_command(self, script: str) -> str:
        # Antigravity executes hooks with cwd = directory containing hooks.json (<proj>/.agents).
        return f"python3 ../{script} --harness antigravity"

    def hook_config_path(self) -> str:
        return ".agents/hooks.json"

    def hook_config(self, regs: list[HookReg], allow: list[str] = (),
                    commands: list[str] = ()) -> tuple[str, list[str]]:
        events: dict[str, list] = {}
        skipped: list[str] = []
        for r in regs:
            ev = "PreInvocation" if r.event == "UserPromptSubmit" else r.event
            if ev not in self.SUPPORTED_EVENTS:
                skipped.append(f"{r.script}: event {r.event} unsupported on {self.name}")
                continue
            cmd = " ".join([self.hook_command(r.script), *map(shlex.quote, r.args)])
            handler = {
                "type": "command",
                "command": cmd,
                "timeout": 60 if r.script in _HEAVY_HOOKS else 30,
            }
            if ev in _GROUPED_EVENTS:
                if r.actions:
                    matcher = self.matcher_for(r.actions)
                    if matcher is None:
                        skipped.append(f"{r.script}: actions {r.actions} unsupported on {self.name}")
                        continue
                else:
                    matcher = "*"
                events.setdefault(ev, []).append({"matcher": matcher, "hooks": [handler]})
            elif ev in _FLAT_EVENTS:
                if r.actions:
                    skipped.append(f"{r.script}: event {ev} ignores actions {r.actions} on {self.name}")
                    continue
                events.setdefault(ev, []).append(handler)
        cfg = {self.project_slug: events}
        return json.dumps(cfg, indent=2) + "\n", skipped
