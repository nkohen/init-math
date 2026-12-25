"""Which automatic checks run on which harness, derived from the adapters and the modules."""
from __future__ import annotations

from .adapters import ADAPTERS

PROBED = {
    "claude": {
        ("PreToolUse", "shell"), ("PreToolUse", "edit"), ("PreToolUse", "spawn"),
        ("PostToolUse", "shell"), ("PostToolUse", "edit"), ("PostToolUse", "skill"),
        ("PostToolUseFailure", "shell"), ("Stop", ""), ("SessionStart", ""),
    },
    "codex": {
        ("PreToolUse", "shell"), ("PreToolUse", "edit"), ("PreToolUse", "spawn"),
        ("PostToolUse", "shell"), ("PostToolUse", "edit"), ("Stop", ""),
        ("SubagentStart", ""), ("SubagentStop", ""),
    },
    "antigravity": {
        ("SessionStart", ""), ("PreInvocation", ""), ("PostInvocation", ""), ("Stop", ""),
        ("PreToolUse", "shell"), ("PostToolUse", "shell"),
        ("PreToolUse", "edit"), ("PostToolUse", "edit"),
        ("PreToolUse", "spawn"), ("PostToolUse", "spawn"),
        ("PreToolUse", "ask"), ("PreToolUse", "wakeup"),
    },
}

HARNESS_ORDER = ("claude", "codex", "antigravity")
HARNESS_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex CLI",
    "antigravity": "Antigravity",
}

OUTSIDE = "not run (documented)"
CONFIRMED, DOCUMENTED, ABSENT = "probe-confirmed", "documented", "absent"


def _effective_event(harness: str, event: str) -> str:
    return "PreInvocation" if harness == "antigravity" and event == "UserPromptSubmit" else event


def _pairs(harness: str, reg: dict) -> list[tuple[str, str]]:
    ev = _effective_event(harness, reg["event"])
    acts = list(reg.get("actions", [])) or [""]
    return [(ev, a) for a in acts]


def reg_status(harness: str, reg: dict) -> str:
    if "harnesses" in reg and harness not in reg["harnesses"]:
        return ABSENT
    ad = ADAPTERS[harness]({})
    ev = _effective_event(harness, reg["event"])
    if ev not in ad.SUPPORTED_EVENTS:
        return ABSENT
    if reg.get("actions") and ad.matcher_for(list(reg["actions"])) is None:
        return ABSENT
    return CONFIRMED if all(p in PROBED[harness] for p in _pairs(harness, reg)) else DOCUMENTED


def check_rows(mods, only_on: dict | None = None) -> list[dict]:
    rows = []
    for m in sorted(mods, key=lambda m: (m.order, m.id)):
        if only_on is not None and not only_on.get(m.id):
            continue
        by_script: dict[str, dict] = {}
        for reg in m.hooks:
            r = by_script.setdefault(reg["script"], {
                "module": m.title, "script": reg["script"], "regs": []})
            r["regs"].append((", ".join(reg.get("actions", []) or [reg["event"]]),
                              {h: reg_status(h, reg) for h in HARNESS_ORDER}))
        for r in by_script.values():
            r["watches"] = []
            for w, _ in r["regs"]:
                for x in w.split(", "):
                    if x not in r["watches"]:
                        r["watches"].append(x)
            for h in HARNESS_ORDER:
                sts = [st[h] for _, st in r["regs"]]
                r[h] = sts[0] if len(set(sts)) == 1 else "; ".join(
                    f"{w}: {st[h]}" for w, st in r["regs"])
            del r["regs"]
        rows.extend(by_script.values())
    return rows


def _name(script: str) -> str:
    return script.rsplit("/", 1)[-1].removesuffix(".py")


def table_all(mods) -> str:
    lines = ["| Check | Module | Watches | Claude Code | Codex CLI | Antigravity | Agent started outside the project folder |",
             "|---|---|---|---|---|---|---|"]
    for r in check_rows(mods):
        lines.append(f"| `{_name(r['script'])}` | {r['module']} | {', '.join(r['watches'])} | "
                     f"{r['claude']} | {r['codex']} | {r['antigravity']} | {OUTSIDE} |")
    return "\n".join(lines) + "\n"


def table_for(harnesses: str | list[str] | tuple[str, ...], mods, on: dict) -> str:
    hs = [harnesses] if isinstance(harnesses, str) else list(harnesses)
    if len(hs) == 1:
        h = hs[0]
        lines = ["| Check | Module | Watches | On this harness | Agent started outside the project folder |",
                 "|---|---|---|---|---|"]
        for r in check_rows(mods, on):
            lines.append(f"| `{_name(r['script'])}` | {r['module']} | {', '.join(r['watches'])} | "
                         f"{r[h]} | {OUTSIDE} |")
        return "\n".join(lines) + "\n"
    cols = " | ".join(HARNESS_LABELS.get(h, h) for h in hs)
    sep = "|".join("---" for _ in hs)
    lines = [f"| Check | Module | Watches | {cols} | Agent started outside the project folder |",
             f"|---|---|---|{sep}|---|"]
    for r in check_rows(mods, on):
        vals = " | ".join(r[h] for h in hs)
        lines.append(f"| `{_name(r['script'])}` | {r['module']} | {', '.join(r['watches'])} | "
                     f"{vals} | {OUTSIDE} |")
    return "\n".join(lines) + "\n"
