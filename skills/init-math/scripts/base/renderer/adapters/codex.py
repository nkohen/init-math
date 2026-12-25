"""OpenAI Codex CLI adapter."""
from __future__ import annotations

from .base import Adapter, Agent

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max", "ultra")


class CodexAdapter(Adapter):
    name = "codex"
    CAPS = {
        "background_callback": False,
        "resume_subagent": True,
        "schedule_wakeup": False,
        "ask_tool": False,
        "ask_async": True,
        "transcripts": True,
        "hook_spawn": True,
        "spawn_brief_visible": False,
        "tool_allowlist": False,
        "subagents": True,
    }
    VERIFIED = {k: False for k in CAPS} | {
        k: True for k in ("resume_subagent", "transcripts", "hook_spawn",
                          "spawn_brief_visible", "subagents")}
    MATCHERS = {
        "shell": "Bash",
        "edit": "apply_patch|Edit|Write",
        "spawn": "collaborationspawn_agent|spawn_agent|Agent",
        "ask": None,
        "wakeup": None,
    }
    SUPPORTED_EVENTS = ("PreToolUse", "PostToolUse", "Stop", "SessionStart",
                        "SubagentStart", "SubagentStop")
    skills_dir = ".agents/skills"
    context_files = ("AGENTS.md",)
    coordinator_file = ""

    def agent_path(self, agent: Agent) -> str:
        return f".codex/agents/{agent.name}.toml"

    def render_agent(self, agent: Agent) -> str:
        effort = agent.pinned.get(self.name, {}).get("effort")
        if effort is not None and effort not in EFFORT_LEVELS:
            raise ValueError(f"{agent.name}: effort@codex {effort!r} is not one of "
                             f"{', '.join(EFFORT_LEVELS)}")
        body = agent.body.lstrip("\n")
        if agent.sandbox == "read-only" and agent.tools:
            body = (
                "You are READ-ONLY: do not create, edit or delete files and do not run "
                "commands that change state. Nothing on Codex enforces this for you (an agent "
                "runs with the session's sandbox, and Codex has no per-agent tool list), so it "
                "rests on you.\n\n" + body
            )
        out = [
            f"name = {_toml_str(agent.name)}",
            f"description = {_toml_str(' '.join(agent.description.split()))}",
            f"model = {_toml_str(self.agent_model(agent))}",
            *([f"model_reasoning_effort = {_toml_str(effort)}"] if effort else []),
            f"developer_instructions = {_toml_multiline(body)}",
        ]
        return "\n".join(out) + "\n"

    def hook_command(self, script: str) -> str:
        return f'python3 "$(git rev-parse --show-toplevel)/{script}" --harness codex'

    def hook_config_path(self) -> str:
        return ".codex/hooks.json"


def _toml_str(s: str) -> str:
    esc = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{esc}"'


def _toml_multiline(s: str) -> str:
    if "'''" not in s:
        return "'''\n" + s + "'''"
    esc = s.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return '"""\n' + esc + '"""'
