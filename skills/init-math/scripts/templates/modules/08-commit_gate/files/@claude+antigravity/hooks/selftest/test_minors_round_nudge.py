"""Selftest for hooks/minors-round-nudge.py through its real entry point.

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "minors-round-nudge.py"
GATE_STAMP = Path(__file__).resolve().parents[2] / "bin" / "gate-stamp"
REVIEWED = "**Lemma 1.** Every finite group of prime order is cyclic.\n\n*Proof.* Lagrange. ∎\n"
MINORS = ("Verdict: SOUND\n- line 1 — 'finite' is redundant — drop it — minor\n"
          "- line 3 — name the theorem — say Lagrange's theorem — minor\n")


def spawn(agent, prompt):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent", "cwd": "/tmp",
                       "tool_input": {"subagent_type": agent, "prompt": prompt}})


def blob(text):
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@unittest.skipUnless(GATE_STAMP.is_file(), "bin/gate-stamp not rendered")
class MinorsRoundNudge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "bin").mkdir()
        shutil.copy2(GATE_STAMP, self.root / "bin" / "gate-stamp")
        (self.root / "wiki").mkdir()
        self.doc = self.root / "wiki" / "note.md"
        self.doc.write_text(REVIEWED)
        (self.root / ".gates").mkdir()
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        for k in ("HOOKS_QUIET", "MINORS_ROUND_OK"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def stamp(self, gate, verdict, excerpt, ts="2026-01-01T00:00:01", kind="review", **kw):
        row = {"id": f"s-{gate}-{ts}", "ts": ts, "gate": gate, "path": "wiki/note.md",
               "blob": blob(REVIEWED), "verdict": verdict, "pass": True, "kind": kind,
               "excerpt": excerpt, **kw}
        with open(self.root / ".gates" / "stamps.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")

    def run_hook(self, stdin, env=None):
        return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=60)

    # 1. allow: the text as reviewed, a pass with no minor points, another agent, a last look
    def test_allow(self):
        self.stamp("claim-auditor", "SOUND", MINORS)
        brief = spawn("claim-auditor", "FILE: wiki/note.md\nCLAIM: groups of prime order are cyclic.")
        self.assertEqual(self.run_hook(brief).returncode, 0)  # unchanged since the verdict
        self.doc.write_text(REVIEWED.replace("Lagrange", "Lagrange's theorem"))
        for payload in (spawn("worker", "Apply the points in wiki/note.md."),
                        spawn("red-team", "FILE: wiki/note.md"),          # no verdict of its own
                        spawn("claim-auditor", "LAST LOOK\nFILE: wiki/note.md")):
            r = self.run_hook(payload)
            self.assertEqual((r.returncode, r.stderr), (0, ""), payload)
        self.stamp("proof-referee", "CLEAN", "Verdict: CLEAN\nNothing to fix.\n")
        r = self.run_hook(spawn("proof-referee", "FILE: wiki/note.md"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    # 2. trigger: the file changed after a pass with minor points: refuse once, then proceed
    def test_trigger(self):
        self.stamp("claim-auditor", "SOUND", MINORS)
        self.doc.write_text(REVIEWED.replace("finite group", "group"))
        p = spawn("claim-auditor", "FILE: wiki/note.md\nCHANGED: line 1.")
        r = self.run_hook(p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("2 minor point(s)", r.stderr)
        self.assertIn("'finite' is redundant", r.stderr)
        self.assertIn("bin/gate-stamp --held wiki/note.md", r.stderr)
        self.assertEqual(self.run_hook(p).returncode, 0)
        # a later failing review replaces the held points: nothing held, no nudge
        self.stamp("claim-auditor", "OVER-CLAIMED", "Verdict: OVER-CLAIMED\n- x — minor\n",
                   ts="2026-01-02T00:00:00")
        p2 = spawn("claim-auditor", "FILE: wiki/note.md\nCHANGED: line 3.")
        self.assertEqual(self.run_hook(p2).returncode, 0)
        # a failing verdict recorded as passing because every issue is minor holds its points
        self.stamp("claim-auditor", "OVER-CLAIMED", MINORS.replace("SOUND", "OVER-CLAIMED"),
                   ts="2026-01-03T00:00:00", minors_only=True)
        r = self.run_hook(spawn("claim-auditor", "FILE: wiki/note.md\nCHANGED: line 2."))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("(OVER-CLAIMED) with 2 minor point(s)", r.stderr)

    # 3. bypass
    def test_bypass(self):
        self.stamp("claim-auditor", "SOUND", MINORS)
        self.doc.write_text(REVIEWED.replace("finite group", "group"))
        p = spawn("claim-auditor", "FILE: wiki/note.md")
        for env in ({**self.env, "MINORS_ROUND_OK": "1"}, {**self.env, "HOOKS_QUIET": "1"}):
            self.assertEqual(self.run_hook(p, env).returncode, 0)

    # 4. failure: malformed input fails open, loudly
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)


if __name__ == "__main__":
    unittest.main()
