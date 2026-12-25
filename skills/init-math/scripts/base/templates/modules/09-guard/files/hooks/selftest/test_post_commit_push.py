"""Selftest for .githooks/post-commit (the opt-in backup push), through a real `git commit`.

Branches: off by default (allow), pushes when switched on (trigger), BACKUP_PUSH=0 (bypass),
no remote and a rejected push never fail the commit (failure).
"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / ".githooks" / "post-commit"


def _scale():
    try:
        return max(1.0, float(os.environ.get("SELFTEST_TIMEOUT_SCALE", "1")))
    except ValueError:
        return 1.0


class BackupPush(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.pop("BACKUP_PUSH", None)
        self.env["GIT_CONFIG_GLOBAL"] = os.devnull
        self.remote = base / "remote.git"
        self.repo = base / "repo"
        self.git(base, "init", "-q", "--bare", str(self.remote))
        self.git(base, "init", "-q", str(self.repo))
        for k, v in (("user.name", "Selftest"), ("user.email", "selftest@example.invalid")):
            self.git(self.repo, "config", k, v)
        hooks = self.repo / "hooks-under-test"
        hooks.mkdir()
        shutil.copy(HOOK, hooks / "post-commit")
        (hooks / "post-commit").chmod(0o755)
        self.git(self.repo, "config", "core.hooksPath", str(hooks))
        self.git(self.repo, "remote", "add", "origin", str(self.remote))
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, cwd, *args, env=None, check=True):
        return subprocess.run(["git", *args], cwd=cwd, env=env or self.env, capture_output=True,
                              text=True, timeout=60, check=check)

    def commit(self, env=None):
        self.n += 1
        (self.repo / "a.md").write_text(f"{self.n}\n")
        r = self.git(self.repo, "add", "--", "a.md")
        r = self.git(self.repo, "commit", "-qm", f"c{self.n}", "--", "a.md", env=env, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def remote_head(self, branch):
        r = self.git(self.remote, "rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False)
        return r.stdout.strip()

    def branch(self):
        return self.git(self.repo, "symbolic-ref", "--short", "HEAD").stdout.strip()

    def wait_for(self, cond):
        end = time.time() + 20 * _scale()
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.2)
        return False

    def switch_on(self, extra=""):
        (self.repo / "project.toml").write_text(f"[guard]\nbackup_push = true{extra}\n")

    def test_off_by_default(self):
        (self.repo / "project.toml").write_text("[guard]\nmain_branches = [\"main\"]\n")
        self.commit()
        time.sleep(1)
        self.assertEqual(self.remote_head(self.branch()), "")
        self.assertFalse((self.repo / ".git" / "backup-push.log").exists())

    def test_pushes_when_switched_on(self):
        self.switch_on("  # the owner's choice")
        head = self.commit()
        self.assertTrue(self.wait_for(lambda: self.remote_head(self.branch()) == head))
        log = self.repo / ".git" / "backup-push.log"
        self.assertTrue(self.wait_for(lambda: log.exists() and "ok" in log.read_text()))

    def test_bypass_for_one_command(self):
        self.switch_on()
        self.commit(env=dict(self.env, BACKUP_PUSH="0"))
        time.sleep(1)
        self.assertEqual(self.remote_head(self.branch()), "")

    def test_named_remote_missing_and_rejected_push_never_fail(self):
        self.switch_on('\nbackup_remote = "backup"')
        self.commit()  # no remote called "backup": skipped, commit fine
        time.sleep(1)
        self.assertFalse((self.repo / ".git" / "backup-push.log").exists())
        self.switch_on()
        head = self.commit()
        self.assertTrue(self.wait_for(lambda: self.remote_head(self.branch()) == head))
        self.git(self.repo, "commit", "-q", "--amend", "-m", "rewritten",
                 env=dict(self.env, BACKUP_PUSH="0"))
        self.commit()  # diverged from the remote: rejected, never forced
        log = self.repo / ".git" / "backup-push.log"
        self.assertTrue(self.wait_for(lambda: "FAILED" in log.read_text()))
        self.assertEqual(self.remote_head(self.branch()), head)


if __name__ == "__main__":
    unittest.main()
