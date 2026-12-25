"""Render a domain-agnostic project (with optional overlay) from validated answers.

Deterministic: same answers + templates (+ overlay) produce byte-identical output.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import ADAPTERS, Agent, HookReg, parse_frontmatter
from .adapters.base import AUTO_COMPACT_TOKENS
from .answers import HARNESSES, AnswersError, read_answers, stored_answers, validate
from .overlay import OverlayMeta, load_overlay_meta, load_overlay_schema
from .stamp import composite_hash, is_junk, plugin_version
from .support import table_for
from .tmpl import TemplateError, render as render_tmpl

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
STATUSES = ("included", "opt-in", "deferred")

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
    layer: str = "base"
    extra_dirs: list[Path] = field(default_factory=list)
    replace_fragments: bool = False


def _merge_unique(base: list, extra: list) -> list:
    out = list(base)
    seen = {json.dumps(x, sort_keys=True) for x in out}
    for x in extra:
        key = json.dumps(x, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(x)
    return out


def _load_layer_modules(templates: Path, layer: str) -> list[Module]:
    mods: list[Module] = []
    dirs: list[Path] = []
    core_dir = templates / "core"
    if core_dir.is_dir() and (core_dir / "module.toml").exists():
        dirs.append(core_dir)
    mod_root = templates / "modules"
    if mod_root.is_dir():
        dirs.extend(sorted(p for p in mod_root.iterdir() if p.is_dir()))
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
            id=t["id"], dir=d, number=int(t.get("number", 0)), title=t.get("title", t["id"]),
            group=t.get("group", ""), status=status, core=bool(t.get("core", False)),
            order=int(t.get("order", t.get("number", 0) * 10)), summary=t.get("summary", ""),
            depends=list(t.get("depends", [])), off_in_presets=list(t.get("off_in_presets", [])),
            requires=dict(t.get("requires", {})), hooks=list(t.get("hooks", [])),
            per_item=list(t.get("per_item", [])), allow_tools=list(t.get("allow_tools", [])),
            allow_commands=list(t.get("allow_commands", [])), layer=layer,
        ))
    ids = [m.id for m in mods]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise RenderError(f"duplicate module ids in {layer} layer: {sorted(dup)}")
    return mods


def _extend_module(base: Module, ov: Module) -> None:
    """Merge an overlay module.toml into a base module with additive list fields."""
    with open(ov.dir / "module.toml", "rb") as f:
        raw = tomllib.load(f)
    for scalar in ("number", "title", "group", "status", "core", "order", "summary"):
        if scalar in raw:
            setattr(base, scalar, getattr(ov, scalar))
    if "requires" in raw:
        base.requires = {**base.requires, **ov.requires}
    for lst in ("depends", "off_in_presets", "hooks", "per_item", "allow_tools", "allow_commands"):
        if raw.get(f"replace_{lst}"):
            setattr(base, lst, list(getattr(ov, lst)))
        else:
            setattr(base, lst, _merge_unique(getattr(base, lst), getattr(ov, lst)))
    if raw.get("replace_fragments"):
        base.replace_fragments = True
    base.extra_dirs.append(ov.dir)


def load_modules(templates: Path, overlay_templates: Path | None = None) -> list[Module]:
    """Open module loader across base templates and optional overlay templates."""
    base_mods = _load_layer_modules(Path(templates), "base")
    if overlay_templates is None:
        return base_mods
    ov_path = Path(overlay_templates)
    if not ov_path.is_dir():
        raise RenderError(f"overlay templates directory not found: {ov_path}")
    by_id = {m.id: m for m in base_mods}
    for ov in _load_layer_modules(ov_path, "overlay"):
        if ov.id in by_id:
            _extend_module(by_id[ov.id], ov)
        else:
            base_mods.append(ov)
            by_id[ov.id] = ov
    return base_mods


def resolve_enabled(mods: list[Module], ans: dict) -> dict[str, bool]:
    known = {m.id for m in mods}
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
        if m.requires:
            stack = ans.get("stack") or {}
            unmet = [f"{k}={v}" for k, v in m.requires.items() if stack.get(k) != v]
            if unmet:
                if m.id in sel["enable"]:
                    raise RenderError(f"module '{m.id}' requires {', '.join(unmet)}")
                enabled = False
        on[m.id] = enabled
    for m in mods:
        if on[m.id]:
            missing = [d for d in m.depends if not on.get(d)]
            if missing:
                raise RenderError(f"module '{m.id}' needs {missing}, which are off")
    return on


def _toml_view(x):
    if isinstance(x, dict):
        return {k: _toml_view(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_toml_view(v) for v in x]
    return json.dumps(x, ensure_ascii=False) if isinstance(x, str) else x


def build_context(ans: dict, mods: list[Module], on: dict[str, bool], adapters,
                  overlay_schema=None) -> dict:
    if not isinstance(adapters, (list, tuple)):
        adapters = [adapters]
    primary = adapters[0]
    harness_set = {a.name for a in adapters}
    ctx = json.loads(json.dumps(ans))
    ctx["owner"] = ans["project"]["owner"]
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
    ctx["view"] = {"shared": True, "coordinator": not coord_file}
    ctx["modules"] = dict(getattr(overlay_schema, "DEFAULT_MODULES", {}) or {})
    ctx["modules"].update({m.id: on[m.id] for m in mods})
    ctx["has"] = {
        "failure_signatures": bool(ans["stack"]["failure_signatures"]),
        "run_cmd": bool(ans["stack"]["run_cmd"]),
        "check_cmd": bool(ans["stack"]["check_cmd"]),
        "design_docs": bool(ans["design_docs"]),
        "assumptions": bool(ans["assumptions"]),
        "goals": bool(ans["goals"]),
        "watched_commands": bool(ans["stack"]["watched_commands"]),
    }
    ctx["module_list"] = [
        {"id": m.id, "number": m.number, "title": m.title, "group": m.group,
         "summary": m.summary, "core": m.core}
        for m in sorted(mods, key=lambda m: (m.order, m.id)) if on[m.id]
    ]
    ctx["harness_checks_table"] = table_for([a.name for a in adapters], mods, on)
    if overlay_schema is not None and hasattr(overlay_schema, "context_overlay"):
        overlay_schema.context_overlay(ans, mods, on, adapters, ctx)
    return ctx


def _render_text(src: str, ctx: dict, where: str) -> str:
    try:
        return render_tmpl(src, ctx)
    except TemplateError as e:
        raise RenderError(f"{where}: {e}") from None


class Emitter:
    def __init__(self, out: Path, suppress_paths: frozenset[str] = frozenset()):
        self.out = out
        self.owner: dict[str, str] = {}
        self.layer_of: dict[str, str] = {}
        self.suppress_paths = suppress_paths

    def write(self, rel: str, data: str | bytes, origin: str,
              mode: int | None = None, layer: str = "base"):
        rel = rel.replace(os.sep, "/")
        if layer == "base" and rel in self.suppress_paths:
            return
        if rel in self.owner:
            prev_layer = self.layer_of[rel]
            # Cross-layer overlay override is intentional and order-independent.
            if prev_layer == layer:
                raise RenderError(f"{rel}: written by both {self.owner[rel]} and {origin}")
            if prev_layer == "overlay" and layer == "base":
                return
        self.owner[rel] = origin
        self.layer_of[rel] = layer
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


def _emit_tree(src_dir: Path, dest_prefix: str, em: Emitter, ctx: dict,
               origin: str, harnesses, layer: str = "base"):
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
            em.write(dest_prefix + rel[: -len(".tmpl")], text, origin, mode, layer=layer)
        else:
            em.write(dest_prefix + rel, p.read_bytes(), origin, mode, layer=layer)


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
    pinned: dict[str, dict[str, str]] = {}
    for k, v in meta.items():
        key, at, h = k.partition("@")
        if not at:
            continue
        if key not in ("model", "effort") or h not in ADAPTERS:
            raise RenderError(f"{origin}:{path.name}: unknown key {k!r}; use model@<harness> "
                              f"or effort@<harness>")
        pinned.setdefault(h, {})[key] = v
    harnesses = meta.get("harnesses", [])
    if isinstance(harnesses, str):
        harnesses = [h.strip() for h in harnesses.split(",") if h.strip()]
    if any(h not in ADAPTERS for h in harnesses):
        raise RenderError(f"{origin}:{path.name}: harnesses must be among {sorted(ADAPTERS)}")
    return Agent(name=meta["name"], description=meta["description"], tier=meta["tier"],
                 body=body, tools=tools, sandbox=meta.get("sandbox", "read-only"), pinned=pinned,
                 harnesses=harnesses)


def _fragments(active: list[Module], fname: str, ctx: dict,
               overlay_core_dir: Path | None = None) -> list[str]:
    parts: list[str] = []
    seen_dirs: set[Path] = set()
    for m in active:
        dirs = m.extra_dirs if (m.replace_fragments and m.extra_dirs) else [m.dir, *m.extra_dirs]
        for d in dirs:
            dr = d.resolve()
            if dr in seen_dirs:
                continue
            seen_dirs.add(dr)
            frag = d / fname
            if frag.exists():
                text = _render_text(frag.read_text(encoding="utf-8"), ctx, f"{m.id}:{fname}").strip("\n")
                if any(ln.strip() and not ln.lstrip().startswith("#") for ln in text.splitlines()):
                    parts.append(text)
    if overlay_core_dir is not None and overlay_core_dir.resolve() not in seen_dirs:
        frag = overlay_core_dir / fname
        if frag.exists():
            text = _render_text(frag.read_text(encoding="utf-8"), ctx, f"overlay:core:{fname}").strip("\n")
            if any(ln.strip() and not ln.lstrip().startswith("#") for ln in text.splitlines()):
                parts.append(text)
    return parts


def is_empty_or_bare_git_dir(out: Path) -> bool:
    """True when `out` does not exist, is empty, or holds only a commitless `.git/` dir."""
    if not out.exists():
        return True
    entries = list(out.iterdir())
    if not entries:
        return True
    if len(entries) == 1 and entries[0].name == ".git" and entries[0].is_dir():
        r = subprocess.run(
            ["git", "-C", str(out), "rev-parse", "--verify", "HEAD"],
            capture_output=True, text=True,
        )
        return r.returncode != 0
    return False


def _module_dirs(m: Module) -> list[tuple[Path, str, str]]:
    """Return (dir, origin_label, layer) for a module's base dir plus any overlay extensions."""
    out = [(m.dir, m.id, m.layer)]
    for ed in m.extra_dirs:
        out.append((ed, f"overlay:{m.id}", "overlay"))
    return out


