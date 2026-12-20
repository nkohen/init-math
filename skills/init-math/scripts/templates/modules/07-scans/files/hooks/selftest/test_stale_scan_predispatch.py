"""Selftest for hooks/stale-scan-predispatch.py: allow, trigger, bypass, failure."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _scans_fixture import Project, spawn  # noqa: E402

HOOK = "stale-scan-predispatch.py"
BRIEF = spawn("claim-auditor", "Audit notes/draft.md.")


class StaleScanPredispatch(unittest.TestCase):
    def setUp(self):
        self.p = Project(["stale-status-scan"])
        self.doc = self.p.write("notes/draft.md", "supported for all n\n")

    def tearDown(self):
        self.p.cleanup()

    def edit(self):
        """Change the file so its mtime is just after the recorded dispatch."""
        state = json.loads((self.p.root / "logs" / "state" / "stale-scan-predispatch.json").read_text())
        self.doc.write_text("supported for n < 100\n")
        t = state["notes/draft.md"] + 0.01
        os.utime(self.doc, (t, t))

    def test_allow(self):
        self.assertEqual(self.p.run(HOOK, BRIEF).returncode, 0)          # first dispatch
        self.assertEqual(self.p.run(HOOK, BRIEF).returncode, 0)          # unchanged since
        self.edit()
        subprocess.run([sys.executable, str(self.p.root / "bin" / "stale-status-scan"),
                        "--phrase", "all n", str(self.doc)], capture_output=True, check=True)
        r = self.p.run(HOOK, BRIEF)                                      # scanned after edit
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.p.run(HOOK, spawn("worker", "Edit notes/draft.md.")).returncode, 0)

    def test_trigger(self):
        self.p.run(HOOK, BRIEF)
        self.edit()
        r = self.p.run(HOOK, BRIEF)
        self.assertEqual(r.returncode, 2)
        self.assertIn("stale-status-scan", r.stderr)
        self.assertEqual(self.p.run(HOOK, BRIEF).returncode, 0)

    def test_brief_file_and_target_line(self):
        # only the Reviewed: line's path is under review; cited evidence changing is no reason
        ev = self.p.write("notes/evidence.md", "a table\n")
        brief = spawn("claim-auditor", "Reviewed: notes/draft.md\nEvidence: notes/evidence.md")
        self.p.run(HOOK, brief)
        ev.write_text("a longer table\n")
        t = ev.stat().st_mtime + 5
        os.utime(ev, (t, t))
        self.assertEqual(self.p.run(HOOK, brief).returncode, 0)
        # a brief kept in a file is read: its target counts as if it were in the prompt
        self.p.write("scratch/brief-audit.md", "Audit notes/draft.md.\n")
        via_file = spawn("proof-referee", "Read and follow scratch/brief-audit.md")
        self.p.run(HOOK, via_file)
        self.edit()
        r = self.p.run(HOOK, via_file)
        self.assertEqual(r.returncode, 2)
        self.assertIn("notes/draft.md", r.stderr)

    def test_wording_only(self):
        # a wording-only re-review leaves no old claim behind; a fix round still gets the nudge
        self.p.run(HOOK, BRIEF)
        self.edit()
        r = self.p.run(HOOK, spawn("claim-auditor", "kind: wording\nAudit notes/draft.md."))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.edit()
        self.assertEqual(self.p.run(HOOK, spawn("claim-auditor", "kind: fix\nAudit notes/draft.md.")).returncode, 2)

    def test_bypass(self):
        self.p.run(HOOK, BRIEF)
        self.edit()
        for extra in ({"STALE_SCAN_OK": "1"}, {"HOOKS_QUIET": "1"}):
            self.assertEqual(self.p.run(HOOK, BRIEF, **extra).returncode, 0)

    def test_failure(self):
        r = self.p.run(HOOK, "{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.p.root / "logs" / "state" / "hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
