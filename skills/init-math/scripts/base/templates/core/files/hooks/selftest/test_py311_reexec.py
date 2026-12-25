"""Hooks and bin/ scripts re-run themselves under Python >= 3.11 when an older python3 starts
them (hooks/_payload.py, bin/_py311.py).

A harness starts hooks, and an agent starts scripts, with the first `python3` on the path,
which can be older (macOS's /usr/bin/python3 is 3.8 or 3.9). The branches: a new interpreter
runs in place; an old one re-runs under a new one; the loop guard stops a second re-run; with
no new interpreter found it warns on stderr and carries on. The old-interpreter cases need a
Python < 3.11 on this machine and are skipped without one.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if sys.version_info < (3, 11):  # the cases need a new interpreter to re-run under
    raise unittest.SkipTest("run with Python 3.11 or newer (bin/selftest re-runs itself under one)")

ROOT = Path(__file__).resolve().parents[2]
HOOKS, BIN = ROOT / "hooks", ROOT / "bin"


def _old_python():
    for c in ("/usr/bin/python3", *(shutil.which(f"python3.{m}") for m in (10, 9, 8))):
        if not c or not os.path.isfile(c):
            continue
        try:
            r = subprocess.run([c, "-c", "import sys; print(sys.version_info >= (3, 11))"],
                               capture_output=True, text=True, timeout=20)
        except OSError:
            continue
        if r.returncode == 0 and r.stdout.strip() == "False":
            return c
    return None


OLD = _old_python()


def probe(tmp, folder, module, call, interp, **env):
    script = Path(tmp) / "probe.py"
    script.write_text(f"import sys; sys.path.insert(0, {str(folder)!r}); import {module}; {call}"
                      "print('ran', sys.version_info >= (3, 11))\n")
    e = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    e.update(env)
    return subprocess.run([interp, str(script)], capture_output=True, text=True, env=e, timeout=60)


CASES = (("hooks", HOOKS, "_payload", "", "HOOK_PY_REEXEC"),
         ("bin", BIN, "_py311", "_py311.modern(); ", "BIN_PY_REEXEC"))


class Reexec(unittest.TestCase):
    def test_new_python_runs_in_place(self):
        for name, folder, module, call, _ in CASES:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                r = probe(tmp, folder, module, call, sys.executable)
                self.assertEqual(r.stdout.strip(), "ran True", r.stderr)
                self.assertEqual(r.stderr, "")

    @unittest.skipUnless(OLD, "no Python < 3.11 on this machine")
    def test_old_python_reruns_under_new(self):
        for name, folder, module, call, _ in CASES:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                r = probe(tmp, folder, module, call, OLD, HOOK_PYTHON=sys.executable)
                self.assertEqual(r.stdout.strip(), "ran True", r.stderr)

    @unittest.skipUnless(OLD, "no Python < 3.11 on this machine")
    def test_loop_guard_stops_a_second_rerun(self):
        for name, folder, module, call, guard in CASES:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                r = probe(tmp, folder, module, call, OLD, HOOK_PYTHON=sys.executable, **{guard: "1"})
                self.assertEqual(r.stdout.strip(), "ran False", r.stderr)

    @unittest.skipUnless(OLD, "no Python < 3.11 on this machine")
    def test_no_new_python_warns_and_carries_on(self):
        for name, folder, module, call, _ in CASES:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp) / name
                d.mkdir()
                src = (folder / f"{module}.py").read_text(encoding="utf-8")
                src = src.replace('("/opt/homebrew/bin", "/usr/local/bin")', '("/nonexistent",)')
                (d / f"{module}.py").write_text(src, encoding="utf-8")
                r = probe(tmp, d, module, call, OLD, PATH="/nonexistent")
                self.assertEqual(r.stdout.strip(), "ran False", r.stderr)
                self.assertIn("no Python >= 3.11 was found", r.stderr)

    @unittest.skipUnless(OLD, "no Python < 3.11 on this machine")
    def test_a_real_script_runs_under_an_old_python3(self):
        e = {k: v for k, v in os.environ.items() if k not in ("BIN_PY_REEXEC", "HOOK_PY_REEXEC")}
        e["HOOK_PYTHON"] = sys.executable
        r = subprocess.run([OLD, str(BIN / "doctor"), "--help"], capture_output=True, text=True,
                           cwd=str(ROOT), env=e, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
