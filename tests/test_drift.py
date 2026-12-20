"""Drift checks: facts the documentation and the templates restate must agree with the place
they come from (the module manifests, the agent templates, the scripts' own vocabularies).

A lesson from projects that keep rules in prose: stale documentation is the commonest
failure, a reviewer rarely notices it, and every invariant that can be checked mechanically
should be. When one of these fails, fix whichever side is wrong; when a new module or
reviewer is added, the failure says which document to update.
"""
from __future__ import annotations

import ast
import re
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "skills/init-math/scripts/templates"
MODULES_DOC = ROOT / "docs/MODULES.md"

NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}

# The "At a glance" table's anchors in docs/MODULES.md, one per module. A new module fails
# test_glance_rows until it has a row here and in the table.
GLANCE = {
    "research-questions": "questions", "conjecture-ledger": "conjectures",
    "known-results": "known_results", "literature-wiki": "literature", "review-gates": "gates",
    "reader-reviewers": "readers", "mechanical-scans": "scans", "commit-gate": "commit_gate",
    "firsthand-checks": "firsthand", "experiments": "experiments",
    "computed-results-cache": "cache", "lean": "lean", "long-runs": "launch",
    "model-tiers-and-workers": "tiers", "when-to-stop": "stopping",
    "lines-of-attack": "attempts", "safety-guard": "guard", "reflection-loop": "reflect",
    "session-retrospective": "retro", "program-review": "program_review",
    "usage-statistics": "usage",
}
# Reviewers a hook's reviewer set leaves out on purpose.
NOT_IN_HOOK_SETS = {"severity-check": "Claude only; dispatched by the gate chain after a "
                                      "referee fail, never briefed with a literature question",
                    # the writing pipeline's writers (readers module): strong-tier, not reviewers
                    "digester": "writes a proof map; no verdict",
                    "writer": "writes reader prose; no verdict",
                    "simplifier": "rewrites reader prose; no verdict"}


def modules() -> dict[str, dict]:
    out = {}
    for d in sorted((TEMPLATES / "modules").iterdir()):
        if (d / "module.toml").exists():
            with open(d / "module.toml", "rb") as f:
                m = tomllib.load(f)
            if m.get("status") != "deferred":
                out[m["id"]] = {**m, "dir": d}
    return out


def agents() -> dict[str, dict]:
    """name -> {module, tier} for every agent template."""
    out = {}
    for f in sorted((TEMPLATES / "modules").glob("*/agents/*.md.tmpl")):
        text = f.read_text(encoding="utf-8")
        name = re.search(r"^name:\s*(\S+)", text, re.M).group(1)
        tier = re.search(r"^tier:\s*(\S+)", text, re.M).group(1)
        out[name] = {"module": re.sub(r"^\d+-", "", f.parent.parent.name), "tier": tier}
    return out


def section(text: str, heading: str) -> str:
    m = re.search(rf"^(#+) {re.escape(heading)}\s*$", text, re.M)
    assert m, f"no heading '{heading}'"
    rest = text[m.end():]
    end = re.search(rf"^#{{1,{len(m.group(1))}}} ", rest, re.M)
    return rest[:end.start()] if end else rest


def py_tuple(path: Path, name: str) -> tuple:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise AssertionError(f"{name} not found in {path}")


def comment_list(path: Path, key: str = "status") -> list[str]:
    """The `# a | b | c` comment after a frontmatter key."""
    m = re.search(rf"^{key}:[^#\n]*#\s*(.+)$", path.read_text(encoding="utf-8"), re.M)
    assert m, f"no `{key}: … # a | b` line in {path}"
    return [w.strip() for w in m.group(1).split("|")]


def table_first_column(text: str, header: str) -> list[str]:
    """Backticked words in the first column of the table whose header row starts `header`."""
    lines = text.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(header))
    out = []
    for l in lines[start + 2:]:
        if not l.startswith("|"):
            break
        out += re.findall(r"`([^`]+)`", l.split("|")[1])
    return out


