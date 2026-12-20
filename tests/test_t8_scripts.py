"""0.4.0 T8: fixes to emitted scripts that live inside a template and have no selftest of their own."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

T = Path(__file__).resolve().parent.parent / "skills/init-math/scripts/templates"
RETRO = T / "modules/18-retro/skills/retro/SKILL.md.tmpl"


def retro_script() -> str:
    text = RETRO.read_text(encoding="utf-8")
    m = re.search(r"python3 - <<'EOF'\n(.*?)\nEOF\n", text, re.S)
    assert m, "the retro transcript script is gone"
    return m.group(1)


class RetroTranscriptScript(unittest.TestCase):
    def _run(self, root: Path, env_extra: dict) -> str:
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        env.update(env_extra)
        r = subprocess.run([sys.executable, "-I", "-c", retro_script()], cwd=root, env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def _transcripts(self, cfg: Path, root: Path) -> None:
        d = cfg / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root.resolve()))
        d.mkdir(parents=True)
        for name, text, mtime in (("old", "an earlier correction from the owner", 1000),
                                  ("new", "the current session", 2000)):
            f = d / f"{name}.jsonl"
            f.write_text(json.dumps({"type": "user", "message": {"content": text}}) + "\n")
            os.utime(f, (mtime, mtime))

    def test_reads_the_configured_config_directory(self):
        with tempfile.TemporaryDirectory() as t:
            root, cfg = Path(t) / "proj", Path(t) / "cfg"
            root.mkdir()
            self._transcripts(cfg, root)
            out = self._run(root, {"CLAUDE_CONFIG_DIR": str(cfg)})
            self.assertIn("an earlier correction from the owner", out)
            self.assertNotIn("the current session", out)  # the newest transcript is this session's

    def test_without_the_variable_it_falls_back_to_home(self):
        with tempfile.TemporaryDirectory() as t:
            root, home = Path(t) / "proj", Path(t) / "home"
            root.mkdir()
            self._transcripts(home / ".claude", root)
            out = self._run(root, {"HOME": str(home)})
            self.assertIn("an earlier correction from the owner", out)


class GitignoreTemplate(unittest.TestCase):
    def test_nested_build_folders_are_ignored(self):
        lines = [ln for ln in (T / "core/files/.gitignore.tmpl").read_text(encoding="utf-8").splitlines()
                 if ln and not ln.startswith(("#", "{{"))]
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".gitignore").write_text("\n".join(lines) + "\n")

            def ignored(rel: str) -> bool:
                return subprocess.run(["git", "check-ignore", "-q", rel], cwd=root).returncode == 0

            self.assertTrue(ignored("writeups/paper/build/out.pdf"))
            self.assertTrue(ignored("writeups/paper/sub/build/out.pdf"))
            self.assertTrue(ignored("writeups/series/paper/figs/build/x.png"))
            self.assertFalse(ignored("writeups/paper/main.tex"))
            self.assertFalse(ignored("work/build/notes.md"))


if __name__ == "__main__":
    unittest.main()
