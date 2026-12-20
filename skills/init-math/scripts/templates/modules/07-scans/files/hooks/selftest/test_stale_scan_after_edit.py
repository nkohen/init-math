"""Selftest for hooks/stale-scan-after-edit.py: report, silent, short edit, bypass, failure."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _scans_fixture import HOOKS, Project, spawn  # noqa: E402

HOOK = "stale-scan-after-edit.py"
PRE = "stale-scan-predispatch.py"
DOC = "notes/draft.md"


def post_edit(path, old, new, tool="Edit"):
    ti = {"file_path": path, "old_string": old, "new_string": new}
    if tool == "MultiEdit":
        ti = {"file_path": path, "edits": [{"old_string": old, "new_string": new}]}
    return json.dumps({"hook_event_name": "PostToolUse", "tool_name": tool, "cwd": "/tmp",
                       "tool_input": ti, "tool_response": {"filePath": path}})


class StaleScanAfterEdit(unittest.TestCase):
    def setUp(self):
        self.p = Project(["stale-status-scan"])
        self.times = self.p.root / "logs" / "state" / "stale-scan-times.json"

    def tearDown(self):
        self.p.cleanup()

    def apply(self, before, old, new, tool="Edit", **env):
        """Write the file as it is after the edit, then run the hook on the edit's payload."""
        doc = self.p.write(DOC, before.replace(old, new, 1))
        return self.p.run(HOOK, post_edit(str(doc), old, new, tool), **env)

    def recorded(self):
        return DOC in (json.loads(self.times.read_text()) if self.times.exists() else {})

    def test_reports_leftover_and_records(self):
        before = ("Status: supported for all n.\n\nfiller\nfiller\nfiller\nfiller\n"
                  "Abstract: the bound is supported for all n here.\n")
        r = self.apply(before, "supported for all n", "supported for n < 100")
        self.assertEqual(r.returncode, 2)
        self.assertIn(f'{DOC}: "for all n" at L7', r.stderr)
        self.assertIn("confirm they are meant to stay", r.stderr)
        self.assertNotIn("L1", r.stderr)            # the fix itself is not reported
        self.assertTrue(self.recorded())
        # the pre-dispatch hook now sees a scan since the change and stays quiet
        brief = spawn("claim-auditor", f"Audit {DOC}.")
        state = self.p.root / "logs" / "state" / "stale-scan-predispatch.json"
        state.write_text(json.dumps({DOC: 1.0}))
        self.assertEqual((self.p.run(PRE, brief).returncode), 0)

    def test_silent_when_no_stale_copy(self):
        before = "Theorem 2 holds for every prime p.\nOther text.\n"
        r = self.apply(before, "holds for every prime p", "holds for every odd prime p",
                       tool="MultiEdit")
        self.assertEqual((r.returncode, r.stderr), (0, ""))   # pure insertion: nothing removed
        self.assertTrue(self.recorded())
        self.times.unlink()
        before = "The map is an isomorphism of rings.\nOther text.\n"
        r = self.apply(before, "is an isomorphism of rings", "is injective")
        self.assertEqual((r.returncode, r.stderr), (0, ""))   # scanned, nothing left over
        self.assertTrue(self.recorded())

    def test_number_change_widened(self):
        # one changed token is widened with its unchanged neighbours into a phrase
        before = "Checked for n < 5.\nThe check for n < 5 is in the table.\n"
        r = self.apply(before, "Checked for n < 5.", "Checked for n < 7.")
        self.assertEqual(r.returncode, 2)
        self.assertIn('"for n < 5" at L2', r.stderr)

    def test_common_word_edit_not_recorded(self):
        # "a" -> "the" may change a claim (uniqueness) the hook cannot scan for: silent, no record
        before = "This is a solution of the equation.\nOther text.\n"
        r = self.apply(before, "is a solution", "is the solution")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertFalse(self.recorded())
        # nor does a later scanned edit record the file before a manual scan
        r = self.apply("This is the solution of the equation.\nold text goes here\n",
                       "old text goes here", "new text")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertFalse(self.recorded())

    def test_codex_patch(self):
        doc = self.p.write(DOC, "a claim that is now false\n\nyet another line\nsee: a claim that is now false\n")
        doc.write_text("a weaker claim\n\nyet another line\nsee: a claim that is now false\n")
        patch = (f"*** Begin Patch\n*** Update File: {DOC}\n@@\n-a claim that is now false\n"
                 "+a weaker claim\n \n*** End Patch")
        payload = json.dumps({"hook_event_name": "PostToolUse", "tool_name": "apply_patch",
                              "cwd": str(self.p.root), "tool_input": {"command": patch},
                              "tool_response": "Exit code: 0\nOutput:\nSuccess.\n"})
        r = self.p.run(HOOK, payload)
        self.assertEqual(r.returncode, 2)
        self.assertIn('"that is now false" at L4', r.stderr)

    def test_write_over_existing(self):
        old = "Lemma 3 gives a bound of order log n.\nSee Lemma 3: a bound of order log n.\n"
        new = "Lemma 3 gives a bound of order sqrt n.\nSee Lemma 3: a bound of order log n.\n"
        doc = self.p.write(DOC, new)
        payload = json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Write", "cwd": "/tmp",
                              "tool_input": {"file_path": str(doc), "content": new},
                              "tool_response": {"type": "update", "filePath": str(doc),
                                                "originalFile": old}})
        r = self.p.run(HOOK, payload)
        self.assertEqual(r.returncode, 2)
        self.assertIn('"order log n" at L2', r.stderr)

    def test_bypass(self):
        before = "old claim stated here\nold claim stated here again\n"
        for extra in ({"HOOKS_QUIET": "1"}, {"STALE_AUTO_SCAN_OK": "1"}):
            r = self.apply(before, "old claim stated here\n", "new claim\n", **extra)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
            self.assertFalse(self.recorded())

    def test_antigravity_edit_file_queues_nudge(self):
        before = ("Status: supported for all n.\n\nfiller\n"
                  "Abstract: the bound is supported for all n here.\n")
        doc = self.p.write(DOC, before.replace("supported for all n", "supported for n < 100", 1))
        payload = json.dumps({
            "hookEventName": "PostToolUse", "conversationId": "ag-scan-1", "cwd": str(self.p.root),
            "toolCall": {"name": "edit_file", "args": {
                "Path": str(doc), "Target": "supported for all n", "Replacement": "supported for n < 100"
            }}, "result": "ok",
        })
        env = {k: v for k, v in self.p.env.items() if k not in ("HOOKS_QUIET", "STALE_AUTO_SCAN_OK")}
        import subprocess
        r = subprocess.run([sys.executable, str(HOOKS / HOOK), "--harness", "antigravity"],
                           input=payload, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout), {})
        pending = self.p.root / "logs" / "state" / "pending" / "ag-scan-1.jsonl"
        self.assertTrue(pending.is_file())
        self.assertIn("for all n", pending.read_text())

    def test_antigravity_write_file_overwrite_marks_unscanned(self):
        doc = self.p.write(DOC, "new content\n")
        payload = json.dumps({
            "hookEventName": "PostToolUse", "conversationId": "ag-scan-2", "cwd": str(self.p.root),
            "toolCall": {"name": "write_file", "args": {
                "Path": str(doc), "Content": "new content\n", "Overwrite": True,
            }}, "result": "Overwrote file.",
        })
        env = {k: v for k, v in self.p.env.items() if k not in ("HOOKS_QUIET", "STALE_AUTO_SCAN_OK")}
        import subprocess
        r = subprocess.run([sys.executable, str(HOOKS / HOOK), "--harness", "antigravity"],
                           input=payload, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self.recorded())
        own = json.loads((self.p.root / "logs" / "state" / "stale-scan-after-edit.json").read_text())
        self.assertIn(DOC, own["unscanned"])

    def test_failure(self):
        r = self.p.run(HOOK, "{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.p.root / "logs" / "state" / "hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