class ModulesDocDrift(unittest.TestCase):
    """docs/MODULES.md against the module manifests."""

    @classmethod
    def setUpClass(cls):
        cls.doc = MODULES_DOC.read_text(encoding="utf-8")
        cls.mods = modules()

    def test_module_count(self):
        m = re.search(r"\*\*Modules\*\*, (\w+) of them", self.doc)
        self.assertTrue(m, "MODULES.md no longer says how many modules there are")
        n = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS[m.group(1).lower()]
        self.assertEqual(n, len(self.mods))

    def test_core_modules_named(self):
        m = re.search(r"leave a module out\*\*, except (\w+): ([^.]+)\.", self.doc)
        self.assertTrue(m, "MODULES.md no longer names the modules that cannot be left out")
        core = sorted(v["title"].lower() for v in self.mods.values() if v.get("core"))
        self.assertEqual(NUMBER_WORDS[m.group(1).lower()], len(core))
        named = re.split(r",\s*|\s+and\s+", m.group(2))
        self.assertEqual(sorted(re.sub(r"^the\s+", "", x.strip().lower()) for x in named), core)

    def glance(self) -> dict[str, str]:
        rows = {}
        for line in section(self.doc, "At a glance").splitlines():
            m = re.match(r"\| \[[^\]]+\]\(#([a-z0-9-]+)\) \|[^|]*\| ([^|]+) \|", line)
            if m and m.group(1) != "the-core":
                rows[m.group(1)] = m.group(2).strip()
        return rows

    def test_glance_rows(self):
        rows = self.glance()
        self.assertEqual(sorted(rows), sorted(GLANCE), "the table's rows vs GLANCE in this test")
        self.assertEqual(sorted(GLANCE.values()), sorted(self.mods), "GLANCE vs the modules")
        headings = {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-")
                    for h in re.findall(r"^### (.+)$", self.doc, re.M)}
        self.assertEqual(set(rows) - headings, set(), "a row links to no section")

    def test_glance_when_on(self):
        for anchor, when in self.glance().items():
            m = self.mods[GLANCE[anchor]]
            with self.subTest(anchor):
                self.assertEqual(when == "always", bool(m.get("core")), when)
                needs = re.search(r"needs ([a-z_ ]+)", when)
                said = sorted(re.split(r"\s+and\s+|,\s*", needs.group(1).strip())) if needs else []
                self.assertEqual(said, sorted(m.get("depends", [])), when)
                lean = bool(m.get("requires", {}).get("proof_assistant"))
                self.assertEqual("with Lean" in when, lean, when)
                if not lean:  # "only with Lean" implies off in theory-only
                    self.assertEqual("theory-only" in when, "theory-only" in m.get("off_in_presets", []), when)

    def test_theory_only_list(self):
        m = re.search(r"preset, which switches off ([^.]+)\.", self.doc)
        self.assertTrue(m, "MODULES.md no longer lists what theory-only switches off")
        said = [x for x in re.split(r",\s*|\s+and\s+", m.group(1)) if x.strip()]
        off = [k for k, v in self.mods.items() if "theory-only" in v.get("off_in_presets", [])]
        self.assertEqual(len(said), len(off), (said, off))


