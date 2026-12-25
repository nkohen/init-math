"""Selftest for hooks/worker-model-guard.py, through its real entry point."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

HOOK = Path(__file__).resolve().parent.parent / "worker-model-guard.py"

DEFAULT_TOML = """[tiers]
strong = "opus"
worker = "sonnet"
worker_agents = ["exp-worker", "fix-worker", "lean-worker", "lit-search", "worker"]

[tiers.claude]
strong = "opus"
worker = "sonnet"

[tiers.antigravity]
strong = "inherit"
worker = "flash"
"""


def run(root: str, payload: dict | None = None, raw: str | None = None, harness: str = "claude", **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "WORKER_MODEL_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if not (HOOK.parent / "_payload.py").is_file():
        core_hooks = HOOK.parents[5] / "core" / "files" / "hooks"
        base_hooks = HOOK.parents[6] / "base" / "templates" / "core" / "files" / "hooks"
        extra = [str(p) for p in (core_hooks, base_hooks) if p.is_dir()]
        if extra:
            env["PYTHONPATH"] = os.pathsep.join(extra) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run(
        [sys.executable, str(HOOK), "--harness", harness],
        input=data,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def claude_spawn(prompt: str, agent: str = "worker", model: str | None = None, session_id: str = "") -> dict:
    ti: dict = {"subagent_type": agent, "prompt": prompt}
    if model is not None:
        ti["model"] = model
    out: dict = {"hook_event_name": "PreToolUse", "tool_name": "Agent", "tool_input": ti}
    if session_id:
        out["session_id"] = session_id
    return out


def ag_swarm_add(name: str, brief: str, model: str | None = None, session_id: str = "ag-1") -> dict:
    args: dict = {"action": "add", "name": name, "brief": brief}
    if model is not None:
        args["model"] = model
    return {
        "hookEventName": "PreToolUse",
        "conversationId": session_id,
        "toolCall": {"name": "swarm", "id": "tc-1", "args": args},
    }


def ag_invoke(type_name: str, prompt: str, session_id: str = "ag-1") -> dict:
    return {
        "hookEventName": "PreToolUse",
        "conversationId": session_id,
        "toolCall": {"name": "invoke_subagent", "id": "tc-2", "args": {"TypeName": type_name, "Prompt": prompt}},
    }


class WorkerModelGuardSelftest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        (Path(self.root) / "project.toml").write_text(DEFAULT_TOML, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_named_worker_allows_default_or_configured_worker_model(self):
        for model in (None, "", "sonnet"):
            with self.subTest(model=model):
                r = run(self.root, claude_spawn("Prove lemma 1.", "worker", model))
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_named_worker_blocks_strong_and_nonworker_models(self):
        for agent in ("worker", "fix-worker", "lean-worker"):
            for model in ("opus", "pro", "astra", "fable", "neon", "inherit", "gpt-5-custom"):
                with self.subTest(agent=agent, model=model):
                    r = run(self.root, claude_spawn("Prove lemma 1.", agent, model))
                    self.assertEqual(r.returncode, 2)
                    self.assertIn("strong-override:", r.stderr)
        # Model stronger than configured worker="haiku" is also blocked even if not in STRONG_TOKENS.
        (Path(self.root) / "project.toml").write_text(
            '[tiers]\nstrong = "opus"\nworker = "haiku"\nworker_agents = ["worker"]\n',
            encoding="utf-8",
        )
        r = run(self.root, claude_spawn("Prove lemma 1.", "worker", "sonnet"))
        self.assertEqual(r.returncode, 2)

    def test_named_worker_strong_override_allows_and_logs(self):
        brief = "Prove lemma 1.\nstrong-override: subtle case split requires frontier check"
        r = run(self.root, claude_spawn(brief, "worker", "opus", session_id="s-ovr"))
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [json.loads(line) for line in (Path(self.root) / "logs/feedback.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["category"], "worker-model-override")
        self.assertEqual(rows[0]["via"], "brief")
        self.assertEqual(rows[0]["requested_model"], "opus")

    def test_named_worker_short_override_still_blocks(self):
        r = run(self.root, claude_spawn("strong-override: short\nDo work.", "worker", "opus"))
        self.assertEqual(r.returncode, 2)

    def test_named_worker_env_bypass_allows_and_logs(self):
        r = run(self.root, claude_spawn("Do work.", "worker", "opus"), WORKER_MODEL_OK="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [json.loads(line) for line in (Path(self.root) / "logs/feedback.jsonl").read_text().splitlines()]
        self.assertEqual(rows[0]["category"], "worker-model-override")
        self.assertEqual(rows[0]["via"], "env")

    def test_antigravity_swarm_blocks_strong_and_allows_flash_or_override(self):
        r = run(self.root, ag_swarm_add("worker-1", "Prove lemma 1.", model="pro"), harness="antigravity")
        self.assertEqual(r.returncode, 0)
        dec = json.loads(r.stdout)
        self.assertEqual(dec["decision"], "deny")
        self.assertIn("strong-override:", dec["reason"])

        r_ok = run(self.root, ag_swarm_add("worker-2", "Prove lemma 2.", model="flash"), harness="antigravity")
        self.assertEqual(r_ok.returncode, 0)
        self.assertEqual(r_ok.stdout.strip(), "")

        r_ovr = run(
            self.root,
            ag_swarm_add("worker-3", "Prove lemma 3.\nstrong-override: cross-check boundary case", model="inherit"),
            harness="antigravity",
        )
        self.assertEqual(r_ovr.returncode, 0)
        self.assertEqual(r_ovr.stdout.strip(), "")
        rows = [json.loads(line) for line in (Path(self.root) / "logs/feedback.jsonl").read_text().splitlines()]
        self.assertEqual(rows[0]["category"], "worker-model-override")
        self.assertEqual(rows[0]["harness"], "antigravity")

    def test_generic_nudges_once_and_allows_exemptions(self):
        for agent in ("", "general-purpose", "general", "default"):
            with self.subTest(agent=agent):
                p = claude_spawn("Inspect the module layout.", agent=agent)
                r1 = run(self.root, p)
                self.assertEqual(r1.returncode, 2)
                self.assertIn("strong-agent-reason:", r1.stderr)
                r2 = run(self.root, p)
                self.assertEqual(r2.returncode, 0, r2.stderr)

        # Explicit worker model on generic agent is allowed without nudge.
        self.assertEqual(run(self.root, claude_spawn("Run check.", "general-purpose", model="sonnet")).returncode, 0)

        # strong-agent-reason (>= 8 chars) allows without nudge.
        r_reason = run(
            self.root,
            claude_spawn("Coordinate cross-file refactor.\nstrong-agent-reason: spans three coupled theorems", "general-purpose"),
        )
        self.assertEqual(r_reason.returncode, 0, r_reason.stderr)

        # Rule 9 adjudicator briefs are exempt.
        for marker in ("Act as adjudicator for the tie.", "Resolve the standing disagreement.", "Under RULE 9, decide:"):
            with self.subTest(marker=marker):
                self.assertEqual(run(self.root, claude_spawn(marker, "general-purpose")).returncode, 0)

        # Antigravity invoke_subagent general-purpose nudges once with JSON deny.
        ag_p = ag_invoke("general-purpose", "Do a broad check.")
        r_ag = run(self.root, ag_p, harness="antigravity")
        self.assertEqual(r_ag.returncode, 0)
        self.assertEqual(json.loads(r_ag.stdout)["decision"], "deny")
        r_ag2 = run(self.root, ag_p, harness="antigravity")
        self.assertEqual(r_ag2.returncode, 0)
        self.assertEqual(r_ag2.stdout.strip(), "")

    def test_reviewer_and_non_spawn_allowed(self):
        self.assertEqual(run(self.root, claude_spawn("Audit claim.", "proof-referee", model="opus")).returncode, 0)
        r_status = run(
            self.root,
            {"hookEventName": "PreToolUse", "conversationId": "ag-1", "toolCall": {"name": "swarm", "args": {"action": "status"}}},
            harness="antigravity",
        )
        self.assertEqual(r_status.returncode, 0)
        self.assertEqual(r_status.stdout.strip(), "")

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())

    def test_blocked_spawn_closes_live_dispatch(self):
        payload = claude_spawn("Prove lemma 1.", "worker", "opus", session_id="s-blk")
        payload["tool_use_id"] = "toolu_blocked_1"
        r = run(self.root, payload)
        self.assertEqual(r.returncode, 2)
        rows = [json.loads(line) for line in (Path(self.root) / "logs/state/dispatches-live.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ev"], "returned")
        self.assertEqual(rows[0]["id"], "toolu_blocked_1")
        self.assertTrue(rows[0]["blocked"])


if __name__ == "__main__":
    unittest.main()
