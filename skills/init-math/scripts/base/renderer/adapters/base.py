"""Harness adapter interface.

An adapter turns the harness-neutral pieces of a module (canonical agent files, skills,
hook registrations) into the files one harness reads. Hook scripts themselves are
harness-neutral (hooks/_payload.py normalizes payloads), so only their REGISTRATION
differs per harness.
"""
from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field

ACTIONS = ("shell", "edit", "spawn", "ask", "wakeup", "skill", "search", "web")
EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SessionStart",
          "SubagentStart", "SubagentStop", "SessionEnd", "UserPromptSubmit")


@dataclass
class Agent:
    name: str
    description: str
    tier: str  # strong | worker
    body: str
    tools: list[str] = field(default_factory=list)
    sandbox: str = "read-only"  # read-only | workspace-write
    pinned: dict[str, dict[str, str]] = field(default_factory=dict)
    harnesses: list[str] = field(default_factory=list)


@dataclass
class HookReg:
    script: str
    event: str
    actions: list[str]
    module: str
    args: list[str] = field(default_factory=list)
    heavy: bool = False  # True -> extended timeout (e.g. 60s on Antigravity)


AUTO_COMPACT_TOKENS = 300_000


class Adapter:
    name = "base"
    CAPS: dict[str, bool] = {}
    VERIFIED: dict[str, bool] = {}
    MATCHERS: dict[str, str | None] = {}
    SUPPORTED_EVENTS: tuple[str, ...] = ()
    TOOL_NAMES: dict[str, str] = {}
    COMMAND_RULES: tuple[str, ...] = ()
    SETTINGS_MODEL = False
    SETTINGS_AUTO_COMPACT: str | None = None
    SETTINGS_ENV: dict[str, str] = {}
    SETTINGS_EFFORT: str | None = None
    skills_dir = ""
    context_files: tuple[str, ...] = ()
    coordinator_file = ""

    def __init__(self, tiers: dict[str, str], project_slug: str = "", project_name: str = ""):
        self.tiers = tiers
        self.project_slug = project_slug or "project"
        self.project_name = project_name or self.project_slug

    def extra_files(self) -> dict[str, str]:
        return {}

    def agent_path(self, agent: Agent) -> str:
        raise NotImplementedError

    def render_agent(self, agent: Agent) -> str:
        raise NotImplementedError

    def hook_command(self, script: str) -> str:
        raise NotImplementedError

    def hook_config_path(self) -> str:
        raise NotImplementedError

    def matcher_for(self, actions: list[str]) -> str | None:
        parts: list[str] = []
        for a in actions:
            m = self.MATCHERS.get(a)
            if m:
                for p in m.split("|"):
                    if p not in parts:
                        parts.append(p)
        return "|".join(parts) if parts else None

    def hook_config(self, regs: list[HookReg], allow: list[str] = (),
                    commands: list[str] = ()) -> tuple[str, list[str]]:
        hooks: dict[str, list] = {}
        skipped: list[str] = []
        for r in regs:
            if r.event not in self.SUPPORTED_EVENTS:
                skipped.append(f"{r.script}: event {r.event} unsupported on {self.name}")
                continue
            entry = {"type": "command",
                     "command": " ".join([self.hook_command(r.script), *map(shlex.quote, r.args)])}
            if r.actions:
                matcher = self.matcher_for(r.actions)
                if matcher is None:
                    skipped.append(f"{r.script}: actions {r.actions} unsupported on {self.name}")
                    continue
                group = {"matcher": matcher, "hooks": [entry]}
            else:
                group = {"hooks": [entry]}
            hooks.setdefault(r.event, []).append(group)
        tools = [self.TOOL_NAMES[t] for t in allow if t in self.TOOL_NAMES]
        tools += [rule.format(c) for c in commands for rule in self.COMMAND_RULES]
        return self.wrap_hook_config(hooks, list(dict.fromkeys(tools))), skipped

    def wrap_hook_config(self, hooks: dict, allow: list[str] = ()) -> str:
        cfg: dict = {"model": self.model_for("strong")} if self.SETTINGS_MODEL else {}
        if self.SETTINGS_AUTO_COMPACT:
            cfg[self.SETTINGS_AUTO_COMPACT] = AUTO_COMPACT_TOKENS
        if self.SETTINGS_EFFORT:
            cfg["effortLevel"] = self.SETTINGS_EFFORT
        if self.SETTINGS_ENV:
            cfg["env"] = dict(sorted(self.SETTINGS_ENV.items()))
        if allow:
            cfg["permissions"] = {"allow": list(allow)}
        cfg["hooks"] = hooks
        return json.dumps(cfg, indent=2) + "\n"

    def model_for(self, tier: str) -> str:
        return self.tiers.get(tier, self.tiers["strong"])

    def agent_model(self, agent: Agent) -> str:
        return agent.pinned.get(self.name, {}).get("model") or self.model_for(agent.tier)


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Parse a tiny YAML subset: `key: value` lines and `[a, b]` lists, between --- lines."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("unterminated frontmatter")
    meta: dict = {}
    for line in text[4:end].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, val = line.partition(":")
        if not sep:
            raise ValueError(f"bad frontmatter line: {line!r}")
        val = val.strip()
        if val.startswith("[") and val.endswith("]"):
            meta[key.strip()] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
        else:
            meta[key.strip()] = val.strip("'\"") if re.match(r"^(['\"]).*\1$", val) else val
    return meta, text[end + 5:]
