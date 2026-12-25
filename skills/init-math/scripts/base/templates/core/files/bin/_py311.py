"""Helper for this folder's Python scripts: they need Python >= 3.11 (tomllib). Not a command.

A script calls `_py311.modern()` before its other imports. When an older `python3` started it
(macOS's /usr/bin/python3 is 3.8 or 3.9; a version manager may put 3.10 first on the path),
it re-runs the script, with the same arguments, under the newest Python >= 3.11 it finds:
env HOOK_PYTHON first, then python3.13/3.12/3.11 on the path, /opt/homebrew/bin,
/usr/local/bin. Env BIN_PY_REEXEC=1 marks the re-run, so it never loops. With none found it
prints one line on stderr and returns (the script then fails as it would have).
hooks/_payload.py and .githooks/pre-commit do the same for hooks and the commit gate.
"""
import os
import sys

NAMES = ("python3.14", "python3.13", "python3.12", "python3.11")
DIRS = ("/opt/homebrew/bin", "/usr/local/bin")


def _version_ok(path):
    import subprocess
    try:
        r = subprocess.run([path, "-c", "import sys; print(int(sys.version_info >= (3, 11)))"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip() == "1"


def candidates():
    """Interpreters to try, best first (shared with the selftest)."""
    import shutil
    cands = [os.environ.get("HOOK_PYTHON", "")]
    cands += [shutil.which(n) or "" for n in NAMES]
    cands += [f"{d}/{n}" for d in DIRS for n in NAMES]
    return [c for c in cands if c and os.path.isfile(c) and os.access(c, os.X_OK)]


def modern():
    if sys.version_info >= (3, 11):
        os.environ.pop("BIN_PY_REEXEC", None)  # so a script this one starts can re-run too
        return
    if os.environ.get("BIN_PY_REEXEC"):
        return
    for c in candidates():
        if _version_ok(c):
            os.environ["BIN_PY_REEXEC"] = "1"
            os.execv(c, [c, sys.argv[0]] + sys.argv[1:])
    print(f"WARNING: {sys.argv[0]} runs under Python {sys.version.split()[0]} and no "
          "Python >= 3.11 was found (set HOOK_PYTHON); it needs Python 3.11", file=sys.stderr)
