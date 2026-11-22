"""Selftest for hooks/file-home-nudge.py through its real entry point.

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "file-home-nudge.py"


class FileHomeNudge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "notes").mkdir()
        (self.root / "notes" / "workflow-journal.md").write_text("# Workflow journal\n")
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path):
        return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write",
                           "tool_input": {"file_path": str(path), "content": "x"},
                           "cwd": str(self.root), "session_id": "s1"})

    def patch(self, rel):
        return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "apply_patch",
                           "tool_input": {"command": f"*** Begin Patch\n*** Add File: {rel}\n+x\n"
                                                     "*** End Patch"},
                           "cwd": str(self.root), "session_id": "s1"})

    def run_hook(self, stdin, env=None, harness="claude"):
        return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    # 1. allow: an existing notes file, and new files elsewhere
    def test_allow(self):
        for path in (self.root / "notes" / "workflow-journal.md",
                     self.root / "work" / "corner" / "estimate.md"):
            r = self.run_hook(self.write(path))
            self.assertEqual((r.returncode, r.stderr), (0, ""))

    # 2. trigger: a new file under notes/, once per file; Codex apply_patch with a relative path
    def test_trigger(self):
        path = self.root / "notes" / "corner-estimate-review.txt"
        r = self.run_hook(self.write(path))
        self.assertEqual(r.returncode, 2)
        self.assertIn("notes/corner-estimate-review.txt", r.stderr)
        self.assertIn("work/<slug>/", r.stderr)
        self.assertEqual(self.run_hook(self.write(path)).returncode, 0)  # re-issue proceeds
        r = self.run_hook(self.patch("notes/checks/run.py"), harness="codex")
        self.assertEqual(r.returncode, 2)
        self.assertIn("notes/checks/run.py", r.stderr)

    def test_scratch_manuscript(self):
        r = self.run_hook(self.write(self.root / "work" / "corner" / "scratch" / "paper.tex"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("would be in no commit", r.stderr)
        r = self.run_hook(self.write(self.root / "work" / "corner" / "scratch" / "brief.md"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))  # a throwaway brief is fine
        r = self.run_hook(self.write(self.root / "writeups" / "flows" / "paper.tex"))
        self.assertNotIn("scratch", r.stderr)

    def readme(self, goals="", motivation=""):
        d = self.root / "writeups" / "flows"
        d.mkdir(parents=True, exist_ok=True)
        (d / "README.md").write_text(
            "---\nstatus: draft\nroot: paper.tex\n---\n# Flows\n\n<!-- Goals and Motivation are "
            "the owner's words. -->\n\n## Goals\n" + goals + "\n## Motivation\n<!-- ask -->\n"
            + motivation)
        (d / "paper.tex").write_text("x")
        return d

    def test_writeups_layout(self):
        """A paper's folder: no .tex loose in writeups/, no versioned copies; cut/ and
        build/ and the index are free."""
        d = self.readme("Show it.", "We asked why.")
        r = self.run_hook(self.write(self.root / "writeups" / "paper.tex"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("writeups/<paper-slug>/", r.stderr)
        for name in ("paper-v3.tex", "intro_old.tex", "baseline-2026-11-10.tex", "main.copy.tex"):
            r = self.run_hook(self.write(d / name))
            self.assertEqual(r.returncode, 2, name)
            self.assertIn("versioned or dated copy", r.stderr)
            self.assertEqual(self.run_hook(self.write(d / name)).returncode, 0)  # re-issue
        for path in (d / "section-2.tex", d / "cut" / "old-lemma-v2.tex", d / "build" / "x-v1.tex",
                     self.root / "writeups" / "_index.md", d / "paper.tex", d / "README.md"):
            r = self.run_hook(self.write(path))
            self.assertEqual((r.returncode, r.stderr), (0, ""), path)

    def test_writeups_goals_asked_once(self):
        """The first edit to a paper whose README lacks the owner's Goals or Motivation is
        refused once with the ask-once instruction; comments do not count as text."""
        d = self.readme("Show the bound is sharp.")
        r = self.run_hook(self.write(d / "paper.tex"))  # an existing file
        self.assertEqual(r.returncode, 2)
        self.assertIn("no Motivation in the owner's words", r.stderr)
        self.assertIn("ask the owner once", r.stderr)
        self.assertEqual(self.run_hook(self.write(d / "intro.tex")).returncode, 0)  # once per paper
        e = self.root / "writeups" / "other"
        e.mkdir(parents=True)
        r = self.run_hook(self.write(e / "paper.tex"))  # no README at all
        self.assertEqual(r.returncode, 2)
        self.assertIn("no Goals or Motivation", r.stderr)
        self.readme("Show it.", "We asked why.")
        g = self.root / "writeups" / "flows"
        r = self.run_hook(self.write(g / "README.md"))  # the README itself: never
        self.assertEqual(r.returncode, 0)

    # 3. bypass: HOOKS_QUIET
    def test_bypass(self):
        r = self.run_hook(self.write(self.root / "notes" / "new.md"),
                          env={**self.env, "HOOKS_QUIET": "1"})
        self.assertEqual(r.returncode, 0)

    # 4. failure: fail open, loudly
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.root / "logs" / "state" / "hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
