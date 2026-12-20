"""Selftest for hooks/tie-predispatch.py through its real entry point (JSON on stdin).

Four branches: allow, trigger, bypass, failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "tie-predispatch.py"

UNTIED = "Run the sweep for C002 at n = 7 and report the largest cap found."
TIED = UNTIED + "\n\n## Question tie\nquestion: Q002 / A2\nvia: C002\nkind: decides\n"


def spawn(prompt, agent="worker", tool="Agent", key="subagent_type"):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": "/tmp",
                       "session_id": "s1", "tool_input": {key: agent, "prompt": prompt}})


class TiePredispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)  # bin/selftest sets it; it would mute every nudge
        self.env.pop("TIE_OK", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin, env=None, harness="claude"):
        return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    # 1. allow
    def test_allow(self):
        cases = [
            spawn(TIED),                                          # worker with a tie block
            spawn(UNTIED, agent="claim-auditor"),                 # a reviewer
            spawn("Find where the cap set bound is proved.", agent="general-purpose"),  # no task intent
            spawn("Write up the C002 results for the owner.", agent="general-purpose"),  # write-up only
            spawn("tie: Q002 / A2 via C002, see the README\n" + UNTIED),  # one-line pointer
            json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": "/tmp",
                        "tool_input": {"command": "ls"}}),         # not a dispatch
        ]
        for c in cases:
            with self.subTest(c[:80]):
                r = self.run_hook(c)
                self.assertEqual((r.returncode, r.stderr), (0, ""))

    # 2. trigger
    def test_trigger(self):
        r = self.run_hook(spawn(UNTIED))
        self.assertEqual(r.returncode, 2)
        self.assertIn("[tie-predispatch]", r.stderr)
        self.assertIn("docs/discipline/question-ties.md", r.stderr)
        self.assertTrue((self.root / "logs" / "nudges.jsonl").exists())
        r = self.run_hook(spawn("Build the driver for experiments/caps-n7.", agent="general-purpose"))
        self.assertEqual(r.returncode, 2)
        r = self.run_hook(spawn("Run the C004 search.", agent="exp-worker", tool="spawn_agent",
                                key="agent_type"), harness="codex")
        self.assertEqual(r.returncode, 2)

    # 2a. a brief kept in a file is read: a tie written there counts, its absence triggers
    def test_brief_file(self):
        d = self.root / "work" / "caps" / "scratch"
        d.mkdir(parents=True)
        (d / "brief-sweep.md").write_text(TIED)
        r = self.run_hook(spawn("Read and follow work/caps/scratch/brief-sweep.md"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        (d / "brief-sweep.md").write_text(UNTIED)
        r = self.run_hook(spawn("Read and follow work/caps/scratch/brief-sweep.md and report."))
        self.assertEqual(r.returncode, 2)
        self.assertIn("[tie-predispatch]", r.stderr)

    # 2c. exemptions: an explicit no-tie line (with a reason), the tie-check exempt form, a fix
    # round or wording-only brief, an ingest-only brief; the project's own programs
    # ([stack] run_cmd, research_commands) count as computation
    def test_exemptions(self):
        d = self.root / "work" / "caps" / "scratch"
        d.mkdir(parents=True)
        (d / "brief-ingest.md").write_text("No question tie: literature ingest of the 2019 survey.\n")
        for prompt in (
                UNTIED + "\nNo question tie: recording the finished run in the ledger.",
                UNTIED + "\n**No question tie:** recording the finished run in the ledger.",
                UNTIED + "\n> No question tie: recording the finished run in the ledger.",
                UNTIED + "\n- tie: exempt (literature search)",
                "tie: exempt (scouting / review)\n" + UNTIED,
                "kind: fix\nApply the referee's fixes to C002's proof brick.",
                "**kind:** wording\nReword C002's statement as the auditor asked.",
                "Use the ingest skill on the C002 source; write wiki/raw/smith-2019.md.",
                "Read and follow work/caps/scratch/brief-ingest.md for C002."):
            with self.subTest(prompt[:60]):
                r = self.run_hook(spawn(prompt))
                self.assertEqual((r.returncode, r.stderr), (0, ""))
        (self.root / "project.toml").write_text(
            '[stack]\nrun_cmd = "/opt/cas/bin/magma -b {driver}"\nresearch_commands = ["gp"]\n')
        for prompt in (
                UNTIED + "\nNo question tie:",                       # no reason given
                "Run the C006 sweep at n = 5.\n**No question tie:**\nThen report.",  # bold, no reason
                "Ingest the C003 source, then run magma on the 40 cases.",  # run_cmd's program
                "Ingest the C004 source; check its table in gp."):  # a research command
            with self.subTest(prompt[:60]):
                self.assertEqual(self.run_hook(spawn(prompt)).returncode, 2)

    # 2c'. one reading of the no-tie line, shared with bin/tie-check (its EXEMPT pattern)
    def test_no_tie_line_read_as_tie_check_reads_it(self):
        import importlib.machinery
        import importlib.util
        tie_check = HOOK.parents[1] / "bin" / "tie-check"
        if not tie_check.exists():
            self.skipTest("bin/tie-check is not in this project")
        def load(name, path):
            loader = importlib.machinery.SourceFileLoader(name, str(path))
            mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
            loader.exec_module(mod)
            return mod
        hook, lint = load("tie_predispatch_hook", HOOK), load("tie_check_lint", tie_check)
        for line, exempt in (("No question tie: ledger only.", True),
                             ("**No question tie:** ledger only.", True),
                             ("- **No question tie**: ledger only.", True),
                             ("> No question tie: ledger only.", True),
                             ("No question tie:", False), ("**No question tie:**", False),
                             ("No question tie:\nledger only.", False)):
            with self.subTest(line):
                self.assertEqual(bool(hook.NO_TIE.search(line)), exempt)
                self.assertEqual(bool(lint.EXEMPT.search(line)), exempt)

    # 2d. an edited re-issue of the same task proceeds: the key is the task, not the wording
    def test_reworded_reissue(self):
        self.assertEqual(self.run_hook(spawn(UNTIED)).returncode, 2)
        reworded = "Please run the sweep for C002 (n = 7); report the largest cap you find."
        self.assertEqual(self.run_hook(spawn(reworded)).returncode, 0)
        self.assertEqual(self.run_hook(spawn("Run the sweep for C005 at n = 9.")).returncode, 2)

    # 2b. Codex hides the brief (encrypted): a worker spawn gets one reminder per session
    def test_hidden_brief(self):
        hidden = spawn("gAAAAABqx8TuQ9RuotQPtS1DxvGQ7-LbtXlFrGl1TlJ5LXNZ02S_ra3WgtQ-XweF5Sjd9k==", agent="exp-worker", tool="collaborationspawn_agent",
                       key="agent_type").replace('"prompt"', '"message"')
        r = self.run_hook(hidden, harness="codex")
        self.assertEqual(r.returncode, 2)
        self.assertIn("hides", r.stderr)
        self.assertEqual(self.run_hook(hidden, harness="codex").returncode, 0)  # same session
        other = spawn("gAAAAABqx8TuQ9RuotQPtS1DxvGQ7-LbtXlFrGl1TlJ5LXNZ02S_ra3WgtQ-XweF5Sjd9k==", agent="claim-auditor", tool="collaborationspawn_agent",
                      key="agent_type").replace('"prompt"', '"message"')
        self.assertEqual(self.run_hook(other, harness="codex").returncode, 0)  # not a worker

    # 3. bypass
    def test_bypass(self):
        self.assertEqual(self.run_hook(spawn(UNTIED)).returncode, 2)
        self.assertEqual(self.run_hook(spawn(UNTIED)).returncode, 0)  # identical re-issue proceeds
        env = {**self.env, "TIE_OK": "1"}
        r = self.run_hook(spawn("Run the sweep for C001."), env=env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    # 4. failure: malformed input fails open, loudly
    def test_failure(self):
        r = self.run_hook("{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.root / "logs" / "state" / "hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
