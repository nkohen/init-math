"""Selftest for hooks/reflect-on-failure.py through its real entry point (JSON on stdin).

Four branches (docs/discipline/hook-authoring.md): allow, trigger, bypass, failure.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "reflect-on-failure.py"

TOML = """
[stack]
watched_commands = ["solver", "bin/run-model"]

[[stack.failure_signatures]]
label = "out-of-memory"
regex = '''out of memory'''
"""


def post(command, stdout="", stderr="", event="PostToolUse", **extra):
    # Shape of a real Claude Code PostToolUse(Bash) payload: no exit code in tool_response.
    p = {"hook_event_name": event, "tool_name": "Bash", "cwd": "/tmp", "session_id": "s1",
         "tool_input": {"command": command, "description": "run"},
         "tool_response": {"interrupted": False, "isImage": False, "noOutputExpected": False,
                           "stdout": stdout, "stderr": stderr}}
    p.update(extra)
    return json.dumps(p)


class ReflectOnFailure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "project.toml").write_text(TOML)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        self.env.pop("HOOKS_QUIET", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, stdin, env=None):
        return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=stdin,
                              capture_output=True, text=True, env=env or self.env, timeout=30)

    def failures(self):
        f = self.root / "logs" / "failures.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    # 1. allow
    def test_allow_success_and_non_research(self):
        r = self.run_hook(post("solver --n 10", stdout="done: 42"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        r = self.run_hook(post("grep -q x file", event="PostToolUseFailure", error="Exit code 1"))
        self.assertEqual(r.returncode, 0)
        r = self.run_hook(post("solver x", event="PostToolUseFailure", error="Exit code 130"))
        self.assertEqual(r.returncode, 0)  # deliberate interrupt
        r = self.run_hook(post("solver y", event="PostToolUseFailure", is_interrupt=True,
                               error="Exit code 1"))
        self.assertEqual(r.returncode, 0)  # interrupted by the user (live Claude field)
        # Claude PostToolUse: output that merely mentions an exit code is not a failure.
        r = self.run_hook(post("solver --report", stdout="Exit code 1 means infeasible"))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.failures(), [])

    def test_inert_without_watched_commands(self):
        (self.root / "project.toml").write_text("[stack]\nwatched_commands = []\n")
        r = self.run_hook(post("solver", event="PostToolUseFailure", error="Exit code 1"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.failures(), [])

    # 2. trigger: silent on the 1st, nudge on the 2nd
    def test_trigger_failure_event(self):
        for i in range(2):
            r = self.run_hook(post(f"solver run{i}", event="PostToolUseFailure",
                                   error="Exit code 1\nsegfault"))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.failures()[-1]["signature"], "solver-exit-nonzero")

    def test_trigger_recurrence(self):
        r = self.run_hook(post("nohup timeout 60 solver big", stdout="error: out of memory"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.failures()[0]["signature"], "out-of-memory")
        r = self.run_hook(post("solver bigger", stdout="... out of memory at step 9"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("'out-of-memory' has failed 2 times", r.stderr)
        self.assertIn("reflection-loop.md", r.stderr)
        # A non-zero exit with no signature gets a per-program signature (Codex-style payload).
        codex = json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                            "tool_input": {"command": ["bin/run-model", "-x"]},
                            "tool_response": json.dumps({"exit_code": 3, "output": "bad input"})})
        r = subprocess.run([sys.executable, str(HOOK), "--harness", "codex"], input=codex,
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.failures()[-1]["signature"], "run-model-exit-nonzero")

    def codex_post(self, command, response):
        """A Codex PostToolUse(Bash) payload in the captured shape (tests/payloads/codex/
        post-bash-in-subagent.json): the response is the command's output text and nothing else."""
        payload = json.dumps({"cwd": "/tmp/proj", "hook_event_name": "PostToolUse", "model": "m",
                              "permission_mode": "bypassPermissions", "session_id": "s1",
                              "tool_input": {"command": command}, "tool_name": "Bash",
                              "tool_response": response, "tool_use_id": "exec-1",
                              "transcript_path": "/tmp/codex-sessions/x.jsonl",
                              "turn_id": "t1"})
        return subprocess.run([sys.executable, str(HOOK), "--harness", "codex"], input=payload,
                              capture_output=True, text=True, env=self.env, timeout=30)

    def test_codex_plain_output_payload(self):
        # A crashed research script on Codex: no exit code anywhere, only the traceback text.
        tb = ("Traceback (most recent call last):\n  File \"run.py\", line 3, in <module>\n"
              "    import nothing\nModuleNotFoundError: No module named 'nothing'\n")
        r = self.codex_post("solver run.py", tb)
        self.assertEqual((r.returncode, r.stderr), (0, ""))  # first failure of a signature: silent
        self.assertEqual(self.failures()[-1]["signature"], "python-traceback")
        self.assertIn("ModuleNotFoundError", self.failures()[-1]["excerpt"])
        r = self.codex_post("solver run2.py", tb)
        self.assertEqual(r.returncode, 2)  # the second one nudges
        self.assertIn("'python-traceback' has failed 2 times", r.stderr)
        n = len(self.failures())
        # What is not recognised: a success, a non-research command, and (documented) a plain
        # error line of a command that is neither Python nor matches a configured signature.
        self.assertEqual(self.codex_post("solver ok.py", "done: 42\n").returncode, 0)
        self.assertEqual(self.codex_post("grep x f", tb).returncode, 0)
        self.assertEqual(self.codex_post("solver nofile", "solver: no such input\n").returncode, 0)
        self.assertEqual(len(self.failures()), n)
        # Claude has a failure event of its own: the traceback fallback is not used there.
        self.assertEqual(self.run_hook(post("solver run3.py", stdout=tb)).returncode, 0)
        self.assertEqual(len(self.failures()), n)
        # An `Exit code:` line, where a Codex payload has one, still counts.
        r = self.codex_post("solver bad", "Exit code: 3\nWall time: 0 seconds\nOutput:\nbad input\n")
        self.assertEqual(self.failures()[-1]["signature"], "solver-exit-nonzero")

    def test_compound_commands_parsed(self):
        def fail(c, err="Exit code 1"):
            return post(c, event="PostToolUseFailure", error=err)
        # The exit is put down to the command the shell returned, not the first program.
        self.run_hook(fail("solver x | sort -n"))
        self.assertEqual(self.failures()[-1]["signature"], "sort-exit-nonzero")
        self.run_hook(fail("cd work && solver y && echo done"))
        self.assertEqual(self.failures()[-1]["signature"], "solver-exit-nonzero")
        self.run_hook(fail("solver y; bin/run-model z"))
        self.assertEqual(self.failures()[-1]["signature"], "run-model-exit-nonzero")
        n = len(self.failures())
        # A research name inside quotes or a heredoc body is not a research command.
        self.run_hook(fail("git commit -m 'solver; fix' -- a.md"))
        self.run_hook(fail("cat > notes.txt <<'EOF'\nsolver big\nEOF\nfalse"))
        self.run_hook(fail("echo 'a && solver b'"))
        self.assertEqual(len(self.failures()), n)

    def test_grep_count_zero_not_counted(self):
        for c in ("solver x > out.txt; grep -c error out.txt",
                  "solver x | grep --count error", "solver x && grep -nc err out"):
            r = self.run_hook(post(c, event="PostToolUseFailure", error="Exit code 1\n0"))
            self.assertEqual((r.returncode, r.stderr), (0, ""), c)
        self.assertEqual(self.failures(), [])
        # grep -c failing for real (exit 2: a missing file) still counts.
        self.run_hook(post("solver x; grep -c e nofile", event="PostToolUseFailure",
                           error="Exit code 2\ngrep: nofile: No such file"))
        self.assertEqual(self.failures()[-1]["signature"], "grep-exit-nonzero")

    def test_text_reader_exit0_not_matched(self):
        self.run_hook(post("solver driver.py", stdout="out of memory"))
        self.assertEqual([f["signature"] for f in self.failures()], ["out-of-memory"])
        # a reader in the command, exit 0: the phrase is text it read
        self.run_hook(post("grep -n memory x.out; solver y.py", stdout="out of memory"))
        self.run_hook(post("solver y.py | tail -5", stdout="out of memory"))
        self.assertEqual(len(self.failures()), 1)
        # the same command with a non-zero exit is still a failure
        self.run_hook(post("grep -n memory x.out; solver y.py", event="PostToolUseFailure",
                           error="Exit code 1\nout of memory"))
        self.assertEqual(self.failures()[-1]["signature"], "out-of-memory")

    def test_expected_lines_not_matched(self):
        sig = "\n[[stack.failure_signatures]]\nlabel = \"stack-overflow\"\nregex = '''(?i)stack (overflow|size)'''\n"
        # Default EXPECTED_LINES is empty: matching failure lines trigger immediately.
        (self.root / "project.toml").write_text(TOML + sig)
        out = ("  Warning: increasing stack size to 16000000.\n"
               "  instance 7: stack overflow (expected: undecided)\n"
               "  done: 41 decided, 1 undecided\n")
        r = self.run_hook(post("solver sweep.py", stdout=out))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(len(self.failures()), 1)
        self.assertEqual(self.failures()[-1]["signature"], "stack-overflow")
        # Configured expected_lines suppress expected lines while real failures still trigger.
        (self.root / "project.toml").write_text(
            TOML.replace("[stack]\n", '[stack]\nexpected_lines = ["(?i)\\\\(expected:[^)]*\\\\)", "Warning: increasing stack size"]\n') + sig)
        self.run_hook(post("solver sweep.py", stdout=out))
        self.assertEqual(len(self.failures()), 1)
        self.run_hook(post("solver sweep.py", stdout=out + "  fatal: stack overflows!\n"))
        self.assertEqual(len(self.failures()), 2)
        self.assertEqual(self.failures()[-1]["signature"], "stack-overflow")

    def test_cadence_doubles_then_steps_by_1000(self):
        import importlib.util
        sys.path.insert(0, str(HOOK.parent))
        spec = importlib.util.spec_from_file_location("reflect_on_failure", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        due = [n for n in range(1, 5100) if mod.nudge_due(n)]
        self.assertEqual(due, [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2024, 3024, 4024, 5024])

    def test_count_restarts_after_review(self):
        # The real reviewer (bin/journal) marks rows; the hook must then count from zero.
        journal = Path(__file__).resolve().parents[2] / "bin" / "journal"
        if not journal.exists():
            self.skipTest("bin/journal not present")
        fail = post("solver a", event="PostToolUseFailure", error="Exit code 1")
        self.run_hook(fail)
        for flag in ("--show-new", "--mark-reviewed"):
            subprocess.run([sys.executable, str(journal), "--root", str(self.root), flag, "failures"],
                           check=True, capture_output=True, timeout=30)
        r = self.run_hook(fail)
        self.assertEqual(r.returncode, 0)  # first UNREVIEWED failure: silent
        r = self.run_hook(fail)  # identical, possibly in the same second: still counts
        self.assertEqual(r.returncode, 2)

    def test_antigravity_run_command_failure(self):
        def ag_post(cmd, result):
            payload = json.dumps({
                "hookEventName": "PostToolUse", "conversationId": "ag-ref-1", "cwd": str(self.root),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                "result": result, "error": "",
            })
            return subprocess.run([sys.executable, str(HOOK), "--harness", "antigravity"],
                                  input=payload, capture_output=True, text=True, env=self.env, timeout=30)

        r1 = ag_post("solver run1", "Command exited with code 1.\n\nNo output from the command.")
        self.assertEqual((r1.returncode, json.loads(r1.stdout)), (0, {}))
        self.assertEqual(self.failures()[-1]["signature"], "solver-exit-nonzero")
        r2 = ag_post("solver run2", "Command exited with code 1.\n\nNo output from the command.")
        self.assertEqual((r2.returncode, json.loads(r2.stdout)), (0, {}))
        pending = self.root / "logs" / "state" / "pending" / "ag-ref-1.jsonl"
        self.assertTrue(pending.is_file())
        self.assertIn("failed 2 times", pending.read_text())

    # 3. bypass
    def test_bypass_quiet(self):
        self.run_hook(post("solver a", stdout="out of memory"))
        r = self.run_hook(post("solver b", stdout="out of memory"),
                          env={**self.env, "HOOKS_QUIET": "1"})
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    # 4. failure: fail open, loudly
    def test_failure_malformed_and_crash(self):
        r = self.run_hook("not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        (self.root / "project.toml").write_text("[stack\nbroken")
        r = self.run_hook(post("solver", stdout="out of memory"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.root / "logs" / "state" / "hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
