"""Tests for hooks/worker-model-guard.py and fix-worker rendering."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))

from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402

SELFTEST = (
    ROOT
    / "skills/init-math/scripts/templates/modules/13-tiers/files/@claude+antigravity/hooks/selftest/test_worker_model_guard.py"
)
HOOK = (
    ROOT
    / "skills/init-math/scripts/templates/modules/13-tiers/files/@claude+antigravity/hooks/worker-model-guard.py"
)
FIXTURES = ROOT / "tests" / "fixtures"


def _run_hook(root: str, payload: dict, harness: str = "claude", **env_extra):
    import os

    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "WORKER_MODEL_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    core_hooks = ROOT / "skills/init-math/scripts/templates/core/files/hooks"
    env["PYTHONPATH"] = str(core_hooks) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(HOOK), "--harness", harness],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


class WorkerModelGuardTests(unittest.TestCase):
    def test_selftest_passes(self):
        r = subprocess.run(
            [sys.executable, str(SELFTEST)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_brief_file_override_and_rule9_exemption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "project.toml").write_text(
                '[tiers]\nstrong = "opus"\nworker = "sonnet"\nworker_agents = ["worker", "fix-worker"]\n',
                encoding="utf-8",
            )
            (root / "scratch").mkdir()
            (root / "scratch/fix-brief.md").write_text(
                "FILE: work/x.md\nstrong-override: verifies multi-step bound across files\n",
                encoding="utf-8",
            )
            r = _run_hook(
                tmp,
                {
                    "hook_event_name": "PreToolUse",
                    "tool_name": "Agent",
                    "tool_input": {"subagent_type": "fix-worker", "model": "opus", "prompt": "Read brief: scratch/fix-brief.md"},
                },
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            rows = [json.loads(ln) for ln in (root / "logs/feedback.jsonl").read_text().splitlines()]
            self.assertEqual(rows[0]["category"], "worker-model-override")
            self.assertEqual(rows[0]["agent_type"], "fix-worker")

            (root / "scratch/rule9-brief.md").write_text(
                "Act under Rule 9 standing disagreement protocol.\n",
                encoding="utf-8",
            )
            r2 = _run_hook(
                tmp,
                {
                    "hook_event_name": "PreToolUse",
                    "tool_name": "Agent",
                    "tool_input": {"subagent_type": "general-purpose", "prompt": "brief: scratch/rule9-brief.md"},
                },
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_rendered_registration_and_fix_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            for fx, harness in (
                ("answers-claude-lean.json", "claude"),
                ("answers-antigravity-theory.json", "antigravity"),
                ("answers-codex-theory.json", "codex"),
                ("answers-dual-claude-antigravity.json", "dual"),
            ):
                out = tpath / harness
                given = json.loads((FIXTURES / fx).read_text())
                render.render_project(validate(given), out, render.TEMPLATES_DIR, given)
                with open(out / "project.toml", "rb") as fh:
                    tiers = tomllib.load(fh)["tiers"]
                self.assertIn("fix-worker", tiers["worker_agents"])

                tiers_doc = (out / "docs/discipline/tiers.md").read_text(encoding="utf-8")
                self.assertIn("fix-worker", tiers_doc)

                if harness == "codex":
                    self.assertFalse((out / "hooks/worker-model-guard.py").exists())
                    self.assertNotIn("worker-model-guard", tiers_doc)
                    fw = (out / ".codex/agents/fix-worker.toml").read_text(encoding="utf-8")
                    self.assertIn('model_reasoning_effort = "medium"', fw)
                else:
                    self.assertTrue((out / "hooks/worker-model-guard.py").is_file())
                    self.assertTrue((out / "hooks/selftest/test_worker_model_guard.py").is_file())
                    self.assertIn("worker-model-guard", tiers_doc)

                if harness in ("claude", "dual"):
                    cfg = (out / ".claude/settings.json").read_text(encoding="utf-8")
                    self.assertIn("worker-model-guard.py", cfg)
                    fw_cl = (out / ".claude/agents/fix-worker.md").read_text(encoding="utf-8")
                    self.assertIn("effort: medium", fw_cl)
                    self.assertIn("tools: Read, Grep, Glob, Edit, Bash", fw_cl)

                if harness in ("antigravity", "dual"):
                    cfg = (out / ".agents/hooks.json").read_text(encoding="utf-8")
                    self.assertIn("worker-model-guard.py", cfg)
                    ag_fw = next((out / ".agents/plugins").glob("*-agents/agents/fix-worker.md")).read_text(encoding="utf-8")
                    self.assertIn("model: flash", ag_fw)
                    self.assertIn("tools: [read_file, edit_file, run_command, manage_task]", ag_fw)


if __name__ == "__main__":
    unittest.main()
