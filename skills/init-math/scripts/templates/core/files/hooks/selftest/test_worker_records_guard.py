"""Selftest for hooks/worker-records-guard.py, through its real entry point."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "worker-records-guard.py"


def run(root, payload=None, raw=None, harness="claude", **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "WORKER_RECORDS_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


class WorkerRecordsGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        r = Path(self.root)
        # the ledger's dir and commands are the project's own (here invented names)
        (r / "project.toml").write_text(
            '[project]\nowner = "Ada"\n[tiers]\nworker_agents = ["worker", "exp-worker", "my-helper"]\n'
            'worker_refused_commands = ["bin/gate-stamp", "bin/ledger log", "bin/ledger new"]\n'
            '[attempts]\ndir = "wiki/ledger"\n')
        for d in ("wiki/questions", "wiki/conjectures", "wiki/ledger", ".gates", "work/x"):
            (r / d).mkdir(parents=True)
        self.c = r / "wiki/conjectures/C004-perfect.md"
        self.c.write_text("---\nid: C004\nstatus: testing\n---\n# C004: every cubic graph matches\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, content="x\n", agent="worker", agent_id="a1"):
        """A Write payload shaped like the one captured inside a Claude subagent (2026-11-25)."""
        p = {"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": "s1",
             "cwd": self.root, "tool_input": {"file_path": str(Path(self.root) / rel), "content": content}}
        if agent:
            p.update(agent_type=agent, agent_id=agent_id)
        return p

    def edit(self, old, new, agent="worker"):
        return {"hook_event_name": "PreToolUse", "tool_name": "Edit", "session_id": "s1",
                "agent_type": agent, "agent_id": "a1",
                "tool_input": {"file_path": str(self.c), "old_string": old, "new_string": new}}

    def shell(self, cmd, agent="worker", agent_id="a1"):
        return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "s1",
                "agent_type": agent, "agent_id": agent_id, "tool_input": {"command": cmd}}

    def test_trigger_records_then_reissue_proceeds(self):
        for rel in ("wiki/ledger/A003-route.md", "wiki/questions/Q002-matchings.md",
                    ".gates/stamps.jsonl"):
            with self.subTest(rel):
                r = run(self.root, self.write(rel))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("worker-records-guard", r.stderr)
                self.assertIn("coordinator", r.stderr)
                self.assertEqual(run(self.root, self.write(rel)).returncode, 0)

    def test_trigger_conjecture_status_and_lever_lines(self):
        for new in ("status: supported", "@priority: high", "approved-by: 2026-01-02 \"go\""):
            with self.subTest(new):
                r = run(self.root, self.edit("status: testing", new))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("C004", r.stderr)

    def test_trigger_record_scripts(self):
        for k, cmd in enumerate(("bin/gate-stamp proof-referee wiki/x.md < reply.txt",
                    "cd /p && ./bin/ledger log A003 \"broke at step 2\"",
                    "/abs/bin/ledger   new C004 \"route\"",
                    "X=1 python3 bin/gate-stamp --x y", "ls; bin/ledger new C1 \"r\"")):
            with self.subTest(cmd):
                # a fresh agent id per command: no earlier refusal lets it through
                self.assertEqual(run(self.root, self.shell(cmd, agent_id=f"w{k}")).returncode, 2)

    def test_any_worker_tier_agent_from_project_toml(self):
        self.assertEqual(run(self.root, self.write(".gates/x", agent="my-helper")).returncode, 2)

    def test_allow_coordinator_reviewers_and_other_writes(self):
        # the coordinator's own call carries no agent type
        self.assertEqual(run(self.root, self.write(".gates/x", agent="")).returncode, 0)
        # a strong-tier agent
        self.assertEqual(run(self.root, self.write("wiki/ledger/A1.md", agent="proof-referee")).returncode, 0)
        # a worker's own files, and a conjecture edit that changes no status or lever line
        self.assertEqual(run(self.root, self.write("work/x/notes.md")).returncode, 0)
        self.assertEqual(run(self.root, self.edit("every cubic", "every bridgeless cubic")).returncode, 0)
        # reading the ledger and the gate state
        for cmd in ("bin/ledger --target C004", "bin/ledger show A003", "bin/gate-state",
                    "bin/ledger logs", "bin/gate-stamped", "cat bin/gate-stamp",
                    "grep -n log bin/ledger"):
            with self.subTest(cmd):
                self.assertEqual(run(self.root, self.shell(cmd)).returncode, 0)

    def test_default_workers_without_the_key(self):
        (Path(self.root) / "project.toml").write_text('[project]\nowner = "Ada"\n')
        self.assertEqual(run(self.root, self.write(".gates/x", agent="lean-worker")).returncode, 2)
        self.assertEqual(run(self.root, self.write(".gates/y", agent="my-helper")).returncode, 0)
        # without [attempts], no ledger dir is guarded; bin/gate-stamp still is
        self.assertEqual(run(self.root, self.write("wiki/ledger/A2.md", agent="worker")).returncode, 0)
        self.assertEqual(run(self.root, self.shell("bin/gate-stamp x", agent="worker")).returncode, 2)

    def test_codex_patch_from_a_subagent(self):
        patch = "*** Begin Patch\n*** Add File: wiki/ledger/A009-x.md\n+hello\n*** End Patch"
        p = {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "session_id": "s2",
             "cwd": self.root, "agent_type": "worker", "agent_id": "c1", "tool_input": {"command": patch}}
        self.assertEqual(run(self.root, p, harness="codex").returncode, 2)

    def test_bypass_is_logged(self):
        r = run(self.root, self.write(".gates/x"), WORKER_RECORDS_OK="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (Path(self.root) / "logs/feedback.jsonl").read_text()
        self.assertIn("WORKER_RECORDS_OK", log)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())

    def test_own_error_fails_open_loudly(self):
        # the hook's own code breaks (a [tiers] that is not a table): the write goes through
        (Path(self.root) / "project.toml").write_text('tiers = 3\n')
        r = run(self.root, self.write(".gates/x"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertIn("worker-records-guard", (Path(self.root) / "logs/state/hook-errors.log").read_text())


if __name__ == "__main__":
    unittest.main()
