"""Selftest for hooks/lit-search-gate.py, through its real entry point (git repo, no commits)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "lit-search-gate.py"
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def run(root, command=None, raw=None, **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "LIT_SEARCH_OK")}
    env.update(GIT_ENV)
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", "claude"], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


class LitSearchGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        env = {**os.environ, **GIT_ENV}
        subprocess.run(["git", "init", "-q", self.root], check=True, env=env)
        kr = Path(self.root) / "wiki" / "known-results"
        kr.mkdir(parents=True)
        (kr / "bound.md").write_text("# A bound\n\nThis is due to Smith (1990).\n")
        (kr / "plain.md").write_text("# Notes\n\nA computed table.\n")
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True, env=env)

    def tearDown(self):
        self.tmp.cleanup()

    def record_search(self, ts):
        d = Path(self.root) / "logs" / "state"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "lit-searches.log", "a") as f:
            f.write(f"{int(ts)}\n")

    def test_allow_unflagged_and_non_commit(self):
        self.assertEqual(run(self.root, "git commit -m 'x' -- wiki/known-results/plain.md").returncode, 0)
        self.assertEqual(run(self.root, "git status").returncode, 0)

    def test_trigger_then_reissue_proceeds(self):
        cmd = "git commit -m 'add bound' -- wiki/known-results/bound.md"
        r = run(self.root, cmd)
        self.assertEqual(r.returncode, 2)
        self.assertIn("lit-search-gate", r.stderr)
        self.assertEqual(run(self.root, cmd).returncode, 0)

    def test_staged_files_are_used(self):
        self.assertEqual(run(self.root, "git commit -F msg.txt").returncode, 2)

    def test_recent_search_satisfies(self):
        self.record_search(time.time())
        self.assertEqual(run(self.root, "git commit -m 'b' -- wiki/known-results/bound.md").returncode, 0)

    def test_stale_search_does_not_satisfy(self):
        self.record_search(time.time() - 3 * 24 * 3600)
        self.assertEqual(run(self.root, "git commit -m 'c' -- wiki/known-results/bound.md").returncode, 2)

    def test_bypass_logged(self):
        r = run(self.root, "LIT_SEARCH_OK=1 git commit -m 'd' -- wiki/known-results/bound.md")
        self.assertEqual(r.returncode, 0)
        fb = (Path(self.root) / "logs" / "feedback.jsonl").read_text()
        self.assertIn('"kind": "bypass"', fb)
        self.assertEqual(run(self.root, "git commit -m 'e' -- wiki/known-results/bound.md",
                             LIT_SEARCH_OK="1").returncode, 0)

    def test_pathspec_without_separator(self):
        # bound.md is staged, but a commit naming only plain.md does not commit it
        self.assertEqual(run(self.root, "git commit -m 'x' wiki/known-results/plain.md").returncode, 0)
        self.assertEqual(run(self.root, "git commit -q -m 'y' wiki/known-results/bound.md").returncode, 2)

    def commit_all(self):
        env = {**os.environ, **GIT_ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True, env=env)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=self.root, check=True, env=env)
        return env

    def test_moved_text_and_known_cites(self):
        # a chapter assembled from committed drafts, citing keys already cited, adds no attribution
        drafts = Path(self.root) / "writeups" / "drafts"
        drafts.mkdir(parents=True)
        (drafts / "sec2.md").write_text("The descent step is due to Jones (1984).\n")
        (drafts / "refs.tex").write_text("as in \\cite{jones84,smith90}\n")
        env = self.commit_all()
        old = time.time() - 3 * 24 * 3600
        self.record_search(old)
        ch = Path(self.root) / "chapter2.tex"
        ch.write_text("The descent step is due to Jones (1984).\nSee \\cite[Thm 2]{smith90}.\n")
        subprocess.run(["git", "add", "chapter2.tex"], cwd=self.root, check=True, env=env)
        r = run(self.root, "git commit -m 'ch2' -- chapter2.tex")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        # a new key, or a new 'due to' line, still counts
        ch.write_text(ch.read_text() + "Compare \\cite{brown01}.\n")
        self.assertEqual(run(self.root, "git commit -m 'ch2b' -- chapter2.tex").returncode, 2)

    def test_reviewer_dispatch_is_not_a_search(self):
        tr = Path(self.root) / "t.jsonl"
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
        tr.write_text(json.dumps({"type": "assistant", "timestamp": stamp, "message": {"content": [
            {"type": "tool_use", "name": "Agent", "input": {"subagent_type": "claim-auditor",
                                                            "prompt": "Audit it; a literature search report is attached."}}]}}) + "\n")
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "transcript_path": str(tr),
                   "tool_input": {"command": "git commit -m 'r' -- wiki/known-results/bound.md"}}
        self.assertEqual(run(self.root, raw=json.dumps(payload)).returncode, 2)

    def test_allow_words_and_long_diff(self):
        (Path(self.root) / "project.toml").write_text('[scans]\nallow_words = ["classical"]\n')
        cfile = Path(self.root) / "wiki" / "known-results" / "crypto.md"
        cfile.write_text("This uses classical encryption.\n")
        env = {**os.environ, **GIT_ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
        subprocess.run(["git", "add", str(cfile)], cwd=self.root, check=True, env=env)
        self.assertEqual(run(self.root, "git commit -m 'c1' -- wiki/known-results/crypto.md").returncode, 0)
        long_file = Path(self.root) / "wiki" / "known-results" / "long.md"
        long_file.write_text("\n".join(f"line {i}" for i in range(420)) + "\nTheorem of Gauss.\n")
        subprocess.run(["git", "add", str(long_file)], cwd=self.root, check=True, env=env)
        self.assertEqual(run(self.root, "git commit -m 'c2' -- wiki/known-results/long.md").returncode, 2)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="{nope")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
