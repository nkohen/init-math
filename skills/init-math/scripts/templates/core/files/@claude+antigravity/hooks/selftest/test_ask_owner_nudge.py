"""Selftest for hooks/ask-owner-nudge.py, through its real entry point."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "ask-owner-nudge.py"
FULL = "the sweep stops at n = 50, the table in work/x/table.md stays as it is, and C002 keeps its status"


def run(root, payload=None, raw=None, **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "ASK_CONTEXT_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


def ask(question="Hold the larger sweep for now?", descs=(FULL, FULL), labels=None, event="PreToolUse"):
    labels = labels or [f"choice {i}" for i in range(len(descs))]
    opts = [{"label": lab, "description": d} for lab, d in zip(labels, descs)]
    return {"hook_event_name": event, "tool_name": "AskUserQuestion",
            "tool_input": {"questions": [{"question": question, "header": "Sweep",
                                          "multiSelect": False, "options": opts}]}}


class AskOwner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_allow_full_options(self):
        self.assertEqual(run(self.root, ask()).returncode, 0)

    def _run_antigravity(self, options):
        payload = {"hookEventName": "PreToolUse", "conversationId": "ag1", "cwd": self.root,
                   "toolCall": {"name": "ask_question", "args": {"questions": [
                       {"question": "Proceed?", "options": options}]}}}
        env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "ASK_CONTEXT_OK")}
        env["CLAUDE_PROJECT_DIR"] = self.root
        if not (HOOK.parent / "_payload.py").is_file():
            core_hooks = HOOK.parents[2] / "hooks"
            if (core_hooks / "_payload.py").is_file():
                env["PYTHONPATH"] = str(core_hooks) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return subprocess.run([sys.executable, str(HOOK), "--harness", "antigravity"],
                              input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)

    def test_allow_antigravity_full_plain_string_options(self):
        r = self._run_antigravity([FULL, "keep the sweep running to n = 100 and update the table in work/x/table.md"])
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_trigger_antigravity_terse_option_then_reissue_proceeds(self):
        opts = ["Yes, proceed now", "No, pause here"]
        r = self._run_antigravity(opts)
        self.assertEqual(r.returncode, 0)
        body = json.loads(r.stdout)
        self.assertEqual(body["decision"], "deny")
        self.assertIn("is only 3 words", body["reason"])
        r2 = self._run_antigravity(opts)
        self.assertEqual((r2.returncode, r2.stdout), (0, ""))

    def test_allow_labels_defined_in_text_or_options(self):
        self.assertEqual(run(self.root, ask("A: hold the sweep; B: run it. A or B?")).returncode, 0)
        self.assertEqual(run(self.root, ask("A or B?", labels=["A: hold", "B: run"])).returncode, 0)

    def test_trigger_thin_option_then_reissue_proceeds(self):
        p = ask(descs=(FULL, "run it"))
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("2-word description", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_trigger_undefined_label(self):
        r = run(self.root, ask("Should we go with option B?"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("label B", r.stderr)

    def test_quiet_window_after_a_question_reached_the_owner(self):
        self.assertEqual(run(self.root, ask(event="PostToolUse")).returncode, 0)
        self.assertTrue((Path(self.root) / "logs/state/owner-asked.last").exists())
        self.assertEqual(run(self.root, ask(descs=(FULL, "run it"))).returncode, 0)

    def test_bypass(self):
        self.assertEqual(run(self.root, ask(descs=("x", "y")), ASK_CONTEXT_OK="1").returncode, 0)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="[1, 2")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
