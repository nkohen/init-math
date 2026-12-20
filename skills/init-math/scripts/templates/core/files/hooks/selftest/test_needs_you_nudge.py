"""Selftest for hooks/needs-you-nudge.py, through its real entry point."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "needs-you-nudge.py"

GOOD = ("The target did not close; it rests on H.\n\n## Needs you\n\n"
        "1. **Hold the larger sweep for now (recommended).** Why yours: it is a scope call. "
        "A yes keeps the table at n <= 50; a no starts the n <= 200 run (about an hour).\n")


def run(root, payload=None, raw=None, harness="claude", **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "NEEDS_YOU_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


def stop(final, **extra):
    return {"hook_event_name": "Stop", "stop_hook_active": False,
            "last_assistant_message": final, **extra}


def transcript(root, final):
    lines = [
        {"type": "user", "message": {"role": "user", "content": "Run the table."}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": final}]}},
    ]
    p = Path(root) / "t.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    return str(p)


class NeedsYou(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_allow_plain_report(self):
        self.assertEqual(run(self.root, stop("The table is in work/t/table.md; 17 of 50 are odd.")).returncode, 0)

    def test_allow_good_list(self):
        self.assertEqual(run(self.root, stop("Should I go on? " + GOOD)).returncode, 0)

    def test_allow_needs_your_decision_heading(self):
        text = "Your decision is needed.\n\n**Needs your decision**\n1. Keep C002 at weakly-supported (recommended).\n"
        self.assertEqual(run(self.root, stop(text)).returncode, 0)

    def test_trigger_ask_without_list_once(self):
        p = stop("The sweep is ready. Do you want me to run the larger one?")
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Needs you", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_trigger_from_transcript(self):
        p = {"hook_event_name": "Stop", "transcript_path": transcript(self.root, "Let me know which you prefer.")}
        self.assertEqual(run(self.root, p).returncode, 2)

    def test_trigger_unnumbered_and_undefined_label(self):
        r = run(self.root, stop("## Needs you\n- go with option B\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("no numbered item", r.stderr)
        self.assertIn("label B", r.stderr)

    def test_codex_json(self):
        r = run(self.root, stop("Shall I start the run?"), harness="codex")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["decision"], "block")

    def test_antigravity_transcript_continue(self):
        t = Path(self.root) / "ag-t.jsonl"
        t.write_text("\n".join([
            json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nRun it.\n</USER_REQUEST>"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "Should I run the larger sweep?"}),
        ]) + "\n")
        r = run(self.root, {"hookEventName": "Stop", "conversationId": "ag1", "rootConversationId": "ag1",
                            "transcriptPath": str(t), "cwd": self.root}, harness="antigravity")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["decision"], "continue")

    def test_quiet_when_continuing_or_subagent_or_bypassed(self):
        self.assertEqual(run(self.root, stop("Should I?", stop_hook_active=True)).returncode, 0)
        self.assertEqual(run(self.root, stop("Should I?", agent_type="worker")).returncode, 0)
        self.assertEqual(run(self.root, stop("Should I?"), NEEDS_YOU_OK="1").returncode, 0)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="[1, 2")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
