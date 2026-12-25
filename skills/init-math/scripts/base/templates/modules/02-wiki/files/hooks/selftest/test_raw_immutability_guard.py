import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "raw-immutability-guard.py"


def run_hook(root: Path, tool: str, args: dict) -> subprocess.CompletedProcess:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": args,
        "cwd": str(root),
        "session_id": "s1",
    }
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env.pop("HOOKS_QUIET", None)
    env.pop("RAW_WIKI_OK", None)
    return subprocess.run(
        [sys.executable, str(HOOK), "--harness", "claude"],
        input=json.dumps(payload), text=True, capture_output=True, env=env,
    )


class RawImmutabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "wiki" / "raw").mkdir(parents=True)
        (self.root / "wiki" / "raw" / "existing.md").write_text("original\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_blocks_edit_to_existing_raw(self):
        r = run_hook(self.root, "Edit", {"file_path": str(self.root / "wiki/raw/existing.md")})
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_allows_new_raw_file(self):
        r = run_hook(self.root, "Write", {"file_path": str(self.root / "wiki/raw/new.md"), "content": "hi"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_blocks_rm_existing_raw(self):
        r = run_hook(self.root, "Bash", {"command": "rm wiki/raw/existing.md"})
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_blocks_mv_cp_git_rm_and_inherited_cwd(self):
        for cmd in (
            "mv wiki/raw/existing.md /tmp/out.md",
            "cp /tmp/x.md wiki/raw/existing.md",
            "git rm wiki/raw/existing.md",
        ):
            r = run_hook(self.root, "Bash", {"command": cmd})
            self.assertEqual(r.returncode, 2, f"expected block for {cmd}")
        # Inherited cwd inside wiki/raw/ catches relative rm.
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "rm existing.md"},
            "cwd": str(self.root / "wiki" / "raw"),
            "session_id": "s-cwd",
        }
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        env.pop("HOOKS_QUIET", None)
        env.pop("RAW_WIKI_OK", None)
        r_cwd = subprocess.run(
            [sys.executable, str(HOOK), "--harness", "claude"],
            input=json.dumps(payload), text=True, capture_output=True, env=env,
        )
        self.assertEqual(r_cwd.returncode, 2, r_cwd.stderr)

    def test_catalogue_pure_append_and_quoted_text_allowed_non_append_blocked(self):
        cat = self.root / "wiki" / "raw" / "_index.md"
        cat.write_text("# Raw Index\n| file | note |\n|---|---|\n| a.md | first |\n")
        # Pure-append Edit allowed
        r_ed_ok = run_hook(self.root, "Edit", {
            "file_path": str(cat),
            "old_string": "| a.md | first |",
            "new_string": "| a.md | first |\n| b.md | second |",
        })
        self.assertEqual(r_ed_ok.returncode, 0, r_ed_ok.stderr)
        # Non-append Edit blocked
        r_ed_bad = run_hook(self.root, "Edit", {
            "file_path": str(cat),
            "old_string": "| a.md | first |",
            "new_string": "| a.md | changed |",
        })
        self.assertEqual(r_ed_bad.returncode, 2, r_ed_bad.stderr)
        # Pure-append Write allowed; rewrite blocked
        r_wr_ok = run_hook(self.root, "Write", {
            "file_path": str(cat),
            "content": cat.read_text() + "| b.md | second |\n",
        })
        self.assertEqual(r_wr_ok.returncode, 0, r_wr_ok.stderr)
        r_wr_bad = run_hook(self.root, "Write", {
            "file_path": str(cat),
            "content": "# Replaced\n",
        })
        self.assertEqual(r_wr_bad.returncode, 2, r_wr_bad.stderr)
        # Shell >> allowed, > and rm blocked
        self.assertEqual(run_hook(self.root, "Bash", {"command": "echo row >> wiki/raw/_index.md"}).returncode, 0)
        self.assertEqual(run_hook(self.root, "Bash", {"command": "echo row > wiki/raw/_index.md"}).returncode, 2)
        self.assertEqual(run_hook(self.root, "Bash", {"command": "rm wiki/raw/_index.md"}).returncode, 2)
        # Quoted mention inside bin/journal is data, not a write
        r_q = run_hook(self.root, "Bash", {
            "command": 'bin/journal --add friction "guard blocked >> wiki/raw/existing.md"',
        })
        self.assertEqual(r_q.returncode, 0, r_q.stderr)

    def test_blocks_bin_replace_and_python_c_on_raw(self):
        r_rep = run_hook(self.root, "Bash", {"command": "bin/replace wiki/raw/existing.md old new"})
        self.assertEqual(r_rep.returncode, 2, r_rep.stderr)
        r_py = run_hook(self.root, "Bash", {
            "command": "python3 -c \"open('wiki/raw/existing.md', 'w').write('x')\"",
        })
        self.assertEqual(r_py.returncode, 2, r_py.stderr)

    def test_allows_edit_to_sources(self):
        p = self.root / "wiki" / "sources" / "a.md"
        p.parent.mkdir(parents=True)
        p.write_text("x\n")
        r = run_hook(self.root, "Edit", {"file_path": str(p)})
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