def _design_doc_dest_name(label: str, src_path: str) -> str:
    safe = "".join(c if (c.isalnum() or c in "._-") else "-" for c in label).strip("-")
    if not safe:
        safe = Path(src_path).name
    ext = Path(src_path).suffix
    if ext and not safe.endswith(ext):
        safe = safe + ext
    if safe.lower() == "readme.md":
        safe = "owner-" + safe
    return safe


def render_project(ans: dict, out: Path, templates: Path = TEMPLATES_DIR,
                   given: dict | None = None,
                   overlay_dir: Path | str | None = None,
                   design_doc_base: Path | None = None,
                   existing_design_docs: dict[str, bytes] | None = None) -> dict:
    """Render a project into a new, empty, or commitless-`.git`-only directory."""
    out = Path(out)
    if not is_empty_or_bare_git_dir(out):
        raise RenderError(
            f"{out} is not empty; init-project only writes into a new, empty, or bare-.git directory"
        )

    ov_meta: OverlayMeta | None = load_overlay_meta(overlay_dir) if overlay_dir else None
    ov_schema = load_overlay_schema(ov_meta.dir) if ov_meta else None
    ov_templates = ov_meta.templates_dir if ov_meta else None
    ov_core_dir = (ov_templates / "core") if (ov_templates and (ov_templates / "core").is_dir()) else None

    mods = load_modules(templates, ov_templates)
    suppressed = set(ov_meta.suppress) if ov_meta else set()
    suppress_paths = frozenset(s for s in suppressed if "/" in s or "." in s)
    suppress_mods = suppressed - suppress_paths
    on = resolve_enabled(mods, ans)
    for m in mods:
        if m.id in suppress_mods and not m.core:
            on[m.id] = False
    harnesses = ans.get("harnesses") or [ans["harness"]]
    tiers_by_h = ans.get("tiers_by_harness") or {ans["harness"]: ans["tiers"]}
    adapters = [
        ADAPTERS[h](tiers_by_h[h], project_slug=ans["project"]["slug"], project_name=ans["project"]["name"])
        for h in harnesses
    ]
    hset = {a.name for a in adapters}
    ctx = build_context(ans, mods, on, adapters, overlay_schema=ov_schema)
    active = sorted((m for m in mods if on[m.id]), key=lambda m: (m.order, m.id))

    for fname, key in FRAGMENTS.items():
        ctx[key] = _fragments(active, fname, ctx, ov_core_dir)

    agents_of: dict[str, list[tuple[Path, Agent, str]]] = {}
    for m in active:
        for d, origin, layer in _module_dirs(m):
            adir = d / "agents"
            if adir.is_dir():
                for p in sorted(adir.iterdir()):
                    if p.suffix in (".md", ".tmpl") and p.is_file():
                        ag = _load_agent(p, ctx, origin)
                        if not ag.harnesses or (hset & set(ag.harnesses)):
                            agents_of.setdefault(m.id, []).append((p, ag, layer))
    # Deduplicate worker agent names across overlay overrides.
    workers = sorted({a.name for ags in agents_of.values() for _, a, _ in ags if a.tier == "worker"})
    ctx["worker_agents"] = workers
    ctx["toml"]["worker_agents"] = _toml_view(workers)

    per_adapter_ctx: dict[str, dict] = {}
    for a in adapters:
        sctx = build_context(ans, mods, on, [a], overlay_schema=ov_schema)
        for fname, key in FRAGMENTS.items():
            sctx[key] = _fragments(active, fname, sctx, ov_core_dir)
        sctx["worker_agents"] = workers
        sctx["toml"]["worker_agents"] = _toml_view(workers)
        per_adapter_ctx[a.name] = sctx
    by_skills_dir: dict[str, list] = {}
    for a in adapters:
        by_skills_dir.setdefault(a.skills_dir, []).append(a)

    out.mkdir(parents=True, exist_ok=True)
    em = Emitter(out, suppress_paths=suppress_paths)
    for a in adapters:
        for rel, content in a.extra_files().items():
            em.write(rel, content, "adapter", layer="base")

    regs_by_h: dict[str, list[HookReg]] = {a.name: [] for a in adapters}
    agents_emitted: set[str] = set()
    seeded: list[str] = []

    for m in active:
        for d, origin, layer in _module_dirs(m):
            _emit_tree(d / "files", "", em, ctx, origin, hset, layer=layer)
            for sdir, group in by_skills_dir.items():
                sctx = per_adapter_ctx[group[0].name] if len(group) == 1 else ctx
                _emit_tree(d / "skills", sdir + "/", em, sctx, origin, {a.name for a in group}, layer=layer)
        # Emit base agents first, then overlay agents so overrides replace cleanly.
        for p, ag, layer in sorted(agents_of.get(m.id, []), key=lambda x: 0 if x[2] == "base" else 1):
            for a in adapters:
                if not ag.harnesses or a.name in ag.harnesses:
                    a_ag = _load_agent(p, per_adapter_ctx[a.name], f"{layer}:{m.id}") if len(adapters) > 1 else ag
                    em.write(a.agent_path(a_ag), a.render_agent(a_ag), f"{layer}:{m.id}", layer=layer)
                    agents_emitted.add(a_ag.name)
        for item_spec in m.per_item:
            seq = ctx
            for part in item_spec["over"].split("."):
                seq = seq[part]
            tsrc_path = next(
                (d / item_spec["template"] for d in reversed([m.dir, *m.extra_dirs])
                 if (d / item_spec["template"]).exists()),
                m.dir / item_spec["template"],
            )
            tsrc = tsrc_path.read_text(encoding="utf-8")
            for item in seq:
                ictx = dict(ctx)
                ictx["item"] = item
                rel = item_spec["path"].format(**item)
                em.write(rel, _render_text(tsrc, ictx, f"{m.id}:{item_spec['template']}"), m.id, layer=m.layer)
                seeded.append(rel)
        for h in m.hooks:
            for a in adapters:
                if "harnesses" in h and a.name not in h["harnesses"]:
                    continue
                regs_by_h[a.name].append(HookReg(
                    script=h["script"], event=h["event"],
                    actions=list(h.get("actions", [])), module=m.id,
                    args=[str(arg) for arg in h.get("args", [])],
                    heavy=bool(h.get("heavy", False)),
                ))

    # Overlay core files override/add without needing a module.toml in overlay/templates/core.
    if ov_core_dir is not None and not (ov_core_dir / "module.toml").exists():
        _emit_tree(ov_core_dir / "files", "", em, ctx, "overlay:core", hset, layer="overlay")
        for sdir, group in by_skills_dir.items():
            sctx = per_adapter_ctx[group[0].name] if len(group) == 1 else ctx
            _emit_tree(ov_core_dir / "skills", sdir + "/", em, sctx, "overlay:core",
                       {a.name for a in group}, layer="overlay")

    # Seeded owner files preserved during upgrades.
    for srel in ("docs/goals.md", "docs/assumptions.md"):
        if srel in em.owner:
            seeded.append(srel)

    # Verbatim owner design docs copied into docs/design/owner/.
    if ans["design_docs"]:
        rows = []
        for dd in ans["design_docs"]:
            dest_name = _design_doc_dest_name(dd["label"], dd["path"])
            dest_rel = f"docs/design/owner/{dest_name}"
            if existing_design_docs is not None and dest_rel in existing_design_docs:
                doc_bytes = existing_design_docs[dest_rel]
            else:
                src = Path(dd["path"]).expanduser()
                if not src.is_absolute() and design_doc_base is not None:
                    src = design_doc_base / src
                if not src.is_file():
                    raise RenderError(f"design_docs: file not found: {src}")
                doc_bytes = src.read_bytes()
            em.write(dest_rel, doc_bytes, "design_docs", layer="owner")
            seeded.append(dest_rel)
            rows.append(f"| `{dest_name}` | {dd['label']} |")
        readme_lines = [
            "# Owner Design Documents",
            "",
            "Copied verbatim at project initialization. Agents treat these as read-only owner intent.",
            "",
            "| File | Label |",
            "|---|---|",
            *rows,
            "",
        ]
        em.write("docs/design/owner/README.md", "\n".join(readme_lines), "design_docs", layer="overlay")
        seeded.append("docs/design/owner/README.md")

    coord_file = ctx["harness"]["coordinator_file"]
    if coord_file:
        cctx = dict(ctx, view={"shared": False, "coordinator": True})
        cctx["module_sections"] = _fragments(active, "AGENTS.fragment.md.tmpl", cctx, ov_core_dir)
        agents_tmpl = (ov_core_dir / "files" / "AGENTS.md.tmpl"
                       if (ov_core_dir and (ov_core_dir / "files" / "AGENTS.md.tmpl").exists())
                       else templates / "core" / "files" / "AGENTS.md.tmpl")
        em.write(coord_file,
                 _render_text(agents_tmpl.read_text(encoding="utf-8"), cctx, "core:AGENTS.md.tmpl (coordinator)"),
                 "core", layer="overlay" if ov_core_dir and agents_tmpl.is_relative_to(ov_core_dir) else "base")

    docs = []
    for rel in sorted(em.owner):
        if rel.startswith("docs/discipline/") and rel.endswith(".md"):
            first = (out / rel).read_text(encoding="utf-8").lstrip().splitlines()[:1]
            title = first[0].lstrip("# ").strip() if first and first[0].startswith("#") else rel
            docs.append({"file": rel[len("docs/discipline/"):], "title": title,
                         "module": em.owner[rel]})
    idx = templates / "core" / "discipline-index.md.tmpl"
    if ov_core_dir and (ov_core_dir / "discipline-index.md.tmpl").exists():
        idx = ov_core_dir / "discipline-index.md.tmpl"
    if idx.exists():
        ictx = dict(ctx, discipline_docs=docs)
        em.write("docs/discipline/README.md",
                 _render_text(idx.read_text(encoding="utf-8"), ictx, "core:discipline-index"),
                 "core", layer="overlay" if ov_core_dir and idx.is_relative_to(ov_core_dir) else "base")

    for hname, hregs in regs_by_h.items():
        for r in hregs:
            if r.script not in em.owner:
                raise RenderError(f"hook {r.script} (module {r.module}, {hname}) is registered but not emitted")
    allow = list(dict.fromkeys(t for m in active for t in m.allow_tools))
    commands = list(dict.fromkeys(c for m in active for c in m.allow_commands))
    for c in commands:
        if c not in em.owner:
            raise RenderError(f"allow_commands: {c} is not emitted by any active module")

    reg_counts: dict[str, int] = {}
    skipped_by_h: dict[str, list[str]] = {}
    for a in adapters:
        hregs = regs_by_h[a.name]
        cfg, skipped = a.hook_config(hregs, allow, commands)
        if hregs or allow or commands:
            em.write(a.hook_config_path(), cfg, "adapter", layer="base")
        reg_counts[a.name] = len(hregs) - len(skipped)
        skipped_by_h[a.name] = skipped

    # Keep in sync with core/files/bin/selftest:rule_files().
    # Explicitly excludes notes/procedures.md and notes/reflect-autonomy-heuristics.md.
    def _is_rule_file(rel: str) -> bool:
        if rel in ("AGENTS.md", "CLAUDE.md", coord_file):
            return True
        if rel.startswith("docs/discipline/") and rel.endswith(".md"):
            return True
        parts = rel.split("/")
        if len(parts) == 4 and parts[0] in (".claude", ".agents") and parts[1] == "skills" and parts[3] == "SKILL.md":
            return True
        if len(parts) == 3 and parts[0] == ".claude" and parts[1] == "agents" and parts[2].endswith(".md"):
            return True
        if len(parts) == 3 and parts[0] == ".codex" and parts[1] == "agents" and parts[2].endswith(".toml"):
            return True
        if (len(parts) == 5 and parts[0] == ".agents" and parts[1] == "plugins"
                and parts[3] == "agents" and parts[4].endswith(".md")):
            return True
        return False

    rule_words = {rel: len((out / rel).read_text(encoding="utf-8").split())
                  for rel in sorted(em.owner) if _is_rule_file(rel)}

    hashes = composite_hash(templates=templates, overlay_dir=ov_meta.dir if ov_meta else None)
    all_skipped = (skipped_by_h[adapters[0].name] if len(adapters) == 1
                   else [f"{a.name}: {s}" for a in adapters for s in skipped_by_h[a.name]])
    generator_info = {
        "name": "init-project",
        "version": plugin_version(),
        "content_hash": "sha256:" + str(hashes["base"]),
    }
    overlay_info = (
        {
            "name": ov_meta.name,
            "version": ov_meta.version,
            "content_hash": "sha256:" + str(hashes["overlay"]),
            "commit_tag": ov_meta.commit_tag,
            "version_trailer": ov_meta.version_trailer,
        }
        if ov_meta else None
    )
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
        "generator": generator_info,
        "overlay": overlay_info,
    }
    if ov_schema is not None and hasattr(ov_schema, "report_overlay"):
        ov_schema.report_overlay(report, ans, mods, on, templates, ov_meta)
    em.write("docs/init-report.json", json.dumps(report, indent=2, sort_keys=True) + "\n", "renderer", layer="renderer")
    stored = stored_answers(given, ans, overlay_dir=ov_meta.dir if ov_meta else None) if given is not None else ans
    em.write("docs/init-answers.json", json.dumps(stored, indent=2, sort_keys=True) + "\n", "renderer", layer="renderer")
    return dict(report, seeded=sorted(set(seeded)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="renderer", description=__doc__.splitlines()[0])
    ap.add_argument("--answers", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--templates", default=str(TEMPLATES_DIR))
    ap.add_argument("--overlay", default=None)
    args = ap.parse_args(argv)
    if sys.version_info < (3, 11):
        print("init-project needs Python >= 3.11", file=sys.stderr)
        return 2
    try:
        given = read_answers(args.answers)
        ans = validate(given, overlay_dir=args.overlay)
        report = render_project(ans, Path(args.out), Path(args.templates), given,
                                overlay_dir=args.overlay)
    except (AnswersError, RenderError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps({k: report[k] for k in ("harness", "modules_on", "modules_off", "hooks_skipped")}, indent=2))
    return 0


__all__ = ["render_project", "load_modules", "resolve_enabled", "is_empty_or_bare_git_dir",
           "RenderError", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
