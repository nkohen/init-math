"""Renderer tests: golden fixtures, determinism, module resolution, refusals, independence."""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))

from renderer import answers as answers_mod, render  # noqa: E402
from renderer.answers import AnswersError, load_answers, slugify, validate, warnings_for  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
TEMPLATES = render.TEMPLATES_DIR
FIXTURES = ("answers-claude-lean.json", "answers-codex-theory.json", "answers-codex-behavior.json")
AG_FIXTURES = ("answers-antigravity-lean.json", "answers-antigravity-theory.json",
               "answers-dual-claude-antigravity.json")
# Words that must never appear in templates or rendered output: the generated project
# must not depend on, or name, the machine or project it was distilled from.
FORBIDDEN = re.compile(r"/Users/|/home/")
AGENTS_BUDGET = 24 * 1024


def _render(fixture: str, out: Path, templates: Path = TEMPLATES) -> dict:
    given = json.loads((FIX / fixture).read_text())
    return render.render_project(validate(given), out, templates, given)


def _tree(d: Path) -> list[str]:
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


def _make_minimal_selftest_dir(d: Path) -> Path:
    (d / "bin").mkdir(parents=True, exist_ok=True)
    (d / "notes").mkdir(parents=True, exist_ok=True)
    (d / "hooks").mkdir(parents=True, exist_ok=True)
    src_bin = TEMPLATES / "core" / "files" / "bin"
    base_bin = ROOT / "skills/init-math/scripts/base/templates/core/files/bin"
    shutil.copy2(src_bin / "selftest", d / "bin" / "selftest")
    (d / "bin" / "selftest").chmod(0o755)
    shutil.copy2(base_bin / "_py311.py", d / "bin" / "_py311.py")
    (d / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (d / "notes" / "procedures.md").write_text("# Procedures\n", encoding="utf-8")
    return d


def _sha_files(out: Path, rels: list[str], extra: str = "") -> str:
    h = hashlib.sha256()
    for rel in sorted(rels):
        p = out / rel
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        if p.is_file():
            h.update(p.read_bytes())
        else:
            h.update(b"<MISSING>")
        h.update(b"\0")
    if extra:
        h.update(extra.encode("utf-8"))
    return h.hexdigest()


def _selftest_dep_keys(out: Path) -> dict[str, str | None]:
    """Dependency fingerprints for every bin/selftest job in a rendered project."""
    keys: dict[str, str | None] = {}
    proof_extra = ""
    toml_path = out / "project.toml"
    if toml_path.is_file():
        with open(toml_path, "rb") as fh:
            proof_cfg = tomllib.load(fh).get("gates", {}).get("proof", {})
        proof_extra = json.dumps(proof_cfg, sort_keys=True)

    coupled_hooks: dict[str, str | None] = {
        "hooks/selftest/test_py311_reexec.py": None,
        "hooks/selftest/test_commit_gate.py": _sha_files(
            out,
            ["hooks/selftest/test_commit_gate.py", ".githooks/pre-commit",
             "bin/gate-stamp", "hooks/_payload.py"],
            extra=proof_extra,
        ),
        "hooks/selftest/test_gate_dispatch_log.py": _sha_files(
            out,
            ["hooks/selftest/test_gate_dispatch_log.py", "hooks/gate-dispatch-log.py",
             ".githooks/pre-commit", "hooks/_payload.py", "hooks/_dispatch_state.py"],
        ),
        "hooks/selftest/test_minors_round_nudge.py": _sha_files(
            out,
            ["hooks/selftest/test_minors_round_nudge.py", "hooks/minors-round-nudge.py",
             "bin/gate-stamp", "hooks/_payload.py"],
        ),
        "hooks/selftest/test_agent_brief_lint.py": _sha_files(
            out,
            ["hooks/selftest/test_agent_brief_lint.py", "hooks/agent-brief-lint.py",
             "bin/plan-check", "hooks/_payload.py"],
        ),
        "hooks/selftest/test_post_commit_push.py": _sha_files(
            out,
            ["hooks/selftest/test_post_commit_push.py", ".githooks/post-commit"],
        ),
        "hooks/selftest/test_reflect_on_failure.py": _sha_files(
            out,
            ["hooks/selftest/test_reflect_on_failure.py", "hooks/reflect-on-failure.py",
             "bin/journal", "hooks/_payload.py"],
        ),
        "hooks/selftest/test_worker_model_guard.py": _sha_files(
            out,
            ["hooks/selftest/test_worker_model_guard.py", "hooks/worker-model-guard.py",
             "project.toml", "hooks/_payload.py"],
        ),
    }

    named = _named_siblings(out)
    tdir = out / "hooks" / "selftest"
    for t in sorted(tdir.glob("test_*.py")) if tdir.is_dir() else []:
        rel = t.relative_to(out).as_posix()
        job_name = f"hook selftest {rel}"
        if rel in coupled_hooks:
            keys[job_name] = coupled_hooks[rel]
        else:
            stem = t.stem.removeprefix("test_")
            keys[job_name] = _sha_files(
                out,
                [rel, f"hooks/{stem}.py", f"hooks/{stem.replace('_', '-')}.py",
                 "hooks/_payload.py", "hooks/_dispatch_state.py", "bin/_py311.py",
                 *named(rel)],
            )

    bin_dir = out / "bin"
    bin_all = [p.relative_to(out).as_posix() for p in sorted(bin_dir.iterdir()) if p.is_file()]
    for p in sorted(bin_dir.iterdir()):
        if p.name == "selftest" or not p.is_file() or not os.access(p, os.X_OK):
            continue
        head = "".join(p.read_text(encoding="utf-8", errors="replace").splitlines(True)[:15])
        if "selftest: yes" not in head:
            continue
        job_name = f"bin/{p.name} --selftest"
        if p.name == "exp-run":
            keys[job_name] = _sha_files(
                out,
                ["bin/exp-run", "bin/_py311.py", "experiments/TEMPLATE/driver.py",
                 "experiments/TEMPLATE/run.toml", "bin/guard-run", *named(f"bin/{p.name}")],
            )
        elif p.name == "check-changed":
            keys[job_name] = _sha_files(out, bin_all)
        else:
            keys[job_name] = _sha_files(out, [f"bin/{p.name}", "bin/_py311.py",
                                              *named(f"bin/{p.name}")])

    return keys


_QUOTED = re.compile(r"""["']([A-Za-z0-9_.\-/]+)["']""")
_LOCAL_IMPORT = re.compile(r"^\s*(?:from|import)\s+(_[A-Za-z0-9_]+)\b", re.M)


def _named_siblings(out: Path):
    """A function giving, for one selftest source file, the project files it may read besides
    itself: local `_helper` modules it imports from its own folder (and, through them, what
    they name), and every file under bin/, hooks/ or .githooks/ whose name appears in a quoted
    string literal there (a test that copies `bin/tie-check`, a script whose selftest copies its
    sibling `gate-stamp`). Over-inclusion only costs deduplication; a missed file would let a
    changed dependency go untested, so the scan is deliberately broad."""
    by_name: dict[str, set[str]] = {}
    for sub in ("bin", "hooks", ".githooks"):
        d = out / sub
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.is_file():
                rel = p.relative_to(out).as_posix()
                by_name.setdefault(p.name, set()).add(rel)
                by_name.setdefault(rel, set()).add(rel)

    def deps(rel: str) -> list[str]:
        found: set[str] = set()
        todo, done = [rel], set()
        while todo:
            cur = todo.pop()
            if cur in done:
                continue
            done.add(cur)
            p = out / cur
            if not p.is_file():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            for m in _LOCAL_IMPORT.finditer(text):
                helper = (p.parent / f"{m.group(1)}.py").relative_to(out).as_posix()
                if (out / helper).is_file():
                    found.add(helper)
                    todo.append(helper)
            for m in _QUOTED.finditer(text):
                lit = m.group(1)
                found.update(by_name.get(lit, ()))
                found.update(by_name.get(lit.rsplit("/", 1)[-1], ()) if "/" in lit else ())
        found.discard(rel)
        return sorted(found)

    return deps


def _plan_skip_files(outs: list[tuple[str, Path]], tmp: Path) -> list[tuple[str, Path, Path]]:
    """Deduplicate bin/selftest sub-jobs across rendered projects: each distinct
    (job, dependency key) runs in exactly one project, and every structural check, and every
    job without a key, still runs in all of them. A job goes to the project, among those that
    hold it, with the fewest jobs so far (in the given order on ties), so the parallel runs stay
    balanced; the plan is fixed before anything runs, so it is deterministic."""
    deps = {name: _selftest_dep_keys(out) for name, out in outs}
    load = {name: 0 for name, _ in outs}
    owner: dict[tuple[str, str], str] = {}
    for job, key in sorted({(j, k) for d in deps.values() for j, k in d.items() if k is not None}):
        holders = [name for name, _ in outs if deps[name].get(job) == key]
        pick = min(holders, key=lambda n: load[n])
        owner[(job, key)] = pick
        load[pick] += 1
    planned = []
    for name, out in outs:
        skip = sorted(j for j, k in deps[name].items()
                      if k is not None and owner[(j, k)] != name)
        f = tmp / f"skip-{name}.txt"
        f.write_text("\n".join(skip) + ("\n" if skip else ""), encoding="utf-8")
        planned.append((name, out, f))
    return planned


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="init-math test ")  # space on purpose
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


