"""Render a research project from validated answers + module templates.

Usage:  python3 -m renderer --answers answers.json --out DIR [--templates DIR]

Deterministic: the same answers + templates give byte-identical output (sorted walks,
sorted JSON keys, no clock reads — the init date comes from the answers).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import ADAPTERS, Agent, HookReg, parse_frontmatter
from .adapters.base import AUTO_COMPACT_TOKENS
from .answers import HARNESSES, AnswersError, load_answers, read_answers, stored_answers, validate
from .support import table_for
from .stamp import content_hash, is_junk, plugin_version
from .tmpl import TemplateError, render as render_tmpl

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
STATUSES = ("included", "opt-in", "deferred")

# Every module id the catalog defines, built or not. Templates may test
# `{{#if modules.<id>}}` for any of these (an unbuilt module reads as off); any other
# id is a typo and fails the render. Number = the module's place in the plan.
CATALOG = {
    "core": 0,
    "questions": 1, "conjectures": 2, "known_results": 3, "literature": 4,
    "gates": 5, "readers": 6, "scans": 7, "commit_gate": 8,
    "firsthand": 9, "experiments": 10, "cache": 11, "lean": 12,
    "tiers": 13, "stopping": 14, "launch": 15, "guard": 16,
    "reflect": 17, "retro": 18, "program_review": 19, "daemon": 20, "usage": 21,
    "attempts": 22,
}


# Module-root fragment file -> context key holding the rendered fragments (enabled modules,
# in order). Core templates splice them in with {{#each <key>}}{{.}}{{/each}}.
FRAGMENTS = {
    "AGENTS.fragment.md.tmpl": "module_sections",
    "glossary.fragment.md.tmpl": "glossary_sections",
    "project.fragment.toml.tmpl": "project_toml_sections",
    "gitignore.fragment.tmpl": "gitignore_sections",
}


class RenderError(Exception):
    pass


@dataclass
class Module:
    id: str
    dir: Path
    number: int
    title: str
    group: str
    status: str
    core: bool
    order: int
    summary: str
    depends: list[str] = field(default_factory=list)
    off_in_presets: list[str] = field(default_factory=list)
    requires: dict = field(default_factory=dict)
    hooks: list[dict] = field(default_factory=list)
    per_item: list[dict] = field(default_factory=list)
    allow_tools: list[str] = field(default_factory=list)
    allow_commands: list[str] = field(default_factory=list)


def load_modules(templates: Path) -> list[Module]:
    mods = []
    dirs = [templates / "core"] + sorted(p for p in (templates / "modules").iterdir() if p.is_dir())
    for d in dirs:
        mt = d / "module.toml"
        if not mt.exists():
            raise RenderError(f"{d}: missing module.toml")
        with open(mt, "rb") as f:
            t = tomllib.load(f)
        status = t.get("status", "included")
        if status not in STATUSES:
            raise RenderError(f"{mt}: status must be one of {STATUSES}")
        mods.append(Module(
            id=t["id"], dir=d, number=int(t.get("number", 0)), title=t["title"],
            group=t.get("group", ""), status=status, core=bool(t.get("core", False)),
            order=int(t.get("order", t.get("number", 0) * 10)), summary=t.get("summary", ""),
            depends=list(t.get("depends", [])), off_in_presets=list(t.get("off_in_presets", [])),
            requires=dict(t.get("requires", {})), hooks=list(t.get("hooks", [])),
            per_item=list(t.get("per_item", [])), allow_tools=list(t.get("allow_tools", [])),
            allow_commands=list(t.get("allow_commands", [])),
        ))
    ids = [m.id for m in mods]
    unknown = [i for i in ids if i not in CATALOG]
    if unknown:
        raise RenderError(f"module ids not in CATALOG (renderer/render.py): {unknown}")
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise RenderError(f"duplicate module ids: {sorted(dup)}")
    return mods


def resolve_enabled(mods: list[Module], ans: dict) -> dict[str, bool]:
    known = {m.id for m in mods}  # only BUILT modules can be switched
    sel = ans["modules"]
    for key in ("disable", "enable"):
        unknown = [x for x in sel[key] if x not in known]
        if unknown:
            raise RenderError(f"modules.{key}: unknown module ids {unknown}")
    on: dict[str, bool] = {}
    for m in mods:
        if m.core:
            if m.id in sel["disable"]:
                raise RenderError(f"module '{m.id}' is core and cannot be disabled")
            on[m.id] = True
            continue
        if m.status == "deferred":
            on[m.id] = False
            continue
        enabled = m.status == "included" or m.id in sel["enable"]
        if sel["preset"] and sel["preset"] in m.off_in_presets and m.id not in sel["enable"]:
            enabled = False
        if m.id in sel["disable"]:
            enabled = False
        pa = m.requires.get("proof_assistant")
        if pa and ans["stack"]["proof_assistant"] != pa:
            enabled = False
        on[m.id] = enabled
    for m in mods:
        if on[m.id]:
            missing = [d for d in m.depends if not on.get(d)]
            if missing:
                raise RenderError(f"module '{m.id}' needs {missing}, which are off")
    return on


def _toml_view(x):
    """The same tree with every string as a quoted TOML basic string. A JSON string literal
    is a valid TOML basic string, so answers containing quotes or backslashes stay intact."""
    if isinstance(x, dict):
        return {k: _toml_view(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_toml_view(v) for v in x]
    return json.dumps(x, ensure_ascii=False) if isinstance(x, str) else x


def build_context(ans: dict, mods: list[Module], on: dict[str, bool], adapters) -> dict:
    if not isinstance(adapters, (list, tuple)):
        adapters = [adapters]
    primary = adapters[0]
    harness_set = {a.name for a in adapters}
    ctx = json.loads(json.dumps(ans))  # deep copy
    ctx["owner"] = ans["project"]["owner"]
    # For TOML files: write `key = {{toml.stack.run_cmd}}` (no quotes of your own).
    ctx["toml"] = _toml_view(ans)
    coord_file = next((a.coordinator_file for a in adapters if a.coordinator_file), "")
    cap_keys = list(primary.CAPS)
    ctx["harness"] = {
        "name": primary.name,
        "names": [a.name for a in adapters],
        "is_multi": len(adapters) > 1,
        "has": {h: (h in harness_set) for h in HARNESSES},
        "is_claude": "claude" in harness_set,
        "is_codex": "codex" in harness_set,
        "is_antigravity": "antigravity" in harness_set,
        "cap": {k: all(a.CAPS.get(k, False) for a in adapters) for k in cap_keys},
        "cap_any": {k: any(a.CAPS.get(k, False) for a in adapters) for k in cap_keys},
        "skills_dir": primary.skills_dir,
        "skills_dirs": list(dict.fromkeys(a.skills_dir for a in adapters)),
        "hook_config": primary.hook_config_path(),
        "hook_configs": [a.hook_config_path() for a in adapters],
        "context_files": list(dict.fromkeys(f for a in adapters for f in a.context_files)),
        "coordinator_file": coord_file,
        "auto_compact_tokens": AUTO_COMPACT_TOKENS,
    }
    # Which agents' rules a template is rendered for (AGENTS.md.tmpl and the AGENTS fragments):
    # `shared` is every agent's, `coordinator` the main session's. Without a coordinator file
    # both are on and AGENTS.md holds everything; with one, AGENTS.md is rendered with only
    # `shared` and the coordinator file with only `coordinator`.
    ctx["view"] = {"shared": True, "coordinator": not coord_file}
    ctx["modules"] = {i: False for i in CATALOG}
    ctx["modules"].update({m.id: on[m.id] for m in mods})
    kinds = ans["project"]["research_kinds"]
    ctx["has"] = {
        "computation": "experiment" in kinds,
        "formalization": "formalization" in kinds,
        "lean": ans["stack"]["proof_assistant"] == "lean",
        "failure_signatures": bool(ans["stack"]["failure_signatures"]),
        "example_driver": ans["stack"]["driver"] == "driver.py",
    }
    ctx["module_list"] = [
        {"id": m.id, "number": m.number, "title": m.title, "group": m.group,
         "summary": m.summary, "core": m.core}
        for m in sorted(mods, key=lambda m: m.order) if on[m.id]
    ]
    ctx["harness_checks_table"] = table_for([a.name for a in adapters], mods, on)
    return ctx


def _render_text(src: str, ctx: dict, where: str) -> str:
    try:
        return render_tmpl(src, ctx)
    except TemplateError as e:
        raise RenderError(f"{where}: {e}") from None


class Emitter:
    def __init__(self, out: Path):
        self.out = out
        self.owner: dict[str, str] = {}

    def write(self, rel: str, data: str | bytes, origin: str, mode: int | None = None):
        rel = rel.replace(os.sep, "/")
        if rel in self.owner:
            raise RenderError(f"{rel}: written by both {self.owner[rel]} and {origin}")
        self.owner[rel] = origin
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            p.write_text(data, encoding="utf-8")
        else:
            p.write_bytes(data)
        if mode is not None:
            p.chmod(mode)


def _walk(d: Path):
    for p in sorted(d.rglob("*")):
        if p.is_file() and not is_junk(p.relative_to(d)):
            yield p


def _emit_tree(src_dir: Path, dest_prefix: str, em: Emitter, ctx: dict, origin: str, harnesses):
    if not src_dir.is_dir():
        return
    hset = {harnesses} if isinstance(harnesses, str) else set(harnesses)
    for p in _walk(src_dir):
        rel = p.relative_to(src_dir).as_posix()
        first, _, rest = rel.partition("/")
        if first.startswith("@"):
            if not (set(first[1:].split("+")) & hset):
                continue
            rel = rest
        mode = stat.S_IMODE(p.stat().st_mode)
        if rel.endswith(".tmpl"):
            text = _render_text(p.read_text(encoding="utf-8"), ctx, f"{origin}:{rel}")
            em.write(dest_prefix + rel[: -len(".tmpl")], text, origin, mode)
        else:
            em.write(dest_prefix + rel, p.read_bytes(), origin, mode)


def _load_agent(path: Path, ctx: dict, origin: str) -> Agent:
    text = path.read_text(encoding="utf-8")
    if path.name.endswith(".tmpl"):
        text = _render_text(text, ctx, f"{origin}:{path.name}")
    meta, body = parse_frontmatter(text)
    for k in ("name", "description", "tier"):
        if k not in meta:
            raise RenderError(f"{origin}:{path.name}: frontmatter needs '{k}'")
    if meta["tier"] not in ("strong", "worker"):
        raise RenderError(f"{origin}:{path.name}: tier must be strong|worker")
    tools = meta.get("tools", [])
    if isinstance(tools, str):
        tools = [t.strip() for t in tools.split(",") if t.strip()]
    # `model@claude: sonnet`, `effort@claude: high`: one harness's model and effort for this
    # agent in place of its tier's, where a measurement showed the cheaper setting holds.
    pinned: dict[str, dict[str, str]] = {}
    for k, v in meta.items():
        key, at, h = k.partition("@")
        if not at:
            continue
        if key not in ("model", "effort") or h not in ADAPTERS:
            raise RenderError(f"{origin}:{path.name}: unknown key {k!r}; use model@<harness> "
                              f"or effort@<harness>")
        pinned.setdefault(h, {})[key] = v
    # `harnesses: [claude]`: an agent measured on one harness only, emitted only there.
    harnesses = meta.get("harnesses", [])
    if isinstance(harnesses, str):
        harnesses = [h.strip() for h in harnesses.split(",") if h.strip()]
    if any(h not in ADAPTERS for h in harnesses):
        raise RenderError(f"{origin}:{path.name}: harnesses must be among {sorted(ADAPTERS)}")
    return Agent(name=meta["name"], description=meta["description"], tier=meta["tier"],
                 body=body, tools=tools, sandbox=meta.get("sandbox", "read-only"), pinned=pinned,
                 harnesses=harnesses)


def _fragments(active: list[Module], fname: str, ctx: dict) -> list[str]:
    """Each enabled module's rendered `fname`, in order; a section left with nothing but its
    heading (all of it is for the other view) is dropped."""
    parts = []
    for m in active:
        frag = m.dir / fname
        if frag.exists():
            text = _render_text(frag.read_text(encoding="utf-8"), ctx, f"{m.id}:{fname}").strip("\n")
            if any(ln.strip() and not ln.lstrip().startswith("#") for ln in text.splitlines()):
                parts.append(text)
    return parts


def render_project(ans: dict, out: Path, templates: Path = TEMPLATES_DIR,
                   given: dict | None = None) -> dict:
    """Render the project for validated answers `ans`. `given` is the answers file as the
    interview wrote it: with it, docs/init-answers.json leaves init-math's defaults unset
    (answers.stored_answers); without it, the normalized answers are stored."""
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise RenderError(f"{out} is not empty; init-math only writes into a new or empty directory")
    mods = load_modules(templates)
    on = resolve_enabled(mods, ans)
    harnesses = ans.get("harnesses") or [ans["harness"]]
    tiers_by_h = ans.get("tiers_by_harness") or {ans["harness"]: ans["tiers"]}
    adapters = [
        ADAPTERS[h](tiers_by_h[h], project_slug=ans["project"]["slug"], project_name=ans["project"]["name"])
        for h in harnesses
    ]
    hset = {a.name for a in adapters}
    ctx = build_context(ans, mods, on, adapters)
    active = sorted((m for m in mods if on[m.id]), key=lambda m: (m.order, m.id))

    # Fragments first: each module's contribution to a file core assembles.
    for fname, key in FRAGMENTS.items():
        ctx[key] = _fragments(active, fname, ctx)
    # Every agent any active harness gets, loaded before any file is written, so a file can name
    # the agents of a tier: project.toml's [tiers] worker_agents (read by the
    # worker-records-guard hook; an agent file emitted for Claude/Antigravity carries no tier).
    agents_of: dict[str, list[tuple[Path, Agent]]] = {}
    for m in active:
        adir = m.dir / "agents"
        if adir.is_dir():
            for p in sorted(adir.iterdir()):
                if p.suffix in (".md", ".tmpl") and p.is_file():
                    ag = _load_agent(p, ctx, m.id)
                    if not ag.harnesses or (hset & set(ag.harnesses)):
                        agents_of.setdefault(m.id, []).append((p, ag))
    workers = sorted(a.name for ags in agents_of.values() for _, a in ags if a.tier == "worker")
    ctx["worker_agents"] = workers
    ctx["toml"]["worker_agents"] = _toml_view(workers)

    # Per-adapter contexts for skills_dir when each adapter owns its own skills directory.
    per_adapter_ctx: dict[str, dict] = {}
    for a in adapters:
        sctx = build_context(ans, mods, on, [a])
        for fname, key in FRAGMENTS.items():
            sctx[key] = _fragments(active, fname, sctx)
        sctx["worker_agents"] = workers
        sctx["toml"]["worker_agents"] = _toml_view(workers)
        per_adapter_ctx[a.name] = sctx
    by_skills_dir: dict[str, list] = {}
    for a in adapters:
        by_skills_dir.setdefault(a.skills_dir, []).append(a)

    out.mkdir(parents=True, exist_ok=True)
    em = Emitter(out)
    for a in adapters:
        for rel, content in a.extra_files().items():
            em.write(rel, content, "adapter")

    regs_by_h: dict[str, list[HookReg]] = {a.name: [] for a in adapters}
    agents_emitted: set[str] = set()
    seeded: list[str] = []
    for m in active:
        _emit_tree(m.dir / "files", "", em, ctx, m.id, hset)
        for sdir, group in by_skills_dir.items():
            sctx = per_adapter_ctx[group[0].name] if len(group) == 1 else ctx
            _emit_tree(m.dir / "skills", sdir + "/", em, sctx, m.id, {a.name for a in group})
        for p, ag in agents_of.get(m.id, []):
            for a in adapters:
                if not ag.harnesses or a.name in ag.harnesses:
                    a_ag = _load_agent(p, per_adapter_ctx[a.name], m.id) if len(adapters) > 1 else ag
                    em.write(a.agent_path(a_ag), a.render_agent(a_ag), m.id)
                    agents_emitted.add(a_ag.name)
        for item_spec in m.per_item:  # files made from the interview's seeds
            seq = ctx
            for part in item_spec["over"].split("."):
                seq = seq[part]
            tsrc = (m.dir / item_spec["template"]).read_text(encoding="utf-8")
            for item in seq:
                ictx = dict(ctx)
                ictx["item"] = item
                rel = item_spec["path"].format(**item)
                em.write(rel, _render_text(tsrc, ictx, f"{m.id}:{item_spec['template']}"), m.id)
                seeded.append(rel)
        for h in m.hooks:
            # `harnesses` limits a registration to the harnesses it is meant for; elsewhere it
            # is left out by design, not reported as a skipped hook.
            for a in adapters:
                if "harnesses" in h and a.name not in h["harnesses"]:
                    continue
                regs_by_h[a.name].append(HookReg(
                    script=h["script"], event=h["event"],
                    actions=list(h.get("actions", [])), module=m.id,
                    args=[str(arg) for arg in h.get("args", [])],
                ))

    coord_file = ctx["harness"]["coordinator_file"]
    if coord_file:
        cctx = dict(ctx, view={"shared": False, "coordinator": True})
        cctx["module_sections"] = _fragments(active, "AGENTS.fragment.md.tmpl", cctx)
        src = templates / "core" / "files" / "AGENTS.md.tmpl"
        em.write(coord_file,
                 _render_text(src.read_text(encoding="utf-8"), cctx, "core:AGENTS.md.tmpl (coordinator)"), "core")

    # Index of the discipline docs every module emitted (core links here from AGENTS.md).
    docs = []
    for rel in sorted(em.owner):
        if rel.startswith("docs/discipline/") and rel.endswith(".md"):
            first = (out / rel).read_text(encoding="utf-8").lstrip().splitlines()[:1]
            title = first[0].lstrip("# ").strip() if first and first[0].startswith("#") else rel
            docs.append({"file": rel[len("docs/discipline/"):], "title": title,
                         "module": em.owner[rel]})
    idx = templates / "core" / "discipline-index.md.tmpl"
    if idx.exists():
        ictx = dict(ctx, discipline_docs=docs)
        em.write("docs/discipline/README.md",
                 _render_text(idx.read_text(encoding="utf-8"), ictx, "core:discipline-index"), "core")

    for hname, hregs in regs_by_h.items():
        for r in hregs:
            if r.script not in em.owner:
                raise RenderError(f"hook {r.script} (module {r.module}, {hname}) is registered but not emitted")
    allow = [t for m in active for t in m.allow_tools]
    commands = [c for m in active for c in m.allow_commands]
    for c in commands:
        if c not in em.owner:
            raise RenderError(f"allow_commands: {c} is not emitted by any active module")

    reg_counts: dict[str, int] = {}
    skipped_by_h: dict[str, list[str]] = {}
    for a in adapters:
        hregs = regs_by_h[a.name]
        cfg, skipped = a.hook_config(hregs, allow, commands)
        if hregs or allow or commands:
            em.write(a.hook_config_path(), cfg, "adapter")
        reg_counts[a.name] = len(hregs) - len(skipped)
        skipped_by_h[a.name] = skipped

    # Each rule file's word count as rendered, so the project's bin/selftest can warn when one
    # has grown well past it (it cannot read init-math's templates). Derived from the rendered
    # text only, so it is deterministic.
    rule_words = {rel: len((out / rel).read_text(encoding="utf-8").split()) for rel in sorted(em.owner)
                  if rel in ("AGENTS.md", coord_file)
                  or (rel.startswith("docs/discipline/") and rel.endswith(".md") and rel.count("/") == 2)}

    all_skipped = (skipped_by_h[adapters[0].name] if len(adapters) == 1
                   else [f"{a.name}: {s}" for a in adapters for s in skipped_by_h[a.name]])
    report = {
        "harness": adapters[0].name,
        "harnesses": [a.name for a in adapters],
        "modules_on": [m.id for m in active],
        "modules_off": sorted(m.id for m in mods if not on[m.id]),
        "agents": sorted(agents_emitted),
        "hooks_registered": sum(reg_counts.values()),
        "hooks_registered_by_harness": reg_counts,
        "hooks_skipped": all_skipped,
        "hooks_skipped_by_harness": skipped_by_h,
        "capabilities": dict(ctx["harness"]["cap"]),
        "capabilities_by_harness": {a.name: dict(a.CAPS) for a in adapters},
        "capabilities_verified": {k: all(a.VERIFIED.get(k, False) for a in adapters) for k in adapters[0].VERIFIED},
        "capabilities_verified_by_harness": {a.name: dict(a.VERIFIED) for a in adapters},
        "rule_words": rule_words,
        # Which init-math rendered this: the version, and a hash of the renderer and templates
        # (the commit id is not here: it depends on how init-math was installed).
        "init_math": {"version": plugin_version(),
                      "content_hash": "sha256:" + content_hash(templates)},
    }
    em.write("docs/init-report.json", json.dumps(report, indent=2, sort_keys=True) + "\n", "renderer")
    stored = stored_answers(given, ans) if given is not None else ans
    em.write("docs/init-answers.json", json.dumps(stored, indent=2, sort_keys=True) + "\n", "renderer")
    # Returned, not written: the files made from the seeds (the upgrade leaves them alone).
    return dict(report, seeded=sorted(seeded))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="renderer", description=__doc__.splitlines()[0])
    ap.add_argument("--answers", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--templates", default=str(TEMPLATES_DIR))
    args = ap.parse_args(argv)
    if sys.version_info < (3, 11):
        print("init-math needs Python >= 3.11", file=sys.stderr)
        return 2
    try:
        given = read_answers(args.answers)
        report = render_project(validate(given), Path(args.out), Path(args.templates), given)
    except (AnswersError, RenderError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps({k: report[k] for k in ("harness", "modules_on", "modules_off", "hooks_skipped")}, indent=2))
    return 0


__all__ = ["render_project", "load_modules", "resolve_enabled", "validate", "RenderError", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
