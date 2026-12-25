"""Selftest for hooks/protected-paths-guard.py (all four branches + shell bypass shapes)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "protected-paths-guard.py"


def _run_hook(root: Path, payload: dict, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("PROTECTED_PATHS_OK", None)
    env.pop("HOOKS_QUIET", None)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(HOOK), "--harness", "claude"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )


def _write_transcript(path: Path, messages: list[str]) -> str:
    rows = [
        {"type": "user", "message": {"content": m}}
        for m in messages
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return str(path)


class TestProtectedPathsGuard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "logs").mkdir()
        (self.root / "hooks" / "selftest").mkdir(parents=True)
        (self.root / "hooks" / "selftest" / "test_existing.py").write_text("# old\n")
        (self.root / "docs").mkdir()
        self.tx = self.root / "tx.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _edit(self, rel: str, *, content: str | None = None, tx: str | None = None,
              agent: str = "", sid: str = "s1") -> dict:
        ti: dict = {"file_path": str(self.root / rel)}
        if content is not None:
            ti["content"] = content
        else:
            ti["old_string"] = "a"
            ti["new_string"] = "b"
        p: dict = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Write" if content is not None else "Edit",
            "tool_input": ti,
            "cwd": str(self.root),
            "session_id": sid,
        }
        if tx is not None:
            p["transcript_path"] = tx
        if agent:
            p["agent_type"] = agent
        return p

    def _bash(self, cmd: str, *, tx: str | None = None, agent: str = "", sid: str = "s1",
              cwd: Path | None = None) -> dict:
        p: dict = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "cwd": str(cwd or self.root),
            "session_id": sid,
        }
        if tx is not None:
            p["transcript_path"] = tx
        if agent:
            p["agent_type"] = agent
        return p

    def test_allow_non_protected_and_protect_new_selftest(self) -> None:
        tx = _write_transcript(self.tx, ["update docs"])
        r1 = _run_hook(self.root, self._edit("docs/guide.md", tx=tx))
        self.assertEqual(r1.returncode, 0, r1.stderr)
        # New file under hooks/selftest/test_*.py is now PROTECTED (closes bin/selftest exec hole).
        r2 = _run_hook(self.root, self._edit("hooks/selftest/test_new_case.py", content="# test\n", tx=tx))
        self.assertEqual(r2.returncode, 2, r2.stderr)

    def test_generic_words_do_not_unlock_and_exact_path_logs_audit(self) -> None:
        tx_generic = _write_transcript(
            self.tx,
            ["Check the journal article on heuristics and procedures for the status report."],
        )
        for idx, target in enumerate(("bin/journal", "bin/status", "notes/procedures.md", "notes/reflect-autonomy-heuristics.md")):
            r = _run_hook(self.root, self._edit(target, tx=tx_generic, sid=f"gen-{idx}"))
            self.assertEqual(r.returncode, 2, f"generic words must not unlock {target}")

        tx_exact = _write_transcript(self.tx, ["Please update bin/journal to fix the bug."])
        r_ok = _run_hook(self.root, self._edit("bin/journal", tx=tx_exact, sid="ok-1"))
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        audit = [json.loads(ln) for ln in (self.root / "logs" / "protected-edits.jsonl").read_text().splitlines()]
        self.assertEqual(audit[-1]["reason"], "owner-approved")
        self.assertEqual(audit[-1]["paths"], ["bin/journal"])

    def test_nudge_unapproved_protected_edit_then_allow_reissue(self) -> None:
        tx = _write_transcript(self.tx, ["summarize the chapter"])
        p = self._edit("notes/reflect-autonomy-heuristics.md", tx=tx)
        r1 = _run_hook(self.root, p)
        self.assertEqual(r1.returncode, 2)
        self.assertIn("reflect-autonomy-heuristics.md", r1.stderr)
        # Re-issue is allowed (nudge_once).
        r2 = _run_hook(self.root, p)
        self.assertEqual(r2.returncode, 0, r2.stderr)

    def test_existing_selftest_modification_is_protected(self) -> None:
        tx = _write_transcript(self.tx, ["tidy up"])
        r = _run_hook(self.root, self._edit("hooks/selftest/test_existing.py", tx=tx))
        self.assertEqual(r.returncode, 2)

    def test_worker_hard_blocked(self) -> None:
        tx = _write_transcript(self.tx, ["Please update AGENTS.md."])
        p = self._edit("AGENTS.md", tx=tx, agent="worker")
        r1 = _run_hook(self.root, p)
        self.assertEqual(r1.returncode, 2)
        # Dispatched agent is hard-blocked even on retry.
        r2 = _run_hook(self.root, p)
        self.assertEqual(r2.returncode, 2)

    def test_shell_write_shapes_detected(self) -> None:
        tx = _write_transcript(self.tx, ["run something unrelated"])
        for i, cmd in enumerate([
            "sed -i 's/a/b/' bin/journal",
            "cd notes && sed -i 's/a/b/' procedures.md",
            "mv AGENTS.md /tmp/moved.md",
            "cp /tmp/x .claude/settings.json",
            "bin/replace project.toml old new",
            "git apply patch.diff",
            "python3 -c \"open('hooks/guard.py', 'w').write('x')\"",
        ]):
            r = _run_hook(self.root, self._bash(cmd, tx=tx, sid=f"s{i}"))
            self.assertEqual(r.returncode, 2, f"expected block for {cmd!r}, got rc=0")
        # Inherited ev.cwd inside notes/ catches relative procedures.md write.
        r_cwd = _run_hook(
            self.root,
            self._bash("sed -i 's/a/b/' procedures.md", tx=tx, sid="cwd-1", cwd=self.root / "notes"),
        )
        self.assertEqual(r_cwd.returncode, 2, "expected inherited cwd catch")

    def test_bypass_env_and_extra_protected(self) -> None:
        (self.root / "project.toml").write_text(
            '[reflect]\nextra_protected_paths = ["docs/locked.md"]\n', encoding="utf-8"
        )
        tx = _write_transcript(self.tx, ["do work"])
        r1 = _run_hook(self.root, self._edit("docs/locked.md", tx=tx))
        self.assertEqual(r1.returncode, 2)
        r2 = _run_hook(self.root, self._edit("docs/locked.md", tx=tx),
                       env_extra={"PROTECTED_PATHS_OK": "1"})
        self.assertEqual(r2.returncode, 0)

    def test_malformed_stdin_fails_open(self) -> None:
        r = subprocess.run(
            [sys.executable, str(HOOK)],
            input="{not json",
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