class GoldenTests(TempDirCase):
    def test_fixtures_render(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                rep = _render(fx, out)
                self.assertTrue((out / "AGENTS.md").exists())
                self.assertTrue((out / "project.toml").exists())
                with open(out / "project.toml", "rb") as f:
                    tomllib.load(f)  # must parse
                self.assertIn("core", rep["modules_on"])

    def test_awkward_answers_stay_valid_toml(self):
        # Interview answers are free text: quotes, backslashes and ''' must survive intact.
        a = json.loads((FIX / FIXTURES[0]).read_text())
        nasty = "say \"hi\" \\ back'''slash"
        regex = "out of memory\\s+'''"
        rule = "never write \\lim without a topology '''"
        a["project"]["name"] = nasty
        a["stack"]["run_cmd"] = "run --tag \"x\" {driver}"
        a["stack"]["failure_signatures"] = [{"label": "quote \" label", "regex": regex}]
        a["stack"]["hygiene_rules"] = [rule]
        out = self.tmp / "awkward"
        render.render_project(validate(a), out, TEMPLATES)
        with open(out / "project.toml", "rb") as f:
            t = tomllib.load(f)
        self.assertEqual(t["project"]["name"], nasty)
        self.assertEqual(t["stack"]["run_cmd"], "run --tag \"x\" {driver}")
        self.assertEqual(t["stack"]["failure_signatures"][0]["regex"], regex)
        self.assertEqual(t["hygiene"]["rules"], [rule])

    def test_deterministic(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                a, b = self.tmp / f"{fx}-a", self.tmp / f"{fx}-b"
                _render(fx, a)
                _render(fx, b)
                self.assertEqual(_tree(a), _tree(b))
                _, mismatch, errors = filecmp.cmpfiles(a, b, _tree(a), shallow=False)
                self.assertEqual((mismatch, errors), ([], []))

    def test_stored_answers_rerender_identically(self):
        # docs/init-answers.json is the normalized copy the handover offers in place of the
        # interview's answers file, so it must render the same project.
        for fx in FIXTURES:
            with self.subTest(fx):
                a, b = self.tmp / f"{fx}-a", self.tmp / f"{fx}-b"
                _render(fx, a)
                stored = json.loads((a / "docs/init-answers.json").read_text())
                render.render_project(validate(stored), b, TEMPLATES, stored)
                self.assertEqual(_tree(a), _tree(b))
                _, mismatch, errors = filecmp.cmpfiles(a, b, _tree(a), shallow=False)
                self.assertEqual((mismatch, errors), ([], []))

    def test_stored_answers_leave_defaults_unset(self):
        """docs/init-answers.json keeps what the interview decided but not init-math's
        defaults, so a later init-math (an upgrade) applies its own: a new default worker
        model reaches the re-rendered project; an explicit choice stays."""
        x = self.tmp / "x"
        _render(FIXTURES[1], x)
        stored = json.loads((x / "docs/init-answers.json").read_text())
        self.assertEqual(stored["tiers"], {})
        self.assertNotIn("failure_signatures", stored["stack"])
        self.assertEqual(stored["experiments"]["limits"], {})
        with mock.patch.dict(answers_mod.DEFAULT_TIERS,
                             {"codex": {"strong": "gpt-6-astra", "worker": "newer-worker"}}):
            y = self.tmp / "y"
            render.render_project(load_answers(x / "docs/init-answers.json"), y, TEMPLATES)
        with open(y / ".codex/agents/worker.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model"], "newer-worker")
        a = json.loads((FIX / FIXTURES[1]).read_text())
        a["tiers"] = {"worker": "my-worker"}
        a["experiments"] = {"limits": {"full": {"mem_mb": 7000}}}
        z = self.tmp / "z"
        render.render_project(validate(a), z, TEMPLATES, a)
        stored = json.loads((z / "docs/init-answers.json").read_text())
        self.assertEqual(stored["tiers"], {"worker": "my-worker"})
        self.assertEqual(stored["experiments"]["limits"], {"full": {"mem_mb": 7000}})

    def test_harness_specific_files(self):
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        self.assertEqual((c / "CLAUDE.md").read_text(), "@AGENTS.md\n")
        self.assertFalse((x / "CLAUDE.md").exists())
        self.assertIn("Claude Code", (c / "AGENTS.md").read_text())
        self.assertIn("Codex CLI", (x / "AGENTS.md").read_text())
        self.assertNotIn("Claude Code", (x / "AGENTS.md").read_text())

    def test_codex_git_commits(self):
        # Default: a permission profile that makes .git writable but keeps .codex/.agents read.
        x = self.tmp / "x"
        _render(FIXTURES[1], x)
        with open(x / ".codex/config.toml", "rb") as f:
            cfg = tomllib.load(f)
        self.assertEqual(cfg["default_permissions"], "project-git")
        prof = cfg["permissions"]["project-git"]
        self.assertEqual(prof["extends"], ":workspace")
        self.assertEqual(prof["filesystem"][":workspace_roots"],
                         {".git": "write", ".codex": "read", ".agents": "read"})
        # Opt-out: no profile, and OWNER.md says how to turn it on.
        a = json.loads((FIX / FIXTURES[1]).read_text())
        a["codex"] = {"git_commits": False}
        y = self.tmp / "y"
        render.render_project(validate(a), y, TEMPLATES)
        with open(y / ".codex/config.toml", "rb") as f:
            self.assertEqual(tomllib.load(f), {"model": "gpt-6-astra",
                                               "model_auto_compact_token_limit": 300000,
                                               "sandbox_workspace_write": {"network_access": True}})
        self.assertIn('default_permissions = "project-git"', (y / "docs/OWNER.md").read_text())
        a["codex"] = {"git_commits": "no"}
        with self.assertRaises(AnswersError):
            validate(a)
        # Claude projects get no Codex config.
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        self.assertFalse((c / ".codex").exists())

    # Every key the Codex config may hold, each one named in Codex's documentation
    # (config reference and permissions page; owner decision 2026-11-11: no undocumented key).
    CODEX_DOC_KEYS = {
        "model", "model_auto_compact_token_limit", "default_permissions",
        "permissions.<name>.description", "permissions.<name>.extends",
        "permissions.<name>.filesystem", "permissions.<name>.network.enabled",
        "sandbox_workspace_write.network_access",
    }

    def _codex_keys(self, cfg):
        keys = set()
        for k, v in cfg.items():
            if k == "permissions":
                for prof in v.values():
                    for pk, pv in prof.items():
                        if pk == "network":
                            keys |= {f"permissions.<name>.network.{nk}" for nk in pv}
                        else:
                            keys.add(f"permissions.<name>.{pk}")
            elif isinstance(v, dict):
                keys |= {f"{k}.{sk}" for sk in v}
            else:
                keys.add(k)
        return keys

    def test_codex_network(self):
        """Network on by default for Codex commands (owner decision, 2026-11-11), in the
        permission profile when agents commit and in the legacy sandbox table otherwise;
        `codex.network: false` turns it off; stored answers without the key get it on."""
        base = json.loads((FIX / FIXTURES[1]).read_text())
        self.assertNotIn("network", base.get("codex") or {})  # a stored answers file from before
        for gc in (True, False):
            for net in (None, True, False):
                with self.subTest(git_commits=gc, network=net):
                    a = json.loads(json.dumps(base))
                    a["codex"] = {"git_commits": gc}
                    if net is not None:
                        a["codex"]["network"] = net
                    out = self.tmp / f"n-{gc}-{net}"
                    render.render_project(validate(a), out, TEMPLATES)
                    with open(out / ".codex/config.toml", "rb") as f:
                        cfg = tomllib.load(f)
                    self.assertLessEqual(self._codex_keys(cfg), self.CODEX_DOC_KEYS)
                    want = net is not False
                    if gc:
                        self.assertEqual(cfg["permissions"]["project-git"]["network"],
                                         {"enabled": want})
                        # the two systems are not mixed (Codex docs: "not both")
                        self.assertNotIn("sandbox_workspace_write", cfg)
                    else:
                        self.assertEqual(cfg["sandbox_workspace_write"], {"network_access": want})
                        self.assertNotIn("permissions", cfg)
                        self.assertNotIn("default_permissions", cfg)
        a = json.loads(json.dumps(base))
        a["codex"] = {"network": "yes"}
        with self.assertRaises(AnswersError):
            validate(a)

    def test_auto_compaction_and_codex_worker_tier(self):
        """Both harnesses compact at 300k tokens (Claude `autoCompactWindow`, Codex
        `model_auto_compact_token_limit`); Codex workers default to gpt-6-luna, reviewers stay
        on the strong tier; program review is on by default (colleague trial, 2026-10-22)."""
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        self.assertEqual(json.loads((c / ".claude/settings.json").read_text())["autoCompactWindow"],
                         300000)
        with open(x / ".codex/config.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model_auto_compact_token_limit"], 300000)
        self.assertNotIn("autoCompactWindow", (x / ".codex/hooks.json").read_text())
        with open(x / ".codex/agents/worker.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model"], "gpt-6-luna")
        with open(x / ".codex/agents/claim-auditor.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model"], "gpt-6-astra")
        for out in (c, x):
            self.assertIn("program_review", json.loads((out / "docs/init-report.json").read_text())
                          ["modules_on"])
            rules = "".join((out / f).read_text() for f in ("AGENTS.md", "COORDINATOR.md") if (out / f).exists())
            self.assertIn("## Program review", rules)

    def test_work_folders_and_doctor(self):
        """Every project has work/ (index + template) and bin/doctor; the notes/ nudge is
        registered for edits (colleague trial, 2026-10-22: 1,046 files in a flat notes/)."""
        for fx in FIXTURES:
            out = self.tmp / f"w-{fx}"
            _render(fx, out)
            with self.subTest(fx):
                self.assertTrue((out / "work/_index.md").is_file())
                self.assertTrue((out / "work/TEMPLATE/README.md").is_file())
                self.assertTrue(os.access(out / "bin/doctor", os.X_OK))
                self.assertIn("work/<slug>/", (out / "AGENTS.md").read_text())
                cfg = (out / (".claude/settings.json" if "claude" in fx else ".codex/hooks.json"))
                self.assertIn("file-home-nudge.py", cfg.read_text())

    def test_writeups_home(self):
        """Every project has a home for papers: writeups/ with
        an index and a README template (status, root, Goals, Motivation), bin/build-paper, a
        git-ignored build/; the reader reviewers are required at release, cut/ is outside
        the proof check."""
        for fx in FIXTURES:
            out = self.tmp / f"wu-{fx}"
            rep = _render(fx, out)
            with self.subTest(fx):
                self.assertTrue((out / "writeups/_index.md").is_file())
                readme = (out / "writeups/TEMPLATE/README.md").read_text()
                for line in ("status: draft", "root: paper.tex", "pages:", "## Goals", "## Motivation"):
                    self.assertIn(line, readme)
                self.assertTrue(os.access(out / "bin/build-paper", os.X_OK))
                self.assertTrue((out / "docs/discipline/writeups.md").is_file())
                self.assertIn("writeups/**/build/", (out / ".gitignore").read_text())
                self.assertIn("writeups/<paper-slug>/", (out / "AGENTS.md").read_text())
                with open(out / "project.toml", "rb") as f:
                    gates = tomllib.load(f)["gates"]
                self.assertIn("writeups/*/cut/**", gates["proof"]["exclude"])
                rel = [r for r in gates.get("rules", []) if r.get("require_on")]
                if "readers" in rep["modules_on"]:
                    self.assertEqual(rel, [{"paths": ["writeups/*/README.md"],
                                            "status": ["release", "submitted"],
                                            "require_on": "root",
                                            "gates": ["provenance", "expositor", "cold-reader"]},
                                           {"paths": ["writeups/*/README.md"],
                                            "status": ["release", "submitted"],
                                            "when": r"^spine:\s*[^\s#]",
                                            "require_on": "root",
                                            "gates": ["structure-editor"]}])
                else:
                    self.assertEqual(rel, [])

    def test_labelled_work_note_rule_and_brief_scaffold(self):
        """0.4.0 T12: every project with the commit gate asks for the claim-auditor on a labelled
        finding line in a work note (`changed_when`); every project ships bin/brief-scaffold and
        the owner-lever hook."""
        for fx in FIXTURES:
            out = self.tmp / f"t12-{fx}"
            rep = _render(fx, out)
            with self.subTest(fx):
                self.assertTrue(os.access(out / "bin/brief-scaffold", os.X_OK))
                self.assertTrue((out / "hooks/owner-lever-check.py").is_file())
                with open(out / "project.toml", "rb") as f:
                    rules = tomllib.load(f).get("gates", {}).get("rules", [])
                labelled = [r for r in rules if r.get("changed_when")]
                if "commit_gate" in rep["modules_on"]:
                    self.assertEqual(len(labelled), 1)
                    self.assertEqual(labelled[0]["gates"], ["claim-auditor"])
                    self.assertRegex("x = 4 [Computed: bin/x]", labelled[0]["changed_when"])
                    self.assertNotRegex("x = 4, computed by hand", labelled[0]["changed_when"])
                else:
                    self.assertEqual(labelled, [])

    def test_agents_md_budget(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                n = len((out / "AGENTS.md").read_bytes())
                self.assertLessEqual(n, AGENTS_BUDGET, f"AGENTS.md is {n} bytes")

    def test_no_unrendered_tags(self):
        for fx in FIXTURES:
            out = self.tmp / fx
            _render(fx, out)
            for rel in _tree(out):
                text = (out / rel).read_text(encoding="utf-8", errors="replace")
                with self.subTest(fx=fx, file=rel):
                    self.assertNotRegex(text, r"\{\{[#/!]?[a-zA-Z_.@!]")

    def test_selftest_passes(self):
        outs = []
        for fx in FIXTURES:
            out = self.tmp / fx
            _render(fx, out)
            outs.append((fx, out))
        outer = min(len(outs), os.cpu_count() or 2)
        inner = max(1, (os.cpu_count() or 4) // outer)
        # A sub-job whose script and dependencies are byte-identical in two fixtures runs in
        # one of them (structural checks run in all): _plan_skip_files.
        planned = _plan_skip_files(outs, self.tmp)

        def run_one(item: tuple[str, Path, Path]) -> tuple[str, subprocess.CompletedProcess]:
            fx, out, skip = item
            env = {**os.environ, "SELFTEST_JOBS": str(inner), "SELFTEST_SKIP_FILE": str(skip)}
            return fx, subprocess.run(
                [sys.executable, str(out / "bin" / "selftest")],
                capture_output=True, text=True, timeout=300, env=env,
            )

        with ThreadPoolExecutor(max_workers=outer) as pool:
            for fx, r in pool.map(run_one, planned):
                with self.subTest(fx):
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_report_written(self):
        out = self.tmp / "r"
        _render(FIXTURES[1], out)
        rep = json.loads((out / "docs" / "init-report.json").read_text())
        self.assertEqual(rep["harness"], "codex")
        ans = json.loads((out / "docs" / "init-answers.json").read_text())
        self.assertEqual(ans["project"]["owner"], "B. Mathematician")

    def test_usage_hook_registered(self):
        """Usage statistics stays on under the theory-only preset; its hook is registered on
        Stop and SubagentStop everywhere and on SessionEnd only where the harness has it."""
        want = {FIXTURES[0]: ({"Stop", "SubagentStop", "SessionEnd"}, ".claude/settings.json"),
                FIXTURES[1]: ({"Stop", "SubagentStop"}, ".codex/hooks.json")}
        for fx, (events, cfg_path) in want.items():
            with self.subTest(fx):
                out = self.tmp / f"u-{fx}"
                rep = _render(fx, out)
                self.assertIn("usage", rep["modules_on"])
                hooks = json.loads((out / cfg_path).read_text())["hooks"]
                got = {ev for ev, groups in hooks.items()
                       if any("usage-log.py" in h["command"] for g in groups for h in g["hooks"])}
                self.assertEqual(got, events)
                self.assertNotIn("usage-log.py", json.dumps(rep["hooks_skipped"]))

    def test_web_tools_preapproved_with_firsthand(self):
        """Claude projects pre-approve web search/fetch for the (often background) lit-search
        agent; without the firsthand module, or on Codex, no permissions block is written."""
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        cfg = json.loads((c / ".claude/settings.json").read_text())
        self.assertEqual(cfg["permissions"]["allow"][:2], ["WebSearch", "WebFetch"])
        self.assertIn("## Web access", (c / "docs/OWNER.md").read_text())
        a = json.loads((FIX / FIXTURES[0]).read_text())
        a.setdefault("modules", {}).setdefault("disable", []).append("firsthand")
        n = self.tmp / "n"
        render.render_project(validate(a), n, TEMPLATES)
        allow = json.loads((n / ".claude/settings.json").read_text())["permissions"]["allow"]
        self.assertFalse({"WebSearch", "WebFetch"} & set(allow), allow)
        self.assertNotIn("## Web access", (n / "docs/OWNER.md").read_text())
        x = self.tmp / "x"
        _render(FIXTURES[1], x)
        self.assertNotIn("permissions", json.loads((x / ".codex/hooks.json").read_text()))

    def test_only_check_scripts_preapproved(self):
        """Claude projects pre-approve the project's own check-and-record scripts, each one
        that exists, and never one that runs an arbitrary command."""
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        allow = json.loads((c / ".claude/settings.json").read_text())["permissions"]["allow"]
        cmds = {r[len("Bash("):-len(":*)")].removeprefix("./") for r in allow if r.startswith("Bash(")}
        self.assertIn("bin/selftest", cmds)
        self.assertIn("bin/doctor", cmds)
        self.assertIn("bin/wiki-check", cmds)
        self.assertIn("bin/question-check", cmds)
        for cmd in cmds:
            self.assertTrue((c / cmd).is_file(), cmd)
        for runs_anything in ("exp-run", "guard-run", "bg-run", "wait-until-done", "heartbeat",
                              "lean-build"):
            self.assertNotIn(f"bin/{runs_anything}", cmds)


    def test_main_thread_on_strong_tier(self):
        """The main thread runs on the strong tier: Claude's settings.json `model`, Codex's
        config.toml `model` (the 2026-10-09 Codex run had it on the worker model)."""
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        self.assertEqual(json.loads((c / ".claude/settings.json").read_text())["model"], "opus")
        with open(x / ".codex/config.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model"], "gpt-6-astra")
        self.assertNotIn("model", json.loads((x / ".codex/hooks.json").read_text()))

    def test_claude_advisor_off(self):
        """Claude projects switch the advisor tool off for every session (tier pilot,
        2026-11-09: no detectable gain on the referee, no per-agent switch)."""
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        self.assertEqual(json.loads((c / ".claude/settings.json").read_text())["env"],
                         {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1"})
        self.assertNotIn("env", json.loads((x / ".codex/hooks.json").read_text()))
        a = json.loads((FIX / FIXTURES[1]).read_text())
        a["tiers"] = {"strong": "my-best-model"}
        y = self.tmp / "y"
        render.render_project(validate(a), y, TEMPLATES)
        with open(y / ".codex/config.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model"], "my-best-model")

    def test_referee_pinned_on_claude(self):
        """The proof-referee runs on Sonnet at high effort on Claude, with the citation rule
        rated by its repair (tier pilot, owner's adoption 2026-11-10); Codex keeps the strong
        tier. The bench's arms edit the referee by exact text, so their anchors must be in it."""
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        ref = (c / ".claude/agents/proof-referee.md").read_text(encoding="utf-8")
        head = ref.split("\n---\n", 1)[0]
        self.assertIn("\nmodel: sonnet\neffort: high", head)
        self.assertIn("\nmodel: opus\neffort: high",
                      (c / ".claude/agents/red-team.md").read_text(encoding="utf-8").split("\n---\n", 1)[0])
        with open(x / ".codex/agents/proof-referee.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model"], "gpt-6-astra")
        sys.path.insert(0, str(ROOT / "tests" / "bench"))
        import bench  # noqa: E402
        for anchor in ("CITE_REPAIR", "VERDICT_LINE", "SEVERITY_ANCHORED", "MULTI_CRUX", "MULTI_CRUX_END"):
            with self.subTest(anchor):
                self.assertEqual(ref.count(getattr(bench, anchor)), 1)
        self.assertNotIn(bench.CITE_RULE, ref)

    def test_severity_check_claude_only(self):
        """The severity-check (owner's adoption of F1, 2026-11-11) is emitted on Claude only,
        on Sonnet at high effort, with the rating rule the bench measured (ADJUDICATE_REPAIR),
        and the commit gate lets its NO-MAJOR stand in for the referee's pass."""
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        sc = (c / ".claude/agents/severity-check.md").read_text(encoding="utf-8")
        self.assertIn("\nmodel: sonnet\neffort: high", sc.split("\n---\n", 1)[0])
        sys.path.insert(0, str(ROOT / "tests" / "bench"))
        import bench  # noqa: E402
        rule = bench.ADJUDICATE_REPAIR
        rule = rule[rule.index("Rate each objection"):rule.index("fine as written.") + len("fine as written.")]
        self.assertIn(" ".join(rule.split()), " ".join(sc.split()))
        with open(c / "project.toml", "rb") as f:
            gates = tomllib.load(f)["gates"]
        self.assertEqual(gates["overrules"], {"severity-check": "proof-referee"})
        self.assertEqual(gates["verdicts"]["severity-check"], ["NO-MAJOR"])
        self.assertFalse((x / ".codex/agents/severity-check.toml").exists())
        # The commit gate's selftest exercises [gates.overrules] on every harness; nothing an
        # agent reads names the severity-check.
        for p in x.rglob("*"):
            if p.is_file() and ".git" not in p.parts and "selftest" not in p.parts:
                with self.subTest(p.name):
                    self.assertNotIn("severity-check", p.read_text(encoding="utf-8", errors="ignore"))

    def test_claim_auditor_medium_effort_claude(self):
        """The claim-auditor keeps the strong model at medium effort on Claude (owner,
        2026-11-12); Codex has no effort pin for it."""
        c, x = self.tmp / "c", self.tmp / "x"
        _render(FIXTURES[0], c)
        _render(FIXTURES[1], x)
        head = (c / ".claude/agents/claim-auditor.md").read_text(encoding="utf-8").split("\n---\n", 1)[0]
        self.assertIn("\nmodel: opus\neffort: medium", head)
        self.assertNotIn("medium", (x / ".codex/agents/claim-auditor.toml").read_text(encoding="utf-8"))

    def test_codex_effort_pins(self):
        """Codex agent files carry `model_reasoning_effort`, a key Codex documents for custom
        agents (2026-11-13; not run on Codex): medium for worker-tier agents, high for the
        strong-tier reviewers, none on the frozen ones (they inherit the session's). The Claude
        files take no effort from an `effort@codex` pin."""
        frozen = {"claim-auditor", "proof-referee", "severity-check"}
        for fx in FIXTURES[1:]:
            with self.subTest(fx):
                x = self.tmp / fx
                _render(fx, x)
                seen = {}
                for p in sorted((x / ".codex/agents").glob("*.toml")):
                    with open(p, "rb") as f:
                        d = tomllib.load(f)
                    seen[d["name"]] = d
                    if d["name"] in frozen:
                        self.assertNotIn("model_reasoning_effort", d, d["name"])
                    elif d["model"] == "gpt-6-luna":
                        self.assertEqual(d["model_reasoning_effort"], "medium", d["name"])
                    else:
                        self.assertEqual(d["model_reasoning_effort"], "high", d["name"])
                self.assertEqual(seen["worker"]["model_reasoning_effort"], "medium")
                self.assertEqual(seen["red-team"]["model_reasoning_effort"], "high")
                self.assertNotIn("model_reasoning_effort",
                                 (x / ".codex/agents/claim-auditor.toml").read_text())
                owner = (x / "docs/OWNER.md").read_text()
                self.assertIn("**Reasoning effort.**", owner)
                self.assertIn("the claim-auditor and the proof-referee, set none", owner)
                self.assertIn("Reasoning effort is set per agent file", (x / "docs/discipline/tiers.md").read_text())
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        worker_tier = {"worker", "exp-worker", "lean-worker", "lit-search"}
        for p in (c / ".claude/agents").glob("*.md"):
            head = p.read_text(encoding="utf-8").split("\n---\n", 1)[0]
            if p.stem in worker_tier:
                self.assertNotIn("effort:", head, p.name)
            elif p.stem in ("claim-auditor", "fix-worker"):
                self.assertIn("\neffort: medium", head, p.name)
            else:
                self.assertIn("\neffort: high", head, p.name)
        self.assertNotIn("Reasoning effort", (c / "docs/OWNER.md").read_text())
        self.assertNotIn("model_reasoning_effort", (c / "docs/discipline/tiers.md").read_text())

    def test_codex_effort_pin_must_be_a_documented_level(self):
        t = self.tmp / "t"
        shutil.copytree(TEMPLATES, t)
        p = t / "modules/13-tiers/agents/worker.md.tmpl"
        p.write_text(p.read_text().replace("effort@codex: medium", "effort@codex: turbo"))
        with self.assertRaises(ValueError):
            _render(FIXTURES[1], self.tmp / "o", t)
        # a documented level other than the defaults is emitted as written
        p.write_text(p.read_text().replace("effort@codex: turbo", "effort@codex: xhigh"))
        _render(FIXTURES[1], self.tmp / "o2", t)
        with open(self.tmp / "o2/.codex/agents/worker.toml", "rb") as f:
            self.assertEqual(tomllib.load(f)["model_reasoning_effort"], "xhigh")

    def test_unknown_pin_refused(self):
        t = self.tmp / "t"
        shutil.copytree(TEMPLATES, t)
        p = t / "modules/05-gates/agents/proof-referee.md.tmpl"
        p.write_text(p.read_text().replace("effort@claude: high", "effort@cursor: high"))
        with self.assertRaises(render.RenderError):
            _render(FIXTURES[0], self.tmp / "o", t)

    def test_guard_run_without_memory_sampling(self):
        """Where process memory cannot be read (no `ps`, no /proc: the Codex sandbox on macOS),
        guard-run's memory checks are SKIPPED, not failed, and bin/selftest shows a WARN."""
        out = self.tmp / "g"
        _render(FIXTURES[0], out)
        only_sleep = self.tmp / "bin-no-ps"
        only_sleep.mkdir()
        (only_sleep / "sleep").symlink_to(shutil.which("sleep"))
        r = subprocess.run([sys.executable, str(out / "bin/guard-run"), "--selftest"],
                           capture_output=True, text=True, timeout=120,
                           env={**os.environ, "PATH": str(only_sleep)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotRegex(r.stdout, r"(?m)^FAIL ")
        if not Path("/proc").is_dir():
            self.assertIn("SKIP memory sampling works on this machine", r.stdout)
            self.assertIn("PASS without memory sampling, --json records mem_enforced: false", r.stdout)
        # bin/selftest turns a script's SKIP line into a WARN that does not fail the run.
        skip_dir = _make_minimal_selftest_dir(self.tmp / "skip")
        fake = skip_dir / "bin" / "skipper"
        fake.write_text("#!/usr/bin/env python3\n# selftest: yes\nprint('SKIP x: cannot here')\n")
        fake.chmod(0o755)
        r = subprocess.run([sys.executable, str(skip_dir / "bin/selftest")],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"WARN\s+bin/skipper --selftest\s+SKIP x: cannot here")

    def test_guard_run_selftest_ignores_its_temp_path(self):
        """A flaky failure (seen twice in the full suite): the --tail check searched stderr for
        the line `l1`, but stderr's header names the log, whose random temp path can contain it.
        The selftest must pass whatever its temp dir is called, and without a stdin of its own."""
        out = self.tmp / "g"
        _render(FIXTURES[0], out)
        tmpdir = self.tmp / "tmp-l1-l2-l3-tail-one"
        tmpdir.mkdir()
        r = subprocess.run([sys.executable, str(out / "bin/guard-run"), "--selftest"],
                           capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL,
                           env={**os.environ, "TMPDIR": str(tmpdir)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotRegex(r.stdout, r"(?m)^FAIL ")

    def test_selftest_shows_the_end_of_a_failing_check_without_v(self):
        """An intermittent failure must leave evidence: bin/selftest prints the FAIL lines and the
        last lines of a failing check's output even without -v (-v prints everything)."""
        out = _make_minimal_selftest_dir(self.tmp / "sv")
        fake = out / "bin" / "noisy"
        fake.write_text("#!/usr/bin/env python3\n# selftest: yes\nimport sys\n"
                        "for i in range(30):\n    print('FAIL the one check' if i == 3 else f'PASS line {i}')\n"
                        "sys.exit(1)\n")
        fake.chmod(0o755)
        run = lambda *a: subprocess.run([sys.executable, str(out / "bin/selftest"), *a], capture_output=True,
                                        text=True, timeout=300, stdin=subprocess.DEVNULL).stdout
        quiet, loud = run(), run("-v")
        self.assertIn("FAIL the one check", quiet)
        self.assertIn("PASS line 29", quiet)
        self.assertNotIn("PASS line 10", quiet)
        self.assertIn("earlier lines hidden", quiet)
        self.assertIn("PASS line 10", loud)

    def test_selftest_skip_file_and_jobs_keep_structural_checks(self):
        """SELFTEST_SKIP_FILE skips only named hook/bin selftest jobs; structural checks still run."""
        out = _make_minimal_selftest_dir(self.tmp / "sk")
        passer = out / "bin" / "passer"
        passer.write_text("#!/usr/bin/env python3\n# selftest: yes\nprint('PASS ok')\n")
        passer.chmod(0o755)
        skipme = out / "bin" / "skipme"
        skipme.write_text("#!/usr/bin/env python3\n# selftest: yes\nimport sys\nprint('FAIL skipped')\nsys.exit(1)\n")
        skipme.chmod(0o755)
        skip_file = self.tmp / "skip.txt"
        skip_file.write_text("# skip failing fake job\nbin/skipme --selftest\n", encoding="utf-8")
        r = subprocess.run([sys.executable, str(out / "bin/selftest")],
                           capture_output=True, text=True, timeout=300,
                           env={**os.environ, "SELFTEST_SKIP_FILE": str(skip_file), "SELFTEST_JOBS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("bin/passer --selftest", r.stdout)
        self.assertNotIn("bin/skipme --selftest", r.stdout)

        # Structural checks (hook syntax and AGENTS.md size limit) remain unconditional.
        skip_file.write_text("bin/skipme --selftest\nbin/passer --selftest\n", encoding="utf-8")
        bad_hook = out / "hooks" / "bad.py"
        bad_hook.write_text("def broken(:\n", encoding="utf-8")
        r_bad = subprocess.run([sys.executable, str(out / "bin/selftest")],
                               capture_output=True, text=True, timeout=300,
                               env={**os.environ, "SELFTEST_SKIP_FILE": str(skip_file)})
        self.assertNotEqual(r_bad.returncode, 0, r_bad.stdout)
        self.assertIn("hooks/bad.py", r_bad.stdout)
        bad_hook.unlink()

        (out / "AGENTS.md").write_text("x" * 33_000, encoding="utf-8")
        r_big = subprocess.run([sys.executable, str(out / "bin/selftest")],
                               capture_output=True, text=True, timeout=300,
                               env={**os.environ, "SELFTEST_SKIP_FILE": str(skip_file)})
        self.assertNotEqual(r_big.returncode, 0, r_big.stdout)
        self.assertIn("AGENTS.md", r_big.stdout)

    def test_gitattributes_marks_binary_files(self):
        """A PDF (and the other binary types a math project keeps) is `binary` in git's eyes, so
        whitespace checks and the commit gate never decode it as text (a trial project lacked this)."""
        out = self.tmp / "ga"
        _render(FIXTURES[0], out)
        subprocess.run(["git", "init", "-q", str(out)], check=True)
        names = ["paper.pdf", "fig/plot.png", "data/run.npz", "bundle.zip", "notes.docx", "main.tex"]
        r = subprocess.run(["git", "-C", str(out), "check-attr", "binary", "diff", "--", *names],
                           capture_output=True, text=True, check=True)
        got = {tuple(line.split(": ")[:2]): line.split(": ")[2] for line in r.stdout.splitlines()}
        for n in names[:-1]:
            with self.subTest(n):
                self.assertEqual(got[(n, "binary")], "set")
                self.assertEqual(got[(n, "diff")], "unset")
        self.assertEqual(got[("main.tex", "binary")], "unspecified")  # text stays text
        self.assertEqual(
            subprocess.run(["git", "-C", str(out), "check-attr", "merge", "--", "logs/a.jsonl"],
                           capture_output=True, text=True).stdout.strip(),
            "logs/a.jsonl: merge: union")  # the union-merge rules are untouched


TIE_BRIEF = """# A task

## Question tie
question: Q001 / A1
via: C001
kind: decides
outcomes:
- if a congruence mod l^2 for some l >= 13 fails to lift → C001 is refuted and A1 needs the extra case
- if every congruence found lifts → C001 is confirmed on the family and A1 reduces to the k = 1 list
"""


class InterviewChoiceTests(TempDirCase):
    """The three optional interview answers: the one active question, run limits, and the
    exposition slots. Each is rendered with and without the answer."""

    def _fixture(self, fx: str) -> dict:
        return json.loads((FIX / fx).read_text())

    def _run(self, out: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *args], input=stdin, capture_output=True,
                              text=True, timeout=120, cwd=out)

    def test_active_question_rendered_and_checked(self):
        # With: the theory fixture chose Q001.
        x = self.tmp / "x"
        _render(FIXTURES[1], x)
        q = next((x / "wiki/questions").glob("Q001-*.md")).read_text()
        self.assertIn("\nstatus: active ", q)
        self.assertIn("\nactivated-by: B. Mathematician\n", q)
        self.assertIn("| active |", (x / "wiki/questions/_index.md").read_text())
        self.assertIn("you chose Q001", (x / "docs/OWNER.md").read_text())
        r = self._run(x, str(x / "bin/question-check"), "--root", str(x))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 FAIL", r.stdout)
        # Without: every question proposed, OWNER.md asks the owner to pick one.
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        q = next((c / "wiki/questions").glob("Q001-*.md")).read_text()
        self.assertIn("\nstatus: proposed ", q)
        self.assertNotIn("| active |", (c / "wiki/questions/_index.md").read_text())
        self.assertIn("Decide the first questions", (c / "docs/OWNER.md").read_text())
        r = self._run(c, str(c / "bin/question-check"), "--root", str(c))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # tie-check: a task tied to Q001 fails while Q001 is proposed and passes once the
        # owner chose it in the interview (same fixture, only active_question differs).
        r = self._run(c, str(c / "bin/tie-check"), "--root", str(c), "-", stdin=TIE_BRIEF)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("T2", r.stdout)
        a = self._fixture(FIXTURES[0])
        a["seeds"]["active_question"] = "Q001"
        ca = self.tmp / "ca"
        render.render_project(validate(a), ca, TEMPLATES)
        r = self._run(ca, str(ca / "bin/tie-check"), "--root", str(ca), "-", stdin=TIE_BRIEF)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self._run(ca, str(ca / "bin/question-check"), "--root", str(ca))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 FAIL", r.stdout)

    def test_active_question_validated(self):
        for bad in ("Q009", "q001", 1, ["Q001"]):
            with self.subTest(bad):
                a = self._fixture(FIXTURES[1])
                a["seeds"]["active_question"] = bad
                with self.assertRaises(AnswersError):
                    validate(a)
        a = self._fixture(FIXTURES[1])
        a["seeds"]["active_question"] = ""
        self.assertFalse(any(q["active"] for q in validate(a)["seeds"]["questions"]))

    def test_run_limits(self):
        # With: the Lean fixture overrides smoke memory and both deep limits.
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        with open(c / "project.toml", "rb") as f:
            lim = tomllib.load(f)["experiments"]["limits"]
        self.assertEqual(lim, {"smoke": {"time_s": 120, "mem_mb": 1500},
                               "full": {"time_s": 7200, "mem_mb": 8000},
                               "deep": {"time_s": 86400, "mem_mb": 32000}})
        # Without: the defaults, which bin/exp-run also falls back to.
        a = self._fixture(FIXTURES[0])
        del a["experiments"]
        d = self.tmp / "d"
        render.render_project(validate(a), d, TEMPLATES)
        with open(d / "project.toml", "rb") as f:
            lim = tomllib.load(f)["experiments"]["limits"]
        from renderer.answers import DEFAULT_LIMITS
        self.assertEqual(lim, DEFAULT_LIMITS)
        exp_run = (d / "bin/exp-run").read_text()
        m = re.search(r"^DEFAULT_LIMITS = (\{.*?\})\n", exp_run, re.S | re.M)
        import ast
        self.assertEqual(ast.literal_eval(m.group(1)), DEFAULT_LIMITS)
        # Validation: positive numbers only, known tiers and keys only.
        for bad in ({"smoke": {"time_s": 0}}, {"full": {"mem_mb": -1}}, {"deep": {"time_s": "2h"}},
                    {"deep": {"time_s": True}}, {"huge": {"time_s": 1}}, {"smoke": {"cpu": 1}},
                    {"smoke": {"time_s": float("inf")}}, {"smoke": 5}):
            with self.subTest(bad):
                a["experiments"] = {"limits": bad}
                with self.assertRaises(AnswersError):
                    validate(a)

    def test_exposition_slots(self):
        def owner_item(out: Path) -> str:
            text = (out / "docs/OWNER.md").read_text()
            return " ".join(re.findall(r"^- \*\*(Fill the exposition slots|List your prior work|"
                                       r"Name a model text)", text, re.M))
        # With both: the slots are filled and OWNER.md has nothing left to ask.
        c = self.tmp / "c"
        _render(FIXTURES[0], c)
        ex = (c / "docs/discipline/exposition.md").read_text()
        self.assertIn("- A. Researcher, Congruences for eta-quotients", ex)
        self.assertIn("- Ahlgren, Ono: Congruence properties", ex)
        self.assertNotIn("<title, year", ex)
        self.assertNotIn("<fill in", ex)
        self.assertEqual(owner_item(c), "")
        # Without: both placeholders stay (the reviewers detect them) and OWNER.md asks.
        x = self.tmp / "x"
        _render(FIXTURES[1], x)
        ex = (x / "docs/discipline/exposition.md").read_text()
        self.assertIn("- <title, year", ex)
        self.assertIn("<fill in", ex)
        self.assertEqual(owner_item(x), "Fill the exposition slots")
        # One of the two: OWNER.md asks only for the empty slot.
        for keep, want in (("prior_work", "Name a model text"), ("model_text", "List your prior work")):
            with self.subTest(keep):
                a = self._fixture(FIXTURES[0])
                a["exposition"] = {keep: a["exposition"][keep]}
                out = self.tmp / f"one-{keep}"
                render.render_project(validate(a), out, TEMPLATES)
                self.assertEqual(owner_item(out), want)
        for bad in ({"prior_work": "one paper"}, {"prior_work": [1]}, {"model_text": ["a"]}, []):
            with self.subTest(bad):
                a = self._fixture(FIXTURES[0])
                a["exposition"] = bad
                with self.assertRaises(AnswersError):
                    validate(a)

class ProblemIdentityTests(TempDirCase):
    """Problem identity in the literature: the known-results record states the problem by its
    defining conditions, SEARCH-ALIASES.md has a Problem names table (filled from the
    interview, else by the first ingest), and lit-search and the briefs use both."""

    def test_record_scope_states_the_problem(self):
        out = self.tmp / "p"
        _render(FIXTURES[1], out)
        tmpl = (out / "wiki/known-results/TEMPLATE.md").read_text()
        scope = re.search(r"^- \*\*scope:\*\*(.*?)(?=^- \*\*)", tmpl, re.M | re.S).group(1)
        for words in ("class of objects", "defining conditions", "calls our problem",
                      "different problem from ours"):
            with self.subTest(words):
                self.assertIn(words, " ".join(scope.split()))

    def test_problem_names_from_the_interview(self):
        a = json.loads((FIX / FIXTURES[0]).read_text())
        a["seeds"]["problem_names"] = [
            {"name": "strict partitions", "relation": "same problem", "note": "partitions into distinct parts"},
            {"name": "distinct partition sums", "relation": "Different  problem",
             "note": "sums over the parts, not partition counts"}]
        out = self.tmp / "p"
        render.render_project(validate(a), out, TEMPLATES, a)
        text = (out / "SEARCH-ALIASES.md").read_text()
        section = text.split("## Problem names", 1)[1]
        self.assertIn("| strict partitions | same problem | partitions into distinct parts |", section)
        self.assertIn("| distinct partition sums | different problem |", section)
        self.assertNotIn("Empty so far", section)
        stored = json.loads((out / "docs/init-answers.json").read_text())
        self.assertEqual(len(stored["seeds"]["problem_names"]), 2)
        r = subprocess.run([sys.executable, str(out / "bin/glossary"), "strict partitions"],
                           capture_output=True, text=True, timeout=60)
        self.assertIn("| same problem |", r.stdout)  # a lookup by name finds the row
        for bad in ([{"name": "", "relation": "same problem"}], [{"name": "x", "relation": "alias"}],
                    [{"name": "a | b", "relation": "same problem"}], {"name": "x"}, ["x"]):
            with self.subTest(bad):
                a["seeds"]["problem_names"] = bad
                with self.assertRaises(AnswersError):
                    validate(a)

    def test_older_answers_render_an_empty_table_for_the_first_ingest(self):
        for fx in FIXTURES:  # none of the fixtures has seeds.problem_names
            with self.subTest(fx):
                self.assertNotIn("problem_names", (FIX / fx).read_text())
                out = self.tmp / fx
                _render(fx, out)
                section = (out / "SEARCH-ALIASES.md").read_text().split("## Problem names", 1)[1]
                self.assertIn("Empty so far: the first ingest fills it", section)
                self.assertTrue(section.rstrip().endswith("|---|---|---|"), section)

    def test_ingest_and_lit_search_use_the_names(self):
        out = self.tmp / "p"
        _render(FIXTURES[1], out)
        ingest = " ".join(next(out.glob(".*/skills/ingest/SKILL.md")).read_text().split())
        self.assertIn("**Problem names** in `SEARCH-ALIASES.md`. If the table is empty (the first ingest), fill it", ingest)
        self.assertIn("defining conditions", ingest)
        r = subprocess.run([sys.executable, str(out / "bin/wiki-check"), "--selftest"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout)
        lit = " ".join(next(out.glob(".codex/agents/lit-search.toml")).read_text().split())
        for words in ("Problem names", "same problem", "special case", "more general",
                      "different problem", "PROBLEM NAMES:"):
            with self.subTest(words):
                self.assertIn(words, lit)

    def test_briefs_carry_the_known_results_field(self):
        out = self.tmp / "p"
        _render(FIXTURES[1], out)
        for name in ("agent-brief.md", "worker-handoff.md", "dispatcher-brief.md",
                     "subagent-brief-checklist.md"):
            with self.subTest(name):
                text = (out / "docs/templates" / name).read_text()
                self.assertIn("Known-results checked:", text)
                self.assertIn("cite, don't re-prove", text)
        self.assertIn("Known-results checked:", (out / "AGENTS.md").read_text())
        # Without the known-results module the field is not asked for.
        a = json.loads((FIX / FIXTURES[1]).read_text())
        a["modules"]["disable"] = ["known_results"]
        bare = self.tmp / "bare"
        render.render_project(validate(a), bare, TEMPLATES, a)
        self.assertNotIn("Known-results checked:", (bare / "docs/templates/agent-brief.md").read_text())


class OldPythonTests(TempDirCase):
    def test_emitted_python_parses_as_python_3_8(self):
        """Every emitted Python file parses as Python 3.8. An older python3 that starts a hook,
        a script or the commit gate compiles the whole file before anything runs, so the re-run
        under Python >= 3.11 (hooks/_payload.py, bin/_py311.py, .githooks/pre-commit) only gets
        its chance when the file parses there."""
        import ast
        for fx in FIXTURES:
            out = self.tmp / fx
            _render(fx, out)
            for p in sorted(out.rglob("*")):
                if not p.is_file() or p.suffix not in ("", ".py"):
                    continue
                src = p.read_text(encoding="utf-8", errors="replace")
                if p.suffix == "" and not src.startswith("#!/usr/bin/env python"):
                    continue
                with self.subTest(fixture=fx, file=p.relative_to(out).as_posix()):
                    ast.parse(src, filename=str(p), feature_version=(3, 8))

    def test_emitted_python_compiles_under_an_old_interpreter(self):
        """`feature_version` does not reject syntax that only the running parser accepts (a
        nested same-quote f-string parses on 3.12+), so the emitted files are also compiled by
        an older python3 when this machine has one (/usr/bin/python3, python3.10, 3.9, 3.8)."""
        old = None
        for c in ("/usr/bin/python3", *(shutil.which(f"python3.{m}") for m in (10, 9, 8))):
            if c and os.path.isfile(c):
                r = subprocess.run([c, "-c", "import sys; print(sys.version_info < (3, 11))"],
                                   capture_output=True, text=True)
                if r.stdout.strip() == "True":
                    old = c
                    break
        if not old:
            self.skipTest("no Python older than 3.11 on this machine")
        files = []
        for fx in FIXTURES:
            out = self.tmp / fx
            _render(fx, out)
            for p in sorted(out.rglob("*")):
                if p.is_file() and p.suffix in ("", ".py"):
                    src = p.read_text(encoding="utf-8", errors="replace")
                    if p.suffix == ".py" or src.startswith("#!/usr/bin/env python"):
                        files.append(str(p))
        code = ("import sys\nbad=[]\nfor f in sys.argv[1:]:\n    try:\n"
                "        compile(open(f, encoding='utf-8').read(), f, 'exec')\n"
                "    except SyntaxError as e:\n        bad.append(f + ': ' + str(e))\n"
                "print('\\n'.join(bad))\n")
        r = subprocess.run([old, "-c", code, *files], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "", f"{old} cannot compile:\n{r.stdout}{r.stderr}")


class GitignoreTests(TempDirCase):
    def test_experiment_bundles_not_ignored(self):
        """The generated .gitignore keeps bin/bg-run's top-level runs/ out of git but never an
        experiment's run bundle (experiments/<slug>/runs/<timestamp>/), which is committed."""
        out = self.tmp / "p"
        _render("answers-claude-lean.json", out)
        subprocess.run(["git", "init", "-q", str(out)], check=True)
        for rel in ("experiments/x/runs/t1/analysis.md", "runs/t2/out.log"):
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            (out / rel).write_text("x\n")
        def ignored(rel: str) -> bool:
            return subprocess.run(["git", "check-ignore", "-q", rel], cwd=out).returncode == 0
        self.assertFalse(ignored("experiments/x/runs/t1/analysis.md"))
        self.assertTrue(ignored("runs/t2/out.log"))


class IndependenceTests(TempDirCase):
    def test_templates_clean(self):
        for p in sorted(TEMPLATES.rglob("*")):
            if p.is_file() and p.suffix not in (".pyc",):
                with self.subTest(str(p.relative_to(TEMPLATES))):
                    self.assertIsNone(FORBIDDEN.search(p.read_text(encoding="utf-8", errors="replace")))

    def test_rendered_clean(self):
        for fx in FIXTURES:
            out = self.tmp / fx
            _render(fx, out)
            for rel in _tree(out):
                with self.subTest(fx=fx, file=rel):
                    m = FORBIDDEN.search((out / rel).read_text(encoding="utf-8", errors="replace"))
                    self.assertIsNone(m, m and m.group(0))


class ProbeModuleTests(TempDirCase):
    """Exercise every emission path with the test-only probe module."""

    def _templates_with_probe(self) -> Path:
        t = self.tmp / "templates"
        shutil.copytree(TEMPLATES, t)
        shutil.copytree(FIX / "probe-module", t / "modules" / "99-probe")
        return t

    def test_claude_emission(self):
        t = self._templates_with_probe()
        out = self.tmp / "c"
        with mock.patch.dict(render.CATALOG, {"probe": 99}):
            rep = _render(FIXTURES[0], out, t)
        self.assertIn("probe", rep["modules_on"])
        agent = (out / ".claude/agents/probe-reviewer.md").read_text()
        self.assertIn("model: opus", agent)
        self.assertIn("tools: Read, Grep", agent)
        self.assertIn("Partition Congruences", (out / ".claude/skills/probe/SKILL.md").read_text())
        self.assertTrue((out / "probe/Q001-for-which-primes-l-and-moduli-does-p-l-k.md").exists()
                        or any(p.startswith("probe/Q001-") for p in _tree(out)))
        cfg = json.loads((out / ".claude/settings.json").read_text())
        self.assertIn("PreToolUse", cfg["hooks"])
        self.assertIn("## Probe", (out / "AGENTS.md").read_text())

    def test_codex_emission(self):
        t = self._templates_with_probe()
        out = self.tmp / "x"
        with mock.patch.dict(render.CATALOG, {"probe": 99}):
            rep = _render(FIXTURES[1], out, t)
        agent_toml = (out / ".codex/agents/probe-reviewer.toml").read_text()
        parsed = tomllib.loads(agent_toml)
        self.assertEqual(parsed["model"], "gpt-6-astra")
        self.assertIn("READ-ONLY", parsed["developer_instructions"])
        self.assertTrue((out / ".agents/skills/probe/SKILL.md").exists())
        cfg = json.loads((out / ".codex/hooks.json").read_text())
        pre = cfg["hooks"]["PreToolUse"][0]
        self.assertNotIn("AskUserQuestion", pre["matcher"])
        self.assertIn("--harness codex", pre["hooks"][0]["command"])
        self.assertEqual(rep["hooks_skipped"], [])

    def test_probe_hook_runs(self):
        t = self._templates_with_probe()
        out = self.tmp / "c"
        with mock.patch.dict(render.CATALOG, {"probe": 99}):
            _render(FIXTURES[0], out, t)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "ls"}, "cwd": str(out)}
        r = subprocess.run([sys.executable, str(out / "hooks/probe.py"), "--harness", "claude"],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env={"CLAUDE_PROJECT_DIR": str(out), "PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = json.loads((out / "logs/probe-payloads.jsonl").read_text().splitlines()[0])
        self.assertEqual(rec["action"], "shell")


LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def dangling_links(out: Path) -> list[str]:
    """Relative markdown links in rendered .md files whose target does not exist."""
    bad = []
    for rel in _tree(out):
        if not rel.endswith(".md"):
            continue
        for target in LINK.findall((out / rel).read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+:|^#", target):
                continue
            t = target.split("#")[0]
            if not (out / rel).parent.joinpath(t).resolve().exists():
                bad.append(f"{rel} -> {target}")
    return bad


class LinkTests(TempDirCase):
    def test_no_dangling_links(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                self.assertEqual(dangling_links(out), [])

    def test_leave_one_out(self):
        """Switching off any one removable module (and what depends on it) leaves a
        project with no dangling links that still passes its selftest."""
        mods = render.load_modules(TEMPLATES)
        removable = [m for m in mods if not m.core and m.status != "deferred"]
        outs = {}
        for m in removable:
            off = {m.id} | {d.id for d in mods if m.id in d.depends}
            a = json.loads((FIX / FIXTURES[0]).read_text())
            a["modules"]["disable"] = sorted(off)
            a["modules"]["enable"] = [x.id for x in mods if x.status == "opt-in" and x.id not in off]
            with self.subTest(m.id):
                out = self.tmp / f"loo-{m.id}"
                render.render_project(validate(a), out)
                self.assertEqual(dangling_links(out), [])
                outs[m.id] = out

        if os.environ.get("INIT_MATH_FAST_TESTS") == "1":
            return

        # Deduplicate unchanged selftest sub-jobs across leave-one-out variants while keeping
        # structural checks (AGENTS.md size, syntax, hooks, budgets) and all project-coupled
        # checks exact. Plan skip sets deterministically upfront, then run in parallel.
        run_items = _plan_skip_files([(mid, outs[mid]) for mid in sorted(outs)], self.tmp)

        outer = max(2, min(8, (os.cpu_count() or 4) // 2))
        inner = max(1, (os.cpu_count() or 4) // outer)

        def selftest(item: tuple[str, Path, Path]) -> tuple[str, subprocess.CompletedProcess]:
            mid, out, skip_file = item
            env = {
                **os.environ,
                "SELFTEST_TIMEOUT_SCALE": "4",
                "SELFTEST_JOBS": str(inner),
                "SELFTEST_SKIP_FILE": str(skip_file),
            }
            return mid, subprocess.run(
                [sys.executable, str(out / "bin" / "selftest")],
                capture_output=True, text=True, timeout=1200, env=env,
            )

        with ThreadPoolExecutor(max_workers=outer) as pool:
            results = dict(pool.map(selftest, run_items))
        for mid, r in results.items():
            with self.subTest(mid, step="selftest"):
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


# Review-machinery text that names an optional module: with that module (and what depends on it)
# off, none of it may appear in the documents, agents or skills.
SLICE_D_ONLY = {
    "questions": re.compile(r"^READING:", re.M),
    "commit_gate": re.compile(r"--new-cycle|--caveat-ok|--kind (last-look|exchange)"),
    "program_review": re.compile(r"Program review reads them|\(author\|review\)-miss"),
    "lean": re.compile(r"comparison of the formal\s+statement"),
}


class CoordinatorSplitTests(TempDirCase):
    """On Claude, AGENTS.md holds every agent's rules and COORDINATOR.md the main session's
    (a SessionStart hook gives it to the main session only); on Codex AGENTS.md holds both."""

    def test_claude_split_keeps_every_rule(self):
        out = self.tmp / "split"
        _render("answers-claude-lean.json", out)
        with mock.patch.object(render.ADAPTERS["claude"], "coordinator_file", ""):
            _render("answers-claude-lean.json", self.tmp / "whole")
        agents = (out / "AGENTS.md").read_text(encoding="utf-8")
        coord = (out / "COORDINATOR.md").read_text(encoding="utf-8")
        for h in ("## Safety guard", "## Experiments", "## Lean"):
            self.assertIn(h, agents)
            self.assertNotIn(h, coord)
        # Known results is split: every agent looks first; the brief field is the dispatcher's.
        self.assertIn("look up the object in `wiki/known-results/`", agents)
        self.assertNotIn("Known-results checked:", agents)
        self.assertIn("Known-results checked:", coord)
        for h in ("## Commit gate", "## Keep going", "## Research questions", "## Lines of attack"):
            self.assertIn(h, coord)
            self.assertNotIn(h, agents)
        self.assertIn("read COORDINATOR.md before your first action", agents)
        whole = (self.tmp / "whole" / "AGENTS.md").read_text(encoding="utf-8").splitlines()
        have = set(agents.splitlines()) | set(coord.splitlines())
        lost = [ln for ln in whole if ln.strip() and ln not in have]
        # reworded on purpose: the coordinator paragraph (3 lines), the ASK line, the split
        # firsthand line, and the reflection loop's ASK list, which also names COORDINATOR.md
        self.assertLessEqual(len(lost), 6, lost)
        cfg = json.loads((out / ".claude/settings.json").read_text())
        cmds = [h["command"] for g in cfg["hooks"]["SessionStart"] for h in g["hooks"]]
        self.assertEqual(sorted(c.split()[-1] for c in cmds if "coordinator-context" in c),
                         ["--dispatch", "--procedures", "1", "2", "3"])

    def test_codex_keeps_one_file(self):
        out = self.tmp / "codex"
        _render("answers-codex-behavior.json", out)
        self.assertFalse((out / "COORDINATOR.md").exists())
        agents = (out / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("## Safety guard", agents)
        self.assertIn("You are the coordinator unless your brief says you are a worker", agents)
        self.assertNotIn("COORDINATOR.md", agents)


class SliceDTests(TempDirCase):
    def test_review_machinery_present(self):
        """The brief, the last look, the re-review limit and the miss line reach the skill and
        the reviewers; the brief nudge is registered for Claude only."""
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                skills = next(out / d for d in (".claude/skills", ".agents/skills") if (out / d).is_dir())
                gate = (skills / "gate-chain/SKILL.md").read_text(encoding="utf-8")
                for needle in ("## The brief", "LAST LOOK", "**4 failing full reviews**", "review-miss:",
                               "owner-decision:", "## Disagreements"):
                    self.assertIn(needle, gate)
                agents = next(out / d for d in (".claude/agents", ".codex/agents") if (out / d).is_dir())
                text = {p.stem: p.read_text(encoding="utf-8") for p in agents.iterdir()}
                self.assertIn("LAST LOOK", text["claim-auditor"])
                self.assertIn("Predicted hardest step:", text["proof-referee"])
                self.assertIn("not checked: statement not supplied", text["proof-referee"])
                self.assertIn("Predicted hardest step:", text["red-team"])
                claude = "claude" in fx
                self.assertEqual("an **adjudicator**" in gate, claude)
                self.assertEqual((out / "hooks/brief-leak-nudge.py").is_file(), claude)
                cfg = out / (".claude/settings.json" if claude else ".codex/hooks.json")
                self.assertEqual("brief-leak-nudge.py" in cfg.read_text(), claude)

    def test_module_text_absent_when_off(self):
        mods = render.load_modules(TEMPLATES)
        for mid, pat in SLICE_D_ONLY.items():
            off = {mid} | {d.id for d in mods if mid in d.depends}
            a = json.loads((FIX / FIXTURES[0]).read_text())
            a["modules"]["disable"] = sorted(set(a["modules"].get("disable") or []) | off)
            a["modules"]["enable"] = [x for x in (a["modules"].get("enable") or []) if x not in off]
            with self.subTest(mid):
                out = self.tmp / f"off-{mid}"
                render.render_project(validate(a), out)
                hits = [rel for rel in _tree(out)
                        if rel.endswith(".md")
                        and pat.search((out / rel).read_text(encoding="utf-8", errors="replace"))]
                self.assertEqual(hits, [])


class WorkerRecordsGuardTests(TempDirCase):
    def test_worker_tier_list_and_registration(self):
        """project.toml's [tiers] worker_agents names exactly the emitted agents whose template
        says `tier: worker` (the hook cannot read a tier from a rendered Claude agent file),
        and the hook is registered on edits and shell calls on both harnesses (0.4.0 G9)."""
        tiers = {}
        for p in sorted(TEMPLATES.glob("modules/*/agents/*")):
            text = p.read_text(encoding="utf-8")
            name, tier = re.search(r"^name: *(\S+)", text, re.M), re.search(r"^tier: *(\w+)", text, re.M)
            tiers[name.group(1)] = tier.group(1)
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                rep = _render(fx, out)
                with open(out / "project.toml", "rb") as f:
                    t = tomllib.load(f)["tiers"]
                want = sorted(a for a in rep["agents"] if tiers.get(a) == "worker")
                self.assertEqual(t["worker_agents"], want)
                self.assertIn("worker", want)
                self.assertIn("bin/gate-stamp", t["worker_refused_commands"])
                self.assertTrue((out / "hooks/worker-records-guard.py").is_file())
                cfg = out / (".claude/settings.json" if "claude" in fx else ".codex/hooks.json")
                self.assertIn("worker-records-guard.py", cfg.read_text())


# Strings that only the attempts module (22) may put into a project. With the module off, a
# mention anywhere (a pointer in another module's doc, a plain script) would dangle.
ATTEMPTS_ONLY = re.compile(
    r"wiki/attempts|bin/attempts|principle-usage|principles\.toml|@principle:|\(principle:|"
    r"AUDIT DUE|STALE:|BUDGET REACHED|stall-audit|load .attack.|\$attack|`attack` skill|"
    r"attack skill|moves\.md|budget_returns|kind = \"move\"")


class AttemptsTests(TempDirCase):
    def test_absent_when_off(self):
        """With the attempts module off, nothing in the project mentions it."""
        for fx in FIXTURES:
            with self.subTest(fx):
                a = json.loads((FIX / fx).read_text())
                a["modules"]["disable"] = sorted(set(a["modules"].get("disable") or []) | {"attempts"})
                out = self.tmp / fx
                render.render_project(validate(a), out)
                hits = [rel for rel in _tree(out)
                        if ATTEMPTS_ONLY.search((out / rel).read_text(encoding="utf-8", errors="replace"))]
                self.assertEqual(hits, [])

    def test_claim_line_and_abstention_reach_the_worker(self):
        """The worker charter and the handoff carry the CLAIM line and the rule that
        abstaining comes after attempting."""
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                charter = next((out / d).glob("worker.*") for d in (".claude/agents", ".codex/agents")
                               if (out / d).is_dir())
                text = next(charter).read_text(encoding="utf-8")
                self.assertIn("NONE (escalated:", text)
                self.assertIn("abstain after, never instead", text)
                handoff = (out / "docs/templates/worker-handoff.md").read_text(encoding="utf-8")
                self.assertIn("CLAIM:", handoff)
                self.assertIn("Sub-goal:", handoff)

    def test_registry_is_valid(self):
        """The rendered principle registry parses, uses valid ids and trigger values, and
        every home doc it names exists (so a module guard cannot drop a rule's doc while
        keeping its entry)."""
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                r = subprocess.run([sys.executable, str(out / "bin/principle-usage"), "--check"],
                                   cwd=out, capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_attack_skill_and_moves(self):
        """Phase 2: the attack skill is emitted for each harness with the Budgets and Audit
        sections the flags name, every registered move has a section in moves.md, and core
        carries the field profile with or without the module."""
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                skill = next(p for d in (".claude/skills", ".agents/skills")
                             for p in [out / d / "attack/SKILL.md"] if p.is_file())
                text = skill.read_text(encoding="utf-8")
                self.assertIn("## 3. Budgets", text)
                self.assertIn("## 4. Audit (principle: stall-audit)", text)
                with open(out / "docs/principles.toml", "rb") as f:
                    reg = tomllib.load(f)
                moves = [k for k, v in reg.items() if v.get("kind") == "move"]
                self.assertEqual(len(moves), 14)
                doc = (out / "docs/discipline/moves.md").read_text(encoding="utf-8")
                for m in moves:
                    self.assertIn(f"\n## {m}\n", doc)
                with open(out / "project.toml", "rb") as f:
                    cfg = tomllib.load(f)
                self.assertEqual(cfg["field_profile"], {"small_cases_informative": True,
                                                        "construction": False})
                self.assertEqual(cfg["attempts"]["budget_returns"], 4)

    def test_phase2c_text_reaches_the_project(self):
        """The author check, anonymous reviewer briefs, rivals and credence, the experiment
        prediction, the Lean worker's CLAIM line and the core seeds-are-claims rule are all
        emitted where the agents read them."""
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                skills = next(out / d for d in (".claude/skills", ".agents/skills") if (out / d).is_dir())
                gate = (skills / "gate-chain/SKILL.md").read_text(encoding="utf-8")
                self.assertIn("the author check", gate)
                self.assertIn("Do not tell a reviewer who wrote or proposed the claim", gate)
                self.assertIn("seeds and framings are claims too", (out / "AGENTS.md").read_text(encoding="utf-8"))
                ledger = (out / "docs/discipline/conjecture-ledger.md").read_text(encoding="utf-8")
                self.assertIn("`rivals:`", ledger)
                self.assertIn("`credence:`", ledger)
                readme = out / "experiments/TEMPLATE/README.md"
                if readme.is_file():
                    self.assertIn("## Prediction", readme.read_text(encoding="utf-8"))
                lean = [p for d in (".claude/agents", ".codex/agents") for p in (out / d).glob("lean-worker.*")
                        if (out / d).is_dir()]
                for p in lean:
                    self.assertIn("CLAIM: PROVED", p.read_text(encoding="utf-8"))

    def test_fresh_project_usage_report_sees_a_gap(self):
        """In a project initialised today, a stall audit that came due and was not run shows
        as "trigger seen, unused", not "no data yet" (the registry is younger than the
        30-day window, which must not hide a trigger that already fired)."""
        out = self.tmp / "p"
        _render(FIXTURES[0], out)
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-qm", "init", "--no-verify"]):
            subprocess.run(cmd, cwd=out, env=env, check=True, capture_output=True)
        att = [sys.executable, str(out / "bin/attempts")]
        for i in (1, 2, 3):
            subprocess.run(att + ["new", "Q001", f"Approach {i}"], cwd=out, check=True, capture_output=True)
            subprocess.run(att + ["set-aside", f"L00{i}", "--broke", "x", "--kind", "method", "--checked", "hand check", "--revive", "y",
                                  "--excludes", "z", "--fails", "sufficient"],
                           cwd=out, check=True, capture_output=True)
        r = subprocess.run([sys.executable, str(out / "bin/principle-usage"), "--json"], cwd=out,
                           capture_output=True, text=True, timeout=120)
        rows = {x["id"]: x for x in json.loads(r.stdout)["rows"]}
        self.assertEqual(rows["stall-audit"]["verdict"], "trigger seen, unused", rows["stall-audit"])

    def test_interview_additions_render(self):
        """Phase 3: the field profile, the satellite settings, a question's seed examples and
        a volunteered move reach project.toml, the question file, the registry and moves.md;
        only the answers given are stored."""
        a = json.loads((FIX / FIXTURES[0]).read_text())
        a["field_profile"] = {"small_cases_informative": False, "construction": True}
        a["questions"] = {"satellites": False, "satellites_max": 2}
        a["seeds"]["questions"][0]["examples"] = {"simplest": "l = 5", "outside": "l = 13"}
        a["seeds"]["moves"] = [{"id": "map-attack-boundary", "says": "Map where known attacks break.",
                                "when": "a construction must resist attacks", "construction": True}]
        out = self.tmp / "p"
        render.render_project(validate(a), out, TEMPLATES, a)
        with open(out / "project.toml", "rb") as f:
            cfg = tomllib.load(f)
        self.assertEqual(cfg["field_profile"], {"small_cases_informative": False, "construction": True})
        self.assertEqual((cfg["questions"]["satellites"], cfg["questions"]["satellites_max"]), (False, 2))
        q = next((out / "wiki/questions").glob("Q001-*.md")).read_text(encoding="utf-8")
        self.assertIn("Simplest: l = 5", q)
        self.assertIn("Outside probes: l = 13", q)
        with open(out / "docs/principles.toml", "rb") as f:
            reg = tomllib.load(f)
        self.assertEqual((reg["map-attack-boundary"]["kind"], reg["map-attack-boundary"]["construction"]),
                         ("move", True))
        self.assertIn("## map-attack-boundary", (out / "docs/discipline/moves.md").read_text(encoding="utf-8"))
        r = subprocess.run([sys.executable, str(out / "bin/principle-usage"), "--check"], cwd=out,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout)
        a2 = json.loads((FIX / FIXTURES[0]).read_text())
        out2 = self.tmp / "q"
        render.render_project(validate(a2), out2, TEMPLATES, a2)
        stored = json.loads((out2 / "docs/init-answers.json").read_text())
        self.assertNotIn("field_profile", stored)  # left to the defaults: not frozen
        a2["seeds"]["moves"] = [{"id": "toy-model", "says": "x"}]
        with self.assertRaises(Exception):
            validate(a2)

    def test_records_do_not_disturb_question_checks(self):
        """Attempt ids (L<nnn>) are invisible to the question tools, which parse A<n> as an
        answer shape: adding records changes neither question-check nor tie-check."""
        out = self.tmp / "p"
        _render(FIXTURES[0], out)
        env = {**os.environ, "ATTEMPTS_TODAY": "2026-01-01"}

        def checks() -> list[tuple[int, str]]:
            res = []
            for tool in ("question-check", "tie-check"):
                r = subprocess.run([sys.executable, str(out / "bin" / tool)], cwd=out,
                                   capture_output=True, text=True, env=env, timeout=120)
                res.append((r.returncode, r.stdout))
            return res

        before = checks()
        r = subprocess.run([sys.executable, str(out / "bin/attempts"), "new", "Q001",
                            "Induction on the size, see A1"], cwd=out, capture_output=True,
                           text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((out / "wiki/attempts/L001-induction-on-the-size-see.md").is_file())
        self.assertEqual(checks(), before)


# Argued-evidence terms that only the tiers module (13) and the conjecture ledger (02) may put into
# a project's documents. Scripts and hooks may name them (they guard at runtime), so only
# documents, agent files and skills are scanned.
ARGUED_ONLY = re.compile(r"\bARGUED\b")
CONJECTURES_ONLY = re.compile(r"@assumes|bin/residues|owner-override|conditional-on:|`argued:`")


def _doc_files(out: Path) -> list[str]:
    return [rel for rel in _tree(out) if rel.endswith(".md") and not rel.startswith(("bin/", "hooks/", ".githooks/"))]


class InformalArgumentTests(TempDirCase):
    def test_argued_verdict_and_method_reach_the_project(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                charter = next(p for d in (".claude/agents", ".codex/agents") for p in (out / d).glob("worker.*")
                               if (out / d).is_dir())
                self.assertIn("ARGUED (", charter.read_text(encoding="utf-8"))
                self.assertIn("ARGUED (", (out / "docs/templates/worker-handoff.md").read_text(encoding="utf-8"))
                doc = (out / "docs/discipline/informal-arguments.md").read_text(encoding="utf-8")
                self.assertIn("## Perturb, do not reread", doc)
                self.assertTrue((out / "docs/templates/informal-argument.md").is_file())
                with open(out / "project.toml", "rb") as f:
                    self.assertIn("heuristic", tomllib.load(f)["arguments"]["labels"])

    def test_interview_labels_extend_the_vocabulary(self):
        a = json.loads((FIX / FIXTURES[0]).read_text())
        a["arguments"] = {"labels": ["numerical"]}
        out = self.tmp / "labels"
        render.render_project(validate(a), out, TEMPLATES, a)
        with open(out / "project.toml", "rb") as f:
            labels = tomllib.load(f)["arguments"]["labels"]
        self.assertEqual(labels[-1], "numerical")
        self.assertIn("heuristic", labels)
        a["arguments"] = {"labels": ["Not A Word"]}
        with self.assertRaises(Exception):
            validate(a)

    def _render_without(self, fx: str, off: set[str]) -> Path:
        a = json.loads((FIX / fx).read_text())
        mods = render.load_modules(TEMPLATES)
        off = set(off)
        while True:  # also switch off whatever depends on a module switched off
            more = {m.id for m in mods if set(m.depends) & off} - off
            if not more:
                break
            off |= more
        a["modules"]["disable"] = sorted(set(a["modules"].get("disable") or []) | off)
        out = self.tmp / (fx + "-" + "-".join(sorted(off)))
        render.render_project(validate(a), out)
        return out

    def test_argued_absent_without_tiers(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self._render_without(fx, {"tiers"})
                hits = [r for r in _doc_files(out) if ARGUED_ONLY.search((out / r).read_text(encoding="utf-8"))]
                self.assertEqual(hits, [])

    def test_assumptions_absent_without_conjectures(self):
        for fx in FIXTURES:
            with self.subTest(fx):
                out = self._render_without(fx, {"conjectures"})
                hits = [r for r in _doc_files(out) if CONJECTURES_ONLY.search((out / r).read_text(encoding="utf-8"))]
                self.assertEqual(hits, [])


def _copy_tree(dest: Path) -> Path:
    """What an extracted tarball of this tree holds: every tracked file, plus new files not
    yet tracked, as they are now (no .git, no ignored files). `git archive HEAD` would leave
    out changes that are not committed yet."""
    names = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others",
                            "--exclude-standard"], capture_output=True, check=True
                           ).stdout.decode().split("\0")
    for rel in filter(None, names):
        src = ROOT / rel
        if src.is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
    return dest


class RuleBudgetTests(TempDirCase):
    """The renderer records each rule file's word count; the project's bin/selftest warns when
    one grows more than 15% past it, and checks that the owner's procedures file is there."""

    def _selftest_module(self, out: Path):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("project_selftest", str(out / "bin/selftest"))
        spec = importlib.util.spec_from_loader("project_selftest", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_report_records_rule_words_and_is_deterministic(self):
        for fx in ("answers-claude-lean.json", "answers-codex-behavior.json"):
            with self.subTest(fx):
                a, b = self.tmp / (fx + "-a"), self.tmp / (fx + "-b")
                _render(fx, a)
                _render(fx, b)
                self.assertEqual((a / "docs/init-report.json").read_bytes(),
                                 (b / "docs/init-report.json").read_bytes())
                words = json.loads((a / "docs/init-report.json").read_text())["rule_words"]
                want = [n for n in ("AGENTS.md", "CLAUDE.md", "COORDINATOR.md") if (a / n).is_file()]
                want += [p.relative_to(a).as_posix() for p in (a / "docs/discipline").rglob("*.md") if p.is_file()]
                for base in (".claude/skills", ".agents/skills"):
                    if (a / base).is_dir():
                        want += [p.relative_to(a).as_posix() for p in (a / base).glob("*/SKILL.md") if p.is_file()]
                for pat in (".claude/agents/*.md", ".codex/agents/*.toml", ".agents/plugins/*/agents/*.md"):
                    want += [p.relative_to(a).as_posix() for p in a.glob(pat) if p.is_file()]
                self.assertEqual(sorted(words), sorted(set(want)))
                self.assertIn("docs/discipline/reflection-loop.md", words)
                self.assertEqual("COORDINATOR.md" in words, fx.startswith("answers-claude"))
                for rel, n in words.items():
                    self.assertEqual(n, len((a / rel).read_text(encoding="utf-8").split()), rel)

    def test_budget_warns_only_after_growth(self):
        out = self.tmp / "p"
        _render(FIXTURES[0], out)
        run = lambda: subprocess.run([sys.executable, str(out / "bin/selftest"), "--budget"],
                                     capture_output=True, text=True, timeout=120)
        r = run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"PASS\s+rule files within their word budget")  # a fresh render
        doc = out / "docs/discipline/reflection-loop.md"
        n = len(doc.read_text(encoding="utf-8").split())
        doc.write_text(doc.read_text(encoding="utf-8") + " another rule" * (n // 10 + 5), encoding="utf-8")
        r = run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # a WARN, not a FAIL
        self.assertRegex(r.stdout, r"WARN\s+rule files within their word budget")
        self.assertIn("docs/discipline/reflection-loop.md:", r.stdout)
        self.assertIn("removes at least as much as it adds", r.stdout)
        # A project rendered before the counts existed is not checked.
        rep = json.loads((out / "docs/init-report.json").read_text())
        del rep["rule_words"]
        (out / "docs/init-report.json").write_text(json.dumps(rep))
        self.assertIn("SKIP", run().stdout)

    def test_budget_counts_new_rule_files_in_the_total(self):
        out = self.tmp / "p"
        _render(FIXTURES[0], out)
        st = self._selftest_module(out)
        self.assertEqual(st.rule_budget(out), [])
        total = sum(json.loads((out / "docs/init-report.json").read_text())["rule_words"].values())
        (out / "docs/discipline/new-rules.md").write_text("# New\n" + "word " * (total // 5))
        # Unbaselined files MUST count against the total budget so new docs cannot bypass it.
        over, unbaselined = st.rule_budget_detail(out)
        self.assertTrue(any(line.startswith("total rule files:") for line in over), over)
        self.assertIn("docs/discipline/new-rules.md", unbaselined)
        # Growing a baselined file >15% also fails under --budget --strict.
        doc = out / "docs/discipline/reflection-loop.md"
        n = len(doc.read_text(encoding="utf-8").split())
        doc.write_text(doc.read_text(encoding="utf-8") + " extra" * (n // 5 + 5), encoding="utf-8")
        r = subprocess.run([sys.executable, str(out / "bin/selftest"), "--budget", "--strict"],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"FAIL\s+rule files within their word budget")

    def test_procedures_file_is_checked(self):
        out = self.tmp / "p"
        _render("answers-codex-behavior.json", out)
        agents = (out / "AGENTS.md").read_text(encoding="utf-8")
        self.assertRegex(agents, r"first turn of work, and read\s+\[notes/procedures.md\]")
        st = self._selftest_module(out)
        st.procedures_check(out)
        proc = out / "notes/procedures.md"
        self.assertIn("## Proofs and write-ups", proc.read_text(encoding="utf-8"))
        proc.write_text("  \n")
        st.procedures_check(out)
        proc.unlink()
        st.procedures_check(out)
        self.assertEqual([r[0] for r in st.results], ["PASS", "FAIL", "FAIL"])


class StampTests(TempDirCase):
    """The render stamp (docs/init-report.json: init_math.version and content_hash) names the
    renderer and templates, so it is the same for every install of the same files."""

    def _hash(self, templates: Path = TEMPLATES) -> str:
        from renderer.stamp import content_hash
        return content_hash(templates)

    def test_report_carries_the_stamp(self):
        out = self.tmp / "r"
        rep = _render(FIXTURES[0], out)
        on_disk = json.loads((out / "docs/init-report.json").read_text())
        self.assertEqual(on_disk["init_math"], rep["init_math"])
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(on_disk["init_math"]["version"], manifest["version"])
        self.assertRegex(on_disk["init_math"]["content_hash"], r"^sha256:[0-9a-f]{64}$")
        self.assertNotIn("commit", json.dumps(on_disk["init_math"]))

    def test_checkout_and_tarball_render_the_same_report(self):
        if subprocess.run(["git", "-C", str(ROOT), "rev-parse"], capture_output=True).returncode:
            self.skipTest("not a git checkout")
        tree = _copy_tree(self.tmp / "tarball")
        out_a, out_b = self.tmp / "checkout-out", self.tmp / "tarball-out"
        _render(FIXTURES[0], out_a)
        r = subprocess.run([sys.executable, "-W", "ignore", "-m", "renderer.render", "--answers",
                            str(FIX / FIXTURES[0]), "--out", str(out_b)],
                           cwd=tree / "skills/init-math/scripts", capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((out_a / "docs/init-report.json").read_bytes(),
                         (out_b / "docs/init-report.json").read_bytes())

    def test_bytecode_and_stray_files_do_not_change_the_hash(self):
        tmpl = self.tmp / "templates"
        shutil.copytree(TEMPLATES, tmpl, ignore=shutil.ignore_patterns("__pycache__"))
        before = self._hash(tmpl)
        for d in (tmpl, tmpl / "core/files/bin"):
            (d / "__pycache__").mkdir(exist_ok=True)
            (d / "__pycache__/x.cpython-311.pyc").write_bytes(b"\0bytecode")
            (d / ".DS_Store").write_bytes(b"\0finder")
            (d / "notes.md.swp").write_bytes(b"swap")
            (d / "doctor~").write_bytes(b"backup")
            (d / "._doctor").write_bytes(b"appledouble")
        self.assertEqual(self._hash(tmpl), before)
        # A render creates __pycache__ next to the renderer; a second render must agree.
        first, second = self.tmp / "one", self.tmp / "two"
        _render(FIXTURES[0], first)
        _render(FIXTURES[0], second)
        self.assertEqual((first / "docs/init-report.json").read_bytes(),
                         (second / "docs/init-report.json").read_bytes())
        # Junk in the templates is not emitted either.
        _render(FIXTURES[0], self.tmp / "three", tmpl)
        self.assertFalse(list((self.tmp / "three").rglob("*.swp")))
        self.assertFalse((self.tmp / "three/bin/doctor~").exists())

    def test_one_changed_byte_changes_the_hash(self):
        tmpl = self.tmp / "templates"
        shutil.copytree(TEMPLATES, tmpl, ignore=shutil.ignore_patterns("__pycache__"))
        before = self._hash(tmpl)
        self.assertEqual(before, self._hash())  # a copy hashes like the original
        for rel in ("core/files/AGENTS.md.tmpl",           # a template
                    "core/files/bin/doctor",                # a script copied as it is
                    "core/module.toml"):                    # a manifest
            with self.subTest(rel):
                p = tmpl / rel
                orig = p.read_bytes()
                p.write_bytes(orig + b" ")
                self.assertNotEqual(self._hash(tmpl), before)
                p.write_bytes(orig)
                self.assertEqual(self._hash(tmpl), before)
        # a new file, and a rename, also count
        (tmpl / "core/files/extra.txt").write_bytes(b"x")
        self.assertNotEqual(self._hash(tmpl), before)
        (tmpl / "core/files/extra.txt").rename(tmpl / "core/files/other.txt")
        self.assertNotEqual(self._hash(tmpl), before)


class ResolutionTests(unittest.TestCase):
    def setUp(self):
        self.mods = render.load_modules(TEMPLATES)
        self.base = validate(json.loads((FIX / FIXTURES[0]).read_text()))

    def test_core_cannot_be_disabled(self):
        a = json.loads(json.dumps(self.base))
        a["modules"]["disable"] = ["core"]
        with self.assertRaises(render.RenderError):
            render.resolve_enabled(self.mods, a)

    def test_unknown_module_rejected(self):
        a = json.loads(json.dumps(self.base))
        a["modules"]["disable"] = ["no-such-module"]
        with self.assertRaises(render.RenderError):
            render.resolve_enabled(self.mods, a)

    def test_catalog_typo_fails_render(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "t"
            shutil.copytree(TEMPLATES, t)
            frag = t / "core" / "AGENTS.fragment.md.tmpl"
            frag.write_text("{{#if modules.questoins}}x{{/if}}\n")
            with self.assertRaises(render.RenderError):
                render.render_project(self.base, Path(d) / "out", t)


class RefusalTests(TempDirCase):
    def test_nonempty_target_refused(self):
        (self.tmp / "keep.txt").write_text("x")
        with self.assertRaises(render.RenderError):
            _render(FIXTURES[0], self.tmp)

    def test_bad_answers(self):
        with self.assertRaises(AnswersError):
            validate({"project": {"name": "x"}})
        bad = json.loads((FIX / FIXTURES[0]).read_text())
        bad["seeds"]["conjectures"][0]["questions"] = ["Q009"]
        with self.assertRaises(AnswersError):
            validate(bad)

    def test_seed_slugs_and_ids(self):
        base = json.loads((FIX / FIXTURES[0]).read_text())
        for mutate, why in [
            (lambda a: a["seeds"]["sources"][0].update(slug="../escape"), "path in slug"),
            (lambda a: a["seeds"]["conjectures"][0].update(questions=[]), "conjecture with no question"),
            (lambda a: a["seeds"]["questions"].append(dict(a["seeds"]["questions"][0], id="Q001")),
             "duplicate id"),
        ]:
            with self.subTest(why):
                a = json.loads(json.dumps(base))
                mutate(a)
                with self.assertRaises(AnswersError):
                    validate(a)
        a = json.loads(json.dumps(base))
        a["seeds"]["sources"] = [{"cite": "Same Title"}, {"cite": "Same Title"}]
        slugs = [s["slug"] for s in validate(a)["seeds"]["sources"]]
        self.assertEqual(slugs, ["same-title", "same-title-2"])

    def test_slugs_keep_comparison_signs(self):
        self.assertEqual(slugify("No congruences for 13 ≤ l ≤ 31"), "no-congruences-for-13-le-l-le-31")
        self.assertEqual(slugify("a <= b, c >= d, e != f, p > k"), "a-le-b-c-ge-d-e-ne-f-p-gt-k")
        self.assertEqual(slugify("Thomassé"), "thomasse")

    def test_tie_must_cite_answer_shapes_as_numbers(self):
        base = json.loads((FIX / FIXTURES[2]).read_text())
        self.assertEqual(warnings_for(validate(base)), [])  # its tie cites A2 of Q001
        for tie, want in [
            ("If true, answer shape (a) holds for every large k.", "names an answer shape as (a)"),
            ("If true, A5 is answered with an explicit bound.", "cites A5, which no linked question"),
        ]:
            with self.subTest(tie):
                a = json.loads(json.dumps(base))
                a["seeds"]["conjectures"][0]["tie"] = tie
                w = warnings_for(validate(a))
                self.assertTrue(any(want in x for x in w), w)

    def test_cli(self):
        out = self.tmp / "cli out"
        r = subprocess.run([sys.executable, "-m", "renderer", "--answers", str(FIX / FIXTURES[1]),
                            "--out", str(out)], cwd=ROOT / "skills/init-math/scripts",
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["harness"], "codex")


class AntigravityTests(TempDirCase):
    def test_antigravity_fixtures_render_deterministic_under_budget_and_selftest(self):
        checks: list[tuple[str, Path, Path]] = []
        for fx in AG_FIXTURES:
            with self.subTest(fx):
                a, b = self.tmp / f"{fx}-a", self.tmp / f"{fx}-b"
                _render(fx, a)
                _render(fx, b)
                self.assertEqual(_tree(a), _tree(b))
                _, mismatch, errors = filecmp.cmpfiles(a, b, _tree(a), shallow=False)
                self.assertEqual((mismatch, errors), ([], []))
                stored = json.loads((a / "docs/init-answers.json").read_text())
                c = self.tmp / f"{fx}-c"
                render.render_project(validate(stored), c, TEMPLATES, stored)
                self.assertEqual(_tree(a), _tree(c))
                with open(a / "project.toml", "rb") as f:
                    tomllib.load(f)
                n_agents = len((a / "AGENTS.md").read_bytes())
                self.assertLessEqual(n_agents, 24_000, f"{fx}: AGENTS.md is {n_agents} > 24000")
                self.assertTrue((a / "COORDINATOR.md").is_file())
                self.assertTrue((a / ".agents/hooks.json").is_file())
                plugs = list((a / ".agents/plugins").glob("*-agents"))
                self.assertEqual(len(plugs), 1)
                self.assertTrue((plugs[0] / "plugin.json").is_file())
                for rel in _tree(a):
                    text = (a / rel).read_text(encoding="utf-8", errors="replace")
                    self.assertNotRegex(text, r"\{\{[#/!]?[a-zA-Z_.@!]")
                    if not rel.startswith("docs/init-"):
                        self.assertIsNone(FORBIDDEN.search(text), f"{fx}:{rel}")
                checks.append((fx, a, plugs[0]))

        outer = min(len(checks), os.cpu_count() or 2)
        inner = max(1, (os.cpu_count() or 4) // outer)
        has_agy = shutil.which("agy") is not None
        # Byte-identical sub-jobs run in one fixture only (structural checks in all).
        skips = {fx: f for fx, _, f in _plan_skip_files([(fx, a) for fx, a, _ in checks], self.tmp)}

        def run_ag(item: tuple[str, Path, Path]):
            fx, a, plug = item
            env = {**os.environ, "SELFTEST_JOBS": str(inner), "SELFTEST_SKIP_FILE": str(skips[fx])}
            r = subprocess.run([sys.executable, str(a / "bin/selftest")],
                               capture_output=True, text=True, timeout=300, env=env)
            v = None
            if has_agy:
                v = subprocess.run(["agy", "plugin", "validate", "--strict", "--json", str(plug)],
                                   capture_output=True, text=True, timeout=60)
            return fx, r, v

        with ThreadPoolExecutor(max_workers=outer) as pool:
            for fx, r, v in pool.map(run_ag, checks):
                with self.subTest(fx):
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    if v is not None:
                        self.assertEqual(v.returncode, 0, v.stdout + v.stderr)

    def test_single_antigravity_has_no_cross_harness_leaks(self):
        for fx in AG_FIXTURES[:2]:
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                rels = _tree(out)
                self.assertFalse(any(r.startswith((".claude/", ".codex/")) for r in rels), rels)
                for rel in rels:
                    txt = (out / rel).read_text(encoding="utf-8", errors="replace")
                    self.assertNotIn("$getting-started", txt, rel)
                    if not rel.startswith("hooks/selftest/") and rel != "hooks/_payload.py":
                        self.assertNotIn("AskUserQuestion", txt, rel)
                    if not rel.startswith("hooks/selftest/") and rel != "hooks/relay-check-nudge.py":
                        self.assertNotIn("severity-check", txt, rel)
                self.assertFalse(any("severity-check" in r for r in rels), rels)

    def test_dual_claude_antigravity_layout(self):
        out = self.tmp / "dual"
        _render("answers-dual-claude-antigravity.json", out)
        self.assertTrue((out / ".claude/settings.json").is_file())
        self.assertTrue((out / ".agents/hooks.json").is_file())
        self.assertTrue((out / "COORDINATOR.md").is_file())
        claude_cfg = json.loads((out / ".claude/settings.json").read_text())
        self.assertEqual(claude_cfg["env"]["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"], "1")
        with open(out / "project.toml", "rb") as f:
            toml = tomllib.load(f)
        self.assertEqual(toml["project"]["harnesses"], ["claude", "antigravity"])
        self.assertEqual(toml["tiers_by_harness"] if "tiers_by_harness" in toml else toml["tiers"]["antigravity"],
                         {"strong": "inherit", "worker": "flash"})
        # Single-Antigravity agent files use valid tier names, not concrete models or Claude aliases
        ag_dir = out / ".agents/plugins/dual-congruence-project-agents/agents"
        self.assertIn("model: inherit", (ag_dir / "proof-referee.md").read_text())
        self.assertIn("model: flash", (ag_dir / "worker.md").read_text())
        self.assertNotIn("severity-check", "\n".join(p.read_text() for p in (out / ".agents/skills").rglob("SKILL.md")))
        self.assertTrue((out / ".claude/agents/severity-check.md").is_file())

    def test_antigravity_refusals(self):
        base = json.loads((FIX / AG_FIXTURES[1]).read_text())
        for bad_tier in ("opus", "gemini-4-hydrogen-medium"):
            with self.subTest(bad_tier), self.assertRaises(AnswersError):
                validate({**base, "tiers": {"strong": bad_tier, "worker": "flash"}})

    def test_dual_codex_antigravity_fixture_and_q4_q5_seeds(self):
        fx = "answers-dual-codex-antigravity.json"
        a, b = self.tmp / "cx-ag-a", self.tmp / "cx-ag-b"
        _render(fx, a)
        _render(fx, b)
        self.assertEqual(
            {p.relative_to(a).as_posix(): p.read_bytes() for p in sorted(a.rglob("*")) if p.is_file()},
            {p.relative_to(b).as_posix(): p.read_bytes() for p in sorted(b.rglob("*")) if p.is_file()},
        )
        agents_txt = (a / "AGENTS.md").read_text()
        self.assertLessEqual(len(agents_txt.encode("utf-8")), 24_000)
        self.assertTrue((a / "COORDINATOR.md").is_file())
        self.assertIn("on Codex, read `COORDINATOR.md` yourself", agents_txt)
        self.assertTrue((a / ".codex/hooks.json").is_file())
        self.assertTrue((a / ".agents/hooks.json").is_file())
        self.assertTrue((a / ".agents/skills").is_dir())
        self.assertTrue((a / ".codex/agents/proof-referee.toml").is_file())
        ag_agents = a / ".agents/plugins/dual-codex-antigravity-project-agents/agents"
        self.assertTrue((ag_agents / "proof-referee.md").is_file())
        # Q4 wiring
        with open(a / "project.toml", "rb") as f:
            toml = tomllib.load(f)
        self.assertEqual(toml["cache"]["key_columns"], ["discriminant", "narrow"])
        self.assertEqual(toml["experiments"]["version_cmds"], ["python3 --version"])
        # Q5 wiring
        kr_files = list((a / "wiki/known-results").glob("K001-*.md"))
        self.assertEqual(len(kr_files), 1)
        kr_txt = kr_files[0].read_text()
        self.assertIn("Baseline density bound holds for squarefree moduli.", kr_txt)
        self.assertIn("Example (2024), Theorem 1.2", kr_txt)
        # selftest passes
        r = subprocess.run([sys.executable, str(a / "bin/selftest")], capture_output=True, text=True, timeout=240)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # agy plugin validate when agy is on PATH
        import shutil
        if shutil.which("agy"):
            plug = a / ".agents/plugins/dual-codex-antigravity-project-agents"
            rv = subprocess.run(["agy", "plugin", "validate", str(plug)], capture_output=True, text=True, timeout=60)
            self.assertEqual(rv.returncode, 0, rv.stdout + rv.stderr)

    def test_tiers_by_harness_round_trip_and_dual_agent_context(self):
        dual = json.loads((FIX / AG_FIXTURES[2]).read_text())
        dual["tiers_by_harness"] = {
            "claude": {"strong": "opus", "worker": "haiku"},
            "antigravity": {"strong": "pro", "worker": "flash_lite"},
        }
        a = self.tmp / "tbh-a"
        render.render_project(validate(dual), a, TEMPLATES, dual)
        stored = json.loads((a / "docs/init-answers.json").read_text())
        self.assertEqual(stored["tiers_by_harness"], dual["tiers_by_harness"])
        b = self.tmp / "tbh-b"
        render.render_project(validate(stored), b, TEMPLATES, stored)
        self.assertEqual((a / "project.toml").read_text(), (b / "project.toml").read_text())
        self.assertIn("model: haiku", (a / ".claude/agents/worker.md").read_text())
        ag_dir = a / ".agents/plugins/dual-congruence-project-agents/agents"
        self.assertIn("model: pro", (ag_dir / "claim-auditor.md").read_text())
        self.assertIn("model: flash_lite", (ag_dir / "worker.md").read_text())

        # Per-adapter agent context: when rendered for dual harnesses, Antigravity worker
        # sees Antigravity capabilities, not Claude-specific ones if they ever differ.
        with mock.patch.dict(render.ADAPTERS["antigravity"].CAPS, {"resume_subagent": False}):
            c = self.tmp / "tbh-c"
            render.render_project(validate(dual), c, TEMPLATES, dual)
            cl_w = (c / ".claude/agents/worker.md").read_text()
            ag_w = (c / ".agents/plugins/dual-congruence-project-agents/agents/worker.md").read_text()
            self.assertIn("by messaging you", cl_w)
            self.assertNotIn("by messaging you", ag_w)

    def test_antigravity_swarm_hook_and_skill_guidance(self):
        for fx in ("answers-antigravity-theory.json", "answers-dual-claude-antigravity.json"):
            with self.subTest(fx):
                out = self.tmp / fx
                _render(fx, out)
                hooks_cfg = json.loads((out / ".agents/hooks.json").read_text())
                matchers = [g["matcher"] for g in hooks_cfg[next(iter(hooks_cfg))]["PreToolUse"]]
                self.assertTrue(any("invoke_subagent|swarm" in m for m in matchers), matchers)
                gate_skill = (out / ".agents/skills/gate-chain/SKILL.md").read_text()
                self.assertIn('swarm(action="add"', gate_skill)
                self.assertIn('swarm(action="models")', gate_skill)
                self.assertIn(".agents/plugins/", gate_skill)
                coord = (out / "COORDINATOR.md").read_text()
                self.assertIn('swarm(action="models")', coord)
                self.assertIn(".agents/plugins/", coord)
                self.assertIn('workspace="inherit"', coord)
                self.assertIn('workspace="share"', coord)
                tiers = (out / "docs/discipline/tiers.md").read_text()
                self.assertIn("## Swarm sessions (Antigravity)", tiers)
                self.assertIn(".agents/plugins/", tiers)
                self.assertIn("Public-board leak hygiene", tiers)

        cl = self.tmp / "claude-only"
        _render("answers-claude-lean.json", cl)
        self.assertNotIn("Swarm sessions (Antigravity)", (cl / "docs/discipline/tiers.md").read_text())
        self.assertNotIn('swarm(action="models")', (cl / "COORDINATOR.md").read_text())
        self.assertNotIn('swarm(action="models")', (cl / "docs/discipline/tiers.md").read_text())

    def test_dual_harness_parity_check_in_selftest(self):
        import importlib.machinery
        import importlib.util

        out = self.tmp / "dual-parity"
        _render("answers-dual-claude-antigravity.json", out)

        def run_parity(root: Path):
            spec = importlib.util.spec_from_loader(
                "dual_selftest",
                importlib.machinery.SourceFileLoader("dual_selftest", str(root / "bin/selftest")),
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod._check_dual_harness_parity(root)
            return mod.results

        # Clean dual render passes parity (default allowlist covers skill-log.py, antigravity-drain.py, severity-check.md).
        res = run_parity(out)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0][0], "PASS", res)

        # Adding an unlisted hook, skill, and agent on one side triggers WARN.
        cl_settings = json.loads((out / ".claude/settings.json").read_text(encoding="utf-8"))
        cl_settings["hooks"]["PreToolUse"].append(
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/hooks/local-only.py\" --harness claude"}]}
        )
        (out / ".claude/settings.json").write_text(json.dumps(cl_settings, indent=2), encoding="utf-8")
        (out / ".claude/skills/local-skill").mkdir(parents=True)
        (out / ".claude/skills/local-skill/SKILL.md").write_text("# local\n", encoding="utf-8")
        (out / ".claude/agents/local-agent.md").write_text("---\nname: local-agent\n---\n", encoding="utf-8")

        res_warn = run_parity(out)
        self.assertEqual(res_warn[0][0], "WARN", res_warn)
        self.assertIn("local-only.py", res_warn[0][2])
        self.assertIn("local-skill", res_warn[0][2])
        self.assertIn("local-agent.md", res_warn[0][2])

        # Listing them in project.toml [selftest] single_harness restores PASS.
        pt = out / "project.toml"
        pt.write_text(
            pt.read_text(encoding="utf-8")
            + '\n[selftest]\nsingle_harness = ["local-only.py", "local-skill", "local-agent.md"]\n',
            encoding="utf-8",
        )
        res_ok = run_parity(out)
        self.assertEqual(res_ok[0][0], "PASS", res_ok)

        # Rule 9 capitalization fix on Antigravity gate-chain skill.
        ag_gate = (out / ".agents/skills/gate-chain/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`## Disagreements`. Keep weaker", ag_gate)


if __name__ == "__main__":
    unittest.main()