class ReviewerDrift(unittest.TestCase):
    """Reviewer names and counts against the agent templates."""

    @classmethod
    def setUpClass(cls):
        cls.agents = agents()
        cls.doc = MODULES_DOC.read_text(encoding="utf-8")

    def by_module(self, mid: str) -> set[str]:
        return {n for n, a in self.agents.items() if a["module"] == mid}

    def test_every_agent_in_modules_doc(self):
        for name in self.agents:
            with self.subTest(name):
                self.assertIn(f"`{name}`", self.doc)

    def test_review_sections(self):
        gates = section(self.doc, "Review gates")
        for name in self.by_module("gates"):
            self.assertIn(f"`{name}`", gates, name)
        readers = section(self.doc, "Reader reviewers")
        for name in self.by_module("readers"):
            self.assertIn(f"`{name}`", readers, name)
        m = re.match(r"\s*(\w+) more reviewers(?: and (\w+) writers)?", readers)
        self.assertTrue(m, "the Reader reviewers section no longer opens with their count")
        count = NUMBER_WORDS[m.group(1).lower()] + (NUMBER_WORDS[m.group(2).lower()] if m.group(2) else 0)
        self.assertEqual(count, len(self.by_module("readers")))

    def test_hook_reviewer_sets(self):
        reviewers = {n for n, a in self.agents.items() if a["tier"] == "strong"}
        want = reviewers - set(NOT_IN_HOOK_SETS)
        for rel in ("09-firsthand/files/hooks/lit-search-predispatch.py",
                    "09-firsthand/files/hooks/lit-search-gate.py"):
            with self.subTest(rel):
                got = set(py_set(TEMPLATES / "modules" / rel, "REVIEWERS"))
                self.assertEqual(got, want)

    def test_named_gates_exist(self):
        names = set(self.agents)
        frag = (TEMPLATES / "modules/08-commit_gate/project.fragment.toml.tmpl").read_text(encoding="utf-8")
        for line in re.findall(r"^gates = \[([^\]]*)\]", frag, re.M):
            for g in re.findall(r'"([^"]+)"', line):
                self.assertIn(g, names, f"[[gates.rules]] names {g}")
        hook = (TEMPLATES / "modules/08-commit_gate/files/.githooks/pre-commit").read_text(encoding="utf-8")
        m = re.search(r"\n(\w+) = \{\n?\s*\"claim-auditor\": \[", hook)
        self.assertTrue(m, "the commit gate's table of passing verdicts moved")
        table = py_dict(hook, m.group(1))
        self.assertEqual(set(table) - names, set(), "verdict words for an agent that does not exist")
        self.assertEqual({n for n, a in self.agents.items() if a["module"] in ("gates", "readers")}
                         - set(NOT_IN_HOOK_SETS) - set(table), set(),
                         "a gate or reader reviewer with no passing verdict in the commit gate")


def py_set(path: Path, name: str) -> set:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return set(ast.literal_eval(node.value))
    raise AssertionError(f"{name} not found in {path}")


def py_dict(source: str, name: str) -> dict:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found")


class StatusWordDrift(unittest.TestCase):
    """The status words of questions, conjectures and papers, wherever they are listed."""

    def test_question_statuses(self):
        q = TEMPLATES / "modules/01-questions"
        want = list(py_tuple(q / "files/bin/question-check", "Q_STATUSES"))
        for f in (q / "question.md.tmpl", q / "files/wiki/questions/TEMPLATE-proposed.md.tmpl"):
            self.assertEqual(comment_list(f), want, f)
        doc = (q / "files/bin/question-check").read_text(encoding="utf-8")
        self.assertIn("status not one of " + " | ".join(want), doc)

    def test_conjecture_statuses(self):
        want = list(py_tuple(TEMPLATES / "modules/01-questions/files/bin/question-check", "C_STATUSES"))
        c = TEMPLATES / "modules/02-conjectures"
        for f in (c / "conjecture.md.tmpl", c / "files/wiki/conjectures/TEMPLATE.md.tmpl"):
            self.assertEqual(comment_list(f), want, f)
        for f in (c / "files/docs/discipline/conjecture-ledger.md.tmpl",
                  c / "files/wiki/conjectures/_index.md.tmpl"):
            self.assertEqual(sorted(table_first_column(f.read_text(encoding="utf-8"), "| status | meaning")),
                             sorted(want), f)
        doc = (TEMPLATES / "modules/01-questions/files/bin/question-check").read_text(encoding="utf-8")
        listed = re.search(r"FAIL  status not one of ([^\n]*\n[^\n]*)", doc.split("Conjectures (")[1])
        self.assertEqual([w.strip() for w in listed.group(1).split("|")], want)

    def test_paper_statuses(self):
        doctor = TEMPLATES / "core/files/bin/doctor"
        want = list(py_tuple(doctor, "WRITEUP_STATUSES"))
        self.assertEqual(comment_list(TEMPLATES / "core/files/writeups/TEMPLATE/README.md.tmpl"), want)
        m = re.search(r"^status: \S+\s+# (.+)$", (TEMPLATES / "core/files/bin/build-paper").read_text(), re.M)
        self.assertEqual([w.strip() for w in m.group(1).split("|")], want)
        said = re.search(r"`status:` is ([\w ,]+?)(?:;|\n)", doctor.read_text(encoding="utf-8"))
        self.assertEqual(re.split(r",\s*|\s+or\s+", said.group(1).strip()), want)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    unittest.main()
