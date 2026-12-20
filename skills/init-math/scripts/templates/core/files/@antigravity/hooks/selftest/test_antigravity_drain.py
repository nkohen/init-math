import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "antigravity-drain.py"
spec = importlib.util.spec_from_file_location("antigravity_drain", HOOK)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class AntigravityDrainTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "logs" / "state" / "pending").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, payload: dict) -> tuple[int, str]:
        r = subprocess.run(
            [sys.executable, str(HOOK), "--harness", "antigravity"],
            input=json.dumps(payload), capture_output=True, text=True,
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)},
        )
        return r.returncode, r.stdout.strip()

    def test_empty_returns_braces(self):
        rc, out = self._run({"hookEventName": "PreInvocation", "conversationId": "c1", "invocationNum": 0})
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {})

    def test_drains_once_and_injects(self):
        p = self.root / "logs" / "state" / "pending" / "c1.jsonl"
        p.write_text(json.dumps({"hook": "delegation-nudge", "message": "delegate long drafts"}) + "\n")
        rc, out = self._run({"hookEventName": "PreInvocation", "conversationId": "c1", "invocationNum": 1})
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertIn("[delegation-nudge] delegate long drafts", data["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertFalse(p.exists())
        rc2, out2 = self._run({"hookEventName": "PreInvocation", "conversationId": "c1", "invocationNum": 2})
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(out2), {})


if __name__ == "__main__":
    unittest.main()
