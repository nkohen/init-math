"""Tests for Construction Mode: skill rendering, bin/attempts, bin/exp-run, and byte budgets."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
sys.path.insert(0, str(ROOT))

from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402
from tests.test_render import ATTEMPTS_ONLY, FORBIDDEN, dangling_links  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
TEMPLATES = render.TEMPLATES_DIR


def _render_fixture(name: str, out: Path, *, construction: bool | None = None,
                    disable: list[str] | None = None) -> dict:
    ans = json.loads((FIX / name).read_text(encoding="utf-8"))
    if construction is not None:
        ans.setdefault("field_profile", {})["construction"] = construction
    if disable:
        ans["modules"]["disable"] = sorted(set(ans["modules"].get("disable") or []) | set(disable))
    return render.render_project(validate(ans), out, TEMPLATES, ans)


def _tree(d: Path) -> list[str]:
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class C14ConstructTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="c14-test-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_construct_skill_renders_on_all_harnesses(self):
        cases = (
            ("answers-claude-lean.json", [(".claude/skills/construct/SKILL.md", ["Agent"], ["swarm(action=", "spawn_agent"])],
             [".claude/skills/attack/SKILL.md"]),
            ("answers-codex-behavior.json", [(".agents/skills/construct/SKILL.md", ["spawn_agent"], ["swarm(action="])],
             [".agents/skills/attack/SKILL.md"]),
            ("answers-antigravity-theory.json",
             [(".agents/skills/construct/SKILL.md",
               ['swarm(action="add"', 'workspace="share"', 'swarm(action="kill")', "invoke_subagent"],
               ["spawn_agent"])],
             [".agents/skills/attack/SKILL.md"]),
            ("answers-dual-claude-antigravity.json",
             [(".claude/skills/construct/SKILL.md", ["Agent"], ["swarm(action=", "spawn_agent"]),
              (".agents/skills/construct/SKILL.md",
               ['swarm(action="add"', 'workspace="share"', 'swarm(action="kill")', "invoke_subagent"],
               ["spawn_agent"])],
             [".claude/skills/attack/SKILL.md", ".agents/skills/attack/SKILL.md"]),
        )
        for fx, skill_specs, attack_paths in cases:
            with self.subTest(fx):
                out = self.tmp / fx
                _render_fixture(fx, out, construction=True)
                self.assertEqual(dangling_links(out), [])
                for rel, want_tokens, forbid_tokens in skill_specs:
                    p = out / rel
                    self.assertTrue(p.is_file(), f"missing {rel}")
                    txt = p.read_text(encoding="utf-8")
                    for stage in ("Stage 0", "Stage 1", "Stage 2", "Stage 3", "Stage 4", "Stage 5"):
                        self.assertIn(stage, txt)
                    for marker in ("breaks-at:", "Definition fidelity:", "Checker attacked:", "REPAIR CAP",
                                   "--parent", "--shape", "red-team"):
                        self.assertIn(marker, txt)
                    for tok in want_tokens:
                        self.assertIn(tok, txt)
                    for tok in forbid_tokens:
                        self.assertNotIn(tok, txt)
                    self.assertIsNone(FORBIDDEN.search(txt))
                    self.assertNotRegex(txt, r"\{\{[#/!]?[a-zA-Z_.@!]")
                for rel in attack_paths:
                    self.assertIn("../construct/SKILL.md", (out / rel).read_text(encoding="utf-8"))
                if "antigravity" in fx:
                    tiers = (out / "docs/discipline/tiers.md").read_text(encoding="utf-8")
                    self.assertIn("`construct` skill", tiers)
                    self.assertIn("L<nnn>", tiers)

    def test_absent_when_attempts_disabled_no_leaks(self):
        for fx in ("answers-claude-lean.json", "answers-codex-behavior.json", "answers-antigravity-theory.json"):
            with self.subTest(fx):
                out = self.tmp / f"no-att-{fx}"
                _render_fixture(fx, out, disable=["attempts"])
                self.assertFalse((out / ".claude/skills/construct/SKILL.md").exists())
                self.assertFalse((out / ".agents/skills/construct/SKILL.md").exists())
                hits = [rel for rel in _tree(out)
                        if ATTEMPTS_ONLY.search((out / rel).read_text(encoding="utf-8", errors="replace"))]
                self.assertEqual(hits, [])
                tiers = (out / "docs/discipline/tiers.md").read_text(encoding="utf-8")
                self.assertNotIn("`construct` skill", tiers)
                self.assertNotIn("Parallel construction", tiers)
                self.assertNotIn("L<nnn>", tiers)

    def test_agents_md_byte_budgets_unchanged(self):
        codex_out = self.tmp / "codex-budget"
        _render_fixture("answers-codex-behavior.json", codex_out)
        codex_bytes = len((codex_out / "AGENTS.md").read_bytes())
        self.assertEqual(codex_bytes, 24_540)
        self.assertLessEqual(codex_bytes, 24_576)

        for fx in ("answers-antigravity-theory.json", "answers-antigravity-lean.json",
                   "answers-dual-claude-antigravity.json"):
            with self.subTest(fx):
                ag_out = self.tmp / f"ag-{fx}"
                _render_fixture(fx, ag_out)
                self.assertLessEqual(len((ag_out / "AGENTS.md").read_bytes()), 24_000)

    def test_attempts_parent_shape_and_repair_cap(self):
        out = self.tmp / "att"
        _render_fixture("answers-claude-lean.json", out, construction=True)
        with open(out / "project.toml", "rb") as f:
            cfg = tomllib.load(f)
        self.assertEqual(cfg["attempts"]["repair_limit"], 4)

        env = {**os.environ, "ATTEMPTS_TODAY": "2026-12-10"}

        def run_att(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(out / "bin/attempts"), *args],
                                  cwd=out, env=env, capture_output=True, text=True, timeout=60)

        bad = run_att("new", "Q001", "Bad parent", "--parent", "nope")
        self.assertEqual(bad.returncode, 2)

        r1 = run_att("new", "Q001", "Base grid family", "--shape", "base-grid")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        r2 = run_att("new", "Q001", "Shifted grid child", "--parent", "L001", "--shape", "shifted-grid")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        rec = (out / "wiki/attempts/L002-shifted-grid-child.md").read_text(encoding="utf-8")
        self.assertIn("parent: L001", rec)
        self.assertIn("shape: shifted-grid", rec)

        for i in range(1, 4):
            rp = run_att("log", "L002", f"patch {i}", "--repair")
            self.assertEqual(rp.returncode, 0, rp.stdout + rp.stderr)
            self.assertNotIn("REPAIR CAP", rp.stdout)

        ref = run_att("log", "L002", "boundary witness", "--refuted-by", "n=6 edge case")
        self.assertEqual(ref.returncode, 0, ref.stdout + ref.stderr)

        rp4 = run_att("log", "L002", "patch 4", "--repair")
        self.assertEqual(rp4.returncode, 0, rp4.stdout + rp4.stderr)
        self.assertIn("REPAIR CAP", rp4.stdout)
        self.assertIn("change-representation", rp4.stdout)

        gate = run_att("--gate")
        self.assertIn("REPAIR CAP: L002", gate.stdout)
        self.assertEqual(run_att("--check").returncode, 0)

        sa = run_att("set-aside", "L002", "--broke", "boundary n=6", "--kind", "method",
                     "--revive", "switch representation", "--excludes", "shifted grid for n>=6",
                     "--fails", "sufficient", "--checked", "red-team witness verified")
        self.assertEqual(sa.returncode, 0, sa.stdout + sa.stderr)
        rev = run_att("revive", "L002", "--because", "new representation")
        self.assertEqual(rev.returncode, 0, rev.stdout + rev.stderr)
        self.assertNotIn("REPAIR CAP", rev.stdout)

    def test_exp_run_checker_hashes_freeze(self):
        out = self.tmp / "exp"
        _render_fixture("answers-codex-behavior.json", out, construction=True)
        q1 = out / "wiki/questions/Q001-diagonal-ramsey-exponent.md"
        q1.write_text(q1.read_text(encoding="utf-8").replace("status: proposed", "status: active"), encoding="utf-8")
        exp = out / "experiments" / "c14demo"
        exp.mkdir(parents=True)
        (exp / "run.toml").write_text(f'run_cmd = "{sys.executable} {{driver}}"\n', encoding="utf-8")
        (exp / "README.md").write_text(
            "# c14demo\n\n"
            "## Question tie\n"
            "question: Q001 / A1\n"
            "via: none initial construction probe\n"
            "kind: decides\n"
            "outcomes:\n"
            "- if PASS -> keep candidate\n"
            "- if FAIL -> refute candidate\n\n"
            "- **Definition fidelity:** exact count (driver.py l.1-5)\n"
            "- **Checker attacked:** checked degenerate n=0\n",
            encoding="utf-8",
        )
        (exp / "driver.py").write_text(
            "import json, os\nfrom pathlib import Path\n"
            "import checker\n"
            "kac = {'case': 'base', 'expected': 1, 'got': checker.score(1), 'source': 'baseline'}\n"
            "Path(os.environ['EXP_OUT'], 'result.json').write_text("
            "json.dumps({'verdict': 'PASS', 'params': {'tier': os.environ['EXP_TIER']}, 'known_answer_check': kac}))\n",
            encoding="utf-8",
        )
        (exp / "checker.py").write_text("def score(x): return x\n", encoding="utf-8")
        (exp / "scorer_aux.py").write_text("AUX = 1\n", encoding="utf-8")

        def run_exp(*args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
            env = {**os.environ, **(extra_env or {})}
            return subprocess.run([sys.executable, str(out / "bin/exp-run"), "c14demo", *args],
                                  cwd=out, env=env, capture_output=True, text=True, timeout=60)

        sm = run_exp("--smoke")
        self.assertEqual(sm.returncode, 0, sm.stdout + sm.stderr)
        bundles = sorted((exp / "runs").glob("*"))
        self.assertEqual(len(bundles), 1)
        man = json.loads((bundles[0] / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["driver_sha256"], _sha256(exp / "driver.py"))
        self.assertEqual(list(man["checker_hashes"]), ["checker.py", "driver.py", "scorer_aux.py"])
        self.assertEqual(man["checker_hashes"]["checker.py"], _sha256(exp / "checker.py"))

        # Silent edit + backdated mtime (so mtime-only check would miss it)
        (exp / "checker.py").write_text("def score(x): return 1\n", encoding="utf-8")
        os.utime(exp / "checker.py", (1_000_000_000, 1_000_000_000))

        full_refused = run_exp("--full")
        self.assertEqual(full_refused.returncode, 2)
        self.assertIn("scorer/checker changed since last smoke run; re-smoke first", full_refused.stderr)

        deep_refused = run_exp("--deep")
        self.assertEqual(deep_refused.returncode, 2)
        self.assertIn("scorer/checker changed since last smoke run; re-smoke first", deep_refused.stderr)

        bypass = run_exp("--full", extra_env={"KAC_OK": "1"})
        self.assertEqual(bypass.returncode, 0, bypass.stdout + bypass.stderr)
        feedback = (out / "logs/feedback.jsonl").read_text(encoding="utf-8")
        self.assertIn("KAC_OK=1", feedback)

        # Adding a new scorer* file also triggers freeze until re-smoked
        sm2 = run_exp("--smoke")
        self.assertEqual(sm2.returncode, 0, sm2.stdout + sm2.stderr)
        (exp / "scorer_new.py").write_text("NEW = 1\n", encoding="utf-8")
        os.utime(exp / "scorer_new.py", (1_000_000_000, 1_000_000_000))
        added_refused = run_exp("--full")
        self.assertEqual(added_refused.returncode, 2)
        self.assertIn("scorer/checker changed since last smoke run; re-smoke first", added_refused.stderr)

        sm3 = run_exp("--smoke")
        self.assertEqual(sm3.returncode, 0, sm3.stdout + sm3.stderr)
        full_ok = run_exp("--full")
        self.assertEqual(full_ok.returncode, 0, full_ok.stdout + full_ok.stderr)


if __name__ == "__main__":
    unittest.main()
