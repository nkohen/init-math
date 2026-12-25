"""Claude Code adapter.

Note: SETTINGS_ENV (`CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1`) and SETTINGS_EFFORT (`medium`)
are inherited defaults from init-math benchmarks and should be re-benched in non-math domains.
`permissions.ask` emission is intentionally omitted until live-probed.
"""
from __future__ import annotations

from .base import Adapter, Agent


class ClaudeAdapter(Adapter):
    name = "claude"
    CAPS = {
        "background_callback": True,
        "resume_subagent": True,
        "schedule_wakeup": True,
        "ask_tool": True,
        "ask_async": False,
        "transcripts": True,
        "hook_spawn": True,
        "spawn_brief_visible": True,
        "tool_allowlist": True,
        "subagents": True,
    }
    VERIFIED = {k: True for k in CAPS}
    MATCHERS = {
        "shell": "Bash",
        "edit": "Write|Edit|MultiEdit|NotebookEdit",
        "spawn": "Agent|Task",
        "ask": "AskUserQuestion",
        "wakeup": "ScheduleWakeup",
        "skill": "Skill",
        "search": "Grep|Glob",
        "web": "WebFetch|WebSearch",
    }
    SUPPORTED_EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SessionStart",
                        "SubagentStop", "SessionEnd", "UserPromptSubmit")
    TOOL_NAMES = {"web_search": "WebSearch", "web_fetch": "WebFetch"}
    COMMAND_RULES = ("Bash({}:*)", "Bash(./{}:*)")
    SETTINGS_MODEL = True
    SETTINGS_AUTO_COMPACT = "autoCompactWindow"
    # Inherited math-bench defaults; re-bench per domain (see docs/assumptions.md).
    SETTINGS_ENV = {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1"}
    SETTINGS_EFFORT = "medium"
    skills_dir = ".claude/skills"
    context_files = ("AGENTS.md", "CLAUDE.md")
    coordinator_file = "COORDINATOR.md"

    def agent_path(self, agent: Agent) -> str:
        return f".claude/agents/{agent.name}.md"

    def render_agent(self, agent: Agent) -> str:
        lines = ["---", f"name: {agent.name}", f"description: {_one_line(agent.description)}"]
        if agent.tools:
            lines.append(f"tools: {', '.join(agent.tools)}")
        lines.append(f"model: {self.agent_model(agent)}")
        if "effort" in agent.pinned.get(self.name, {}):
            lines.append(f"effort: {agent.pinned[self.name]['effort']}")
        lines.append("---")
        return "\n".join(lines) + "\n" + agent.body.lstrip("\n")

    def hook_command(self, script: str) -> str:
        return f'python3 "$CLAUDE_PROJECT_DIR/{script}" --harness claude'

    def hook_config_path(self) -> str:
        return ".claude/settings.json"


def _one_line(s: str) -> str:
    return " ".join(s.split())
