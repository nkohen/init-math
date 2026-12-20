"""Selftest for the commit gate: .githooks/pre-commit together with bin/gate-stamp.

Runs real `git commit`s in a temporary repository. Four branches: allow (a commit that
records no finding), trigger (missing, stale, or stamp-without-dispatch reviews refuse),
bypass (GATE_OK=1, refuse = "once"), failure (a broken config fails open, loudly).
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path


def _old_python():
    """A Python < 3.11 on this machine (for the re-run test), or None."""
    for c in ("/usr/bin/python3", *(shutil.which(f"python3.{m}") for m in (10, 9, 8))):
        if not c or not os.path.isfile(c):
            continue
        r = subprocess.run([c, "-c", "import sys; print(sys.version_info >= (3, 11))"],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip() == "False":
            return c
    return None


OLD_PYTHON = _old_python()

BASE = Path(__file__).resolve().parents[2]
PRE_COMMIT = BASE / ".githooks" / "pre-commit"
GATE_STAMP = BASE / "bin" / "gate-stamp"


def load_hook(name="pre_commit_hook"):
    spec = importlib.util.spec_from_loader(
        name, importlib.machinery.SourceFileLoader(name, str(PRE_COMMIT)))
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    return hook


HOOK = load_hook("pre_commit_hook0")

CONFIG = """[gates]
enabled = true
refuse = "{refuse}"

[gates.verdicts]
claim-auditor = ["SOUND"]
proof-referee = ["CLEAN", "CLEAN-MINOR"]
red-team = ["SURVIVED"]
severity-check = ["NO-MAJOR"]

[gates.failing]
severity-check = ["MAJOR-STANDS"]

[gates.overrules]
severity-check = "proof-referee"

[gates.proof]
paths = ["**/*.md", "**/*.tex"]
exclude = ["docs/**"]
gates = ["proof-referee", "claim-auditor"]

[[gates.rules]]
paths = ["wiki/conjectures/C*.md"]
status = ["supported"]
gates = ["claim-auditor", "red-team"]

[[gates.rules]]
paths = ["wiki/conjectures/C*.md"]
status = ["proved"]
unless = '^settled-by:\\s*\\S'
gates = ["claim-auditor", "proof-referee", "red-team"]
last_look = ["claim-auditor"]

[[gates.rules]]
paths = ["wiki/conjectures/C*.md"]
status = ["proved"]
when = '^settled-by:\\s*\\S'
gates = ["claim-auditor"]
"""

CONJ = """---
id: C001
status: {status}
---
# C001: every graph in the family has a perfect matching
"""

KR = """---
object: perfect matchings
ids: none
---
# Perfect matchings

## Results

### R1. Every graph in the family has a perfect matching
- **kind:** proved
- **scope:** the family, all n
- **source:** Hall, Matchings, 1935 . Theorem 2 . accessed 2026-11-22
- **read:** {read}
{extra}
### {head}R2. A weaker statement
- **kind:** observed
- **read:** firsthand
"""

NOTE = """# Notes

Lemma 1. The sum of the degrees is even.

Proof. Each edge contributes 2 to the sum. ∎

Afterword: more examples to come.
"""


RELEASE_RULE = """
[[gates.rules]]
paths = ["writeups/*/README.md"]
status = ["release", "submitted"]
require_on = "root"
gates = ["provenance", "expositor", "cold-reader"]
"""

# The pipeline rule: a README naming a spine also needs the structure-editor.
SPINE_RULE = """
[[gates.rules]]
paths = ["writeups/*/README.md"]
status = ["release", "submitted"]
when = '^spine:\\s*[^\\s#]'
require_on = "root"
gates = ["structure-editor"]
"""

PAPER_README = """---
status: {status}        # draft | release | submitted | superseded
root: {root}
pages:
---
# Steady flows

## Goals

Show there is one flow.
"""

# What the project fragment ships for the literature module: records under wiki/raw/ are outside
# the proof check (the config below leaves `exclude` out, so the hook's own default list applies)
# and a record that is not a full-text copy gets one transcription review per version.
RAW_RULE = """
[[gates.rules]]
paths = ["wiki/raw/**"]
exclude = ["wiki/raw/_index.md", "wiki/raw/local/**"]
unless = '^kind:\\s*text\\b'
gates = ["claim-auditor"]
"""

RECORD = """---
title: A flow paper
source: arXiv 2401.00001v2
kind: pointer
---
Quoted statements, by number.

**Lemma 2.** If x is steady then x is flat.

*Proof.* Differentiate twice. Since the second derivative is negative, x is flat. ∎
"""

SKETCH = """# Notes on flows

An idea for later, no result stated.

Proof. Differentiate twice; the second derivative is negative. ∎

Afterword: more to come.
"""

PAPER_TEX = "\\documentclass{article}\n\\begin{document}\nWe study one flow.\n\\end{document}\n"

# A proof note with a header, prose, one stated result and its proof: the referee's stamp is
# keyed to the statement and the proof, the other reviewers' to the whole file.
PROOF_NOTE = """---
title: Degree sums
updated: 2026-01-01
---
# Degree sums

Why this matters: the counting argument uses it.

**Lemma 2.** In every finite graph the sum of the degrees is even.

*Proof.* Each edge contributes 2 to the sum. ∎

Afterword: more examples to come.
"""
HEADER_EDIT = PROOF_NOTE.replace("updated: 2026-01-01", "updated: 2026-01-02")
# a main theorem is marked in the frontmatter (`role: main`)
MAIN_NOTE = PROOF_NOTE.replace("updated: 2026-01-01\n", "updated: 2026-01-01\nrole: main\n").replace(
    "**Lemma 2.**", "**Theorem 1.**")


@unittest.skipUnless(shutil.which("git"), "git not installed")
class CommitGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("GIT_") and k not in (
                        "GATE_OK", "HOOKS_QUIET", "CODEX_THREAD_ID", "CODEX_SESSION_ID",
                        "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")}
        self.env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                         "GATE_STAMP_TRANSCRIPTS": str(self.root / "no-transcripts")})
        self.git("init", "-q")
        for k, v in (("user.name", "Test"), ("user.email", "test@example.org"),
                     ("commit.gpgsign", "false")):
            self.git("config", k, v)
        (self.root / ".githooks").mkdir()
        shutil.copy2(PRE_COMMIT, self.root / ".githooks" / "pre-commit")
        (self.root / "bin").mkdir()
        shutil.copy2(GATE_STAMP, self.root / "bin" / "gate-stamp")
        (self.root / "wiki" / "conjectures").mkdir(parents=True)
        self.conj = self.root / "wiki" / "conjectures" / "C001-matching.md"
        self.conj.write_text(CONJ.format(status="open"))
        self.note = self.root / "wiki" / "note.md"
        self.note.write_text(NOTE)
        self.config("always")
        self.git("add", "-A")
        # like a new project: the first commit is made before the gate is switched on
        self.assertEqual(self.commit("initial").returncode, 0)
        self.git("config", "core.hooksPath", ".githooks")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, env=None):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True,
                              env=env or self.env, timeout=60)

    def commit(self, msg, *paths, env=None):
        args = ["commit", "-q", "-m", msg] + (["--", *paths] if paths else [])
        return self.git(*args, env=env)

    def config(self, refuse):
        (self.root / "project.toml").write_text(CONFIG.format(refuse=refuse))

    def dispatch(self, gate, rel, ts=None):
        """A dispatch row as hooks/gate-dispatch-log.py writes it (the statement-and-proof key
        too, for a gate keyed to it), at `ts` (default: now)."""
        blob = self.git("hash-object", "--", rel).stdout.strip()
        d = self.root / ".gates"
        d.mkdir(exist_ok=True)
        self.n_sent = getattr(self, "n_sent", 0) + 1
        row = {"id": f"{gate}-{blob[:8]}-{self.n_sent}", "gate": gate, "path": rel, "blob": blob,
               "ts": ts or time.strftime("%Y-%m-%dT%H:%M:%S")}
        key = getattr(HOOK, "dispatch_key", None)
        if key and key(self.root, gate, rel):
            row["pkey"] = key(self.root, gate, rel)
        with open(d / "dispatches.jsonl", "a") as f:
            line = json.dumps(row)
            f.write(line + "\n" + line + "\n")  # duplicated, as a union merge may leave it

    def last_stamp_ts(self):
        rows = [json.loads(x) for x in (self.root / ".gates" / "stamps.jsonl").read_text().splitlines()]
        return rows[-1]["ts"]

    @staticmethod
    def later(ts, seconds=1):
        t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S") + timedelta(seconds=seconds)
        return t.strftime("%Y-%m-%dT%H:%M:%S")

    def stamp(self, gate, rel, verdict, kind="review", text=None):
        ex = self.root / "excerpt.txt"
        ex.write_text(text or f"Verdict: {verdict}\nChecked all claims and steps against the cited text.\n")
        return subprocess.run([sys.executable, str(self.root / "bin" / "gate-stamp"), "--kind", kind,
                               gate, rel, verdict, str(ex)], cwd=self.root, capture_output=True,
                              text=True, env=self.env, timeout=60)

    def flip(self):
        self.conj.write_text(CONJ.format(status="supported"))
        self.git("add", "--", str(self.conj))
        return "wiki/conjectures/C001-matching.md"

    def test_warns_when_harness_hooks_never_ran(self):
        """Committed work but no harness hook ever ran: warn, never refuse; quiet once one has."""
        (self.root / "README.md").write_text("hello\n")
        self.git("add", "README.md")
        r = self.commit("readme")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("never run this project's hooks", r.stderr)
        state = self.root / "logs" / "state"
        state.mkdir(parents=True)
        (state / "harness-hooks-seen").write_text("codex 2026-10-22T10:00:00\n")
        (self.root / "README.md").write_text("hello again\n")
        self.git("add", "README.md")
        r = self.commit("readme 2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("never run", r.stderr)

    def commit_readme(self, text, session=None):
        (self.root / "README.md").write_text(text)
        self.git("add", "README.md")
        env = dict(self.env)
        if session:
            env["CODEX_THREAD_ID"] = session
        r = self.commit(text.strip(), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_warns_about_manuscripts_in_scratch(self):
        (self.root / ".gitignore").write_text("scratch/\n")
        (self.root / "scratch").mkdir()
        (self.root / "scratch" / "brief.md").write_text("throwaway\n")
        (self.root / "scratch" / "old.py").write_text("print(1)\n")
        os.utime(self.root / "scratch" / "old.py", (1, 1))  # untouched for years: not a manuscript
        r = self.commit_readme("hello\n")
        self.assertNotIn("scratch/ folders", r.stderr)  # a fresh throwaway is fine
        (self.root / "scratch" / "paper.tex").write_text("\\documentclass{article}\n")
        r = self.commit_readme("hello again\n")
        self.assertIn("scratch/paper.tex", r.stderr)
        self.assertIn("1 file(s)", r.stderr)
        self.assertNotIn("old.py", r.stderr)

    def test_scratch_warning_counts_no_briefs(self):
        # Briefs live in scratch by design: 40 of them and one stray .tex count as one file.
        (self.root / ".gitignore").write_text("scratch/\n")
        (self.root / "scratch" / "briefs").mkdir(parents=True)
        for i in range(40):
            (self.root / "scratch" / "briefs" / f"b{i}.md").write_text("Lemma 1. X.\n\nProof. Y.\n")
            (self.root / "scratch" / f"w{i}-brief.md").write_text("Theorem 2. X.\n")
            (self.root / "scratch" / f"w{i}-task.md").write_text("Proof. Y.\n")
        (self.root / "scratch" / "stray.tex").write_text("\\documentclass{article}\n")
        (self.root / "scratch" / "proof-notes.md").write_text("Lemma 1. X.\n\nProof. Y.\n")
        (self.root / "scratch" / "chat.md").write_text("the proof is left open\n")
        r = self.commit_readme("hello\n")
        self.assertIn("2 file(s) in git-ignored scratch/", r.stderr)
        self.assertIn("scratch/stray.tex", r.stderr)
        self.assertIn("scratch/proof-notes.md", r.stderr)
        self.assertNotIn("brief", r.stderr)
        self.assertNotIn("chat.md", r.stderr)

    def test_scratch_warning_shows_once_per_session(self):
        (self.root / ".gitignore").write_text("scratch/\n")
        (self.root / "scratch").mkdir()
        (self.root / "scratch" / "paper.tex").write_text("\\documentclass{article}\n")
        shown = "file(s) in git-ignored scratch/"
        self.assertIn(shown, self.commit_readme("one\n", session="s-1").stderr)
        self.assertNotIn(shown, self.commit_readme("two\n", session="s-1").stderr)
        self.assertNotIn(shown, self.commit_readme("three\n", session="s-1").stderr)
        self.assertIn(shown, self.commit_readme("four\n", session="s-2").stderr)  # a new session
        self.assertNotIn(shown, self.commit_readme("five\n", session="s-2").stderr)
        # with no session id: at most once a day
        self.assertIn(shown, self.commit_readme("six\n").stderr)
        self.assertNotIn(shown, self.commit_readme("seven\n").stderr)

    def test_shows_several_active_questions_warning(self):
        qc = self.root / "bin" / "question-check"
        qc.write_text("#!/bin/sh\necho 'WARN 2 questions are active (Q001, Q002): ...'\n"
                      "echo 'WARN Q001: active, but no conjecture links it yet'\n")
        qc.chmod(0o755)
        (self.root / "README.md").write_text("hello\n")
        self.git("add", "README.md")
        r = self.commit("readme")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 questions are active", r.stderr)
        self.assertNotIn("no conjecture links", r.stderr)

    def test_shows_ledger_flags_without_enforcing(self):
        # A project with the attempt ledger: its flags and lint problems are shown, the commit
        # still goes through.
        tool = self.root / "bin" / "attempts"
        tool.write_text("#!/bin/sh\nif [ \"$1\" = --gate ]; then echo 'FLAG: X001 needs a look'; exit 0; fi\n"
                        "echo 'L001-x.md: a record problem'; echo 'summary line'; exit 1\n")
        tool.chmod(0o755)
        (self.root / "README.md").write_text("hello again\n")
        self.git("add", "README.md")
        r = self.commit("readme")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("FLAG: X001 needs a look", r.stderr)
        self.assertIn("a record problem", r.stderr)
        self.assertNotIn("summary line", r.stderr)

    def promoted_with_stamps(self, text):
        """Write a conjecture at `supported` (or proved) with the reviews stamped, then commit."""
        self.conj.write_text(text)
        self.git("add", "--", str(self.conj))
        rel = "wiki/conjectures/C001-matching.md"
        for gate, verdict in (("claim-auditor", "SOUND"), ("red-team", "SURVIVED"), ("proof-referee", "CLEAN")):
            self.dispatch(gate, rel)
            self.stamp(gate, rel, verdict)
        self.stamp("claim-auditor", rel, "SOUND", "last-look")
        return self.commit("promote")

    def test_argued_only_support_needs_the_owner(self):
        # A status above weakly-supported resting only on argued
        # evidence is refused unless the owner's decision is recorded.
        argued = (CONJ.format(status="supported") + "\n## Evidence\n"
                  "- 2026-01-01 · heuristic count · the density argument\n"
                  "  argued: heuristic — work/x/argument.md\n")
        r = self.promoted_with_stamps(argued)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rests only on argued evidence", r.stderr)
        r = self.promoted_with_stamps(argued + "owner-override: 2026-01-02 Ada: mark it supported\n")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_proved_with_an_open_assumption_is_conditional(self):
        text = (CONJ.format(status="proved") + "\n@assumes: C009 — the lift — argued (moral)\n"
                "\n## Evidence\n- 2026-01-01 · proof · work/x/proof.md\n")
        r = self.promoted_with_stamps(text)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the proof is conditional", r.stderr)
        r = self.promoted_with_stamps(text.replace("\n## Evidence", "conditional-on: C009 (the lift)\n## Evidence"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_shows_hedge_scan_findings_without_enforcing(self):
        tool = self.root / "bin" / "hedge-scan"
        tool.write_text("import sys\nprint('hedge-scan --diff: note.md: removed hedge heuristically')\n")
        tool.chmod(0o755)
        (self.root / "README.md").write_text("plain\n")
        self.git("add", "README.md")
        r = self.commit("readme")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("commit gate: hedge-scan --diff: note.md: removed hedge", r.stderr)

    def test_pure_move_needs_no_review(self):
        """Moving a file with a proof, content unchanged, records no finding; a move with an
        edit inside the proof still needs its reviews."""
        (self.root / "work" / "graphs").mkdir(parents=True)
        self.git("mv", "wiki/note.md", "work/graphs/note.md")
        r = self.commit("move the note")
        self.assertEqual(r.returncode, 0, r.stderr)
        moved = self.root / "work" / "graphs" / "note.md"
        self.git("mv", "work/graphs/note.md", "work/note.md")
        (self.root / "work" / "note.md").write_text(NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "-A")
        r = self.commit("move and edit the proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("proof-referee", r.stderr)
        self.assertFalse(moved.exists())

    # 1. allow: commits that record no finding
    def test_allow(self):
        (self.root / "README.md").write_text("hello\n")
        self.git("add", "README.md")
        self.assertEqual(self.commit("readme").returncode, 0)
        self.conj.write_text(CONJ.format(status="testing"))
        self.git("add", "-A")
        self.assertEqual(self.commit("start testing").returncode, 0)
        self.note.write_text(NOTE.replace("more examples", "two more examples"))
        self.git("add", "-A")
        r = self.commit("edit outside the proof")
        self.assertEqual(r.returncode, 0, r.stderr)

    # 2. trigger: missing, stale, and stamp-without-dispatch reviews refuse
    @unittest.skipUnless(OLD_PYTHON, "no Python < 3.11 on this machine")
    def test_old_python_first_on_path_still_refuses(self):
        # git starts the gate with the first python3 on the path; with an old one first, the
        # gate must re-run itself under a newer Python and refuse, not skip and let it through
        self.flip()
        with tempfile.TemporaryDirectory() as shim:
            os.symlink(OLD_PYTHON, os.path.join(shim, "python3"))
            env = dict(self.env, PATH=shim + os.pathsep + self.env.get("PATH", ""),
                       HOOK_PYTHON=sys.executable)
            env.pop("HOOK_PY_REEXEC", None)
            r = self.commit("promote", env=env)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("needs a passing claim-auditor review", r.stderr)

    def test_trigger(self):
        rel = self.flip()
        r = self.commit("promote")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs a passing claim-auditor review", r.stderr)
        self.assertIn("red-team", r.stderr)
        # a stamp is refused until the gate was dispatched on this content
        self.assertNotEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        for gate, verdict in (("claim-auditor", "SOUND"), ("red-team", "SURVIVED")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("promote")
        self.assertEqual(r.returncode, 0, r.stderr)
        # a proof edit; reviewed, then edited again: stale
        self.note.write_text(NOTE.replace("contributes 2", "contributes exactly 2"))
        for gate, verdict in (("proof-referee", "CLEAN"), ("claim-auditor", "SOUND")):
            self.dispatch(gate, "wiki/note.md")
            self.assertEqual(self.stamp(gate, "wiki/note.md", verdict).returncode, 0)
        self.note.write_text(NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "-A")
        r = self.commit("tweak proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("stale", r.stderr)
        # a stamp row with no dispatch row (written by hand)
        blob = self.git("hash-object", "--", "wiki/note.md").stdout.strip()
        with open(self.root / ".gates" / "stamps.jsonl", "a") as f:
            for g in ("proof-referee", "claim-auditor"):
                f.write(json.dumps({"id": g + "x", "gate": g, "path": "wiki/note.md",
                                    "blob": blob, "verdict": "CLEAN" if g[0] == "p" else "SOUND"}) + "\n")
        r = self.commit("tweak proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no matching dispatch", r.stderr)

    # 2a. a failing verdict is recorded but never satisfies the gate
    def test_failing_row_does_not_satisfy(self):
        rel = self.flip()
        self.dispatch("claim-auditor", rel)
        self.dispatch("red-team", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "OVER-CLAIMED").returncode, 0)
        self.assertEqual(self.stamp("red-team", rel, "SURVIVED").returncode, 0)
        r = self.commit("promote")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs a passing claim-auditor review", r.stderr)

    # 2a''. a failing claim-auditor reply whose every issue is minor is recorded as passing
    # ([gates] minors_only_pass); one with a major issue is not
    def test_minors_only_auditor_reply_passes_the_gate(self):
        rel = self.flip()
        self.dispatch("claim-auditor", rel, ts="2026-01-01T00:00:00")
        self.dispatch("red-team", rel)
        self.assertEqual(self.stamp("red-team", rel, "SURVIVED").returncode, 0)
        reply = ("Reviewed: {rel}\n\n**Verdict: OVER-CLAIMED.** Every issue is minor; none is "
                 "major.\n\n1. **l.5, the status line** — {sev}. It omits the range checked.\n"
                 "   - Fix: add \"for n < 50\".\n2. **l.9, a citation** (minor). The page number "
                 "is missing.\n")
        r = self.stamp("claim-auditor", rel, "OVER-CLAIMED",
                       text=reply.format(rel=rel, sev="major").replace("none is major", "one is major"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not passing", r.stdout)
        r = self.commit("promote")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs a passing claim-auditor review", r.stderr)
        self.dispatch("claim-auditor", rel, ts=self.later(self.last_stamp_ts()))
        r = self.stamp("claim-auditor", rel, "OVER-CLAIMED", text=reply.format(rel=rel, sev="minor"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("recorded as passing", r.stdout)
        self.assertIn("held: 2 minor point(s)", r.stdout)
        row = json.loads((self.root / ".gates" / "stamps.jsonl").read_text().splitlines()[-1])
        self.assertEqual((row["verdict"], row["pass"], row.get("minors_only")), ("OVER-CLAIMED", True, True))
        r = self.commit("promote")
        self.assertEqual(r.returncode, 0, r.stderr)

    # 2a'. a failing referee review counts as passed only when the severity-check passed the
    # same content
    def test_overruled_review(self):
        rel = "wiki/note.md"
        self.note.write_text(NOTE.replace("contributes 2", "contributes exactly 2"))
        self.git("add", "-A")
        for gate in ("proof-referee", "claim-auditor", "severity-check"):
            self.dispatch(gate, rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        self.assertEqual(self.stamp("severity-check", rel, "NO-MAJOR").returncode, 0)
        r = self.commit("proof")
        self.assertNotEqual(r.returncode, 0)  # no failing referee review to overrule
        self.assertIn("needs a passing proof-referee review", r.stderr)
        self.assertEqual(self.stamp("proof-referee", rel, "NEEDS-WORK").returncode, 0)
        # An earlier severity-check NO-MAJOR does not pre-overrule a newer NEEDS-WORK.
        r = self.commit("proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs a passing proof-referee review", r.stderr)
        # Stamping severity-check NO-MAJOR after NEEDS-WORK overrules it.
        self.assertEqual(self.stamp("severity-check", rel, "NO-MAJOR").returncode, 0)
        check = [sys.executable, str(self.root / "bin" / "gate-stamp"), "--check", "proof-referee", rel]
        self.assertEqual(subprocess.run(check, cwd=self.root, env=self.env).returncode, 0)
        r = self.commit("proof")
        self.assertEqual(r.returncode, 0, r.stderr)
        # A subsequent MAJOR-STANDS invalidates the prior NO-MAJOR on the same content.
        self.note.write_text(NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "-A")
        for gate in ("proof-referee", "claim-auditor", "severity-check"):
            self.dispatch(gate, rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        self.assertEqual(self.stamp("proof-referee", rel, "NEEDS-WORK").returncode, 0)
        self.assertEqual(self.stamp("severity-check", rel, "NO-MAJOR").returncode, 0)
        self.assertEqual(self.stamp("severity-check", rel, "MAJOR-STANDS").returncode, 0)
        r = self.commit("proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("proof-referee", r.stderr)

    def test_later_fail_invalidates_prior_pass(self):
        rel = "wiki/note.md"
        self.note.write_text(NOTE.replace("contributes 2", "contributes two"))
        self.git("add", "-A")
        for gate, verdict in (("claim-auditor", "SOUND"), ("proof-referee", "CLEAN")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        self.assertEqual(self.stamp("proof-referee", rel, "NEEDS-WORK").returncode, 0)
        r = self.commit("later fail after pass")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("proof-referee", r.stderr)

    # 2b. `git commit -- <paths>` checks the paths being committed, not other staged files
    def test_pathspec_commit(self):
        rel = self.flip()
        (self.root / "other.md").write_text("unrelated\n")
        self.git("add", "other.md")
        r = self.commit("other only", "other.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.commit("promote", rel)
        self.assertNotEqual(r.returncode, 0)
        for gate, verdict in (("claim-auditor", "SOUND"), ("red-team", "SURVIVED")):
            self.dispatch(gate, rel)
            self.stamp(gate, rel, verdict)
        r = self.commit("promote", rel)
        self.assertEqual(r.returncode, 0, r.stderr)

    # 2c. proved by citation (a `settled-by:` line) needs only the claim-auditor
    def test_settled_by(self):
        rel = "wiki/conjectures/C001-matching.md"
        self.conj.write_text(CONJ.format(status="proved"))
        self.git("add", "--", str(self.conj))
        r = self.commit("proved, no citation")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("proof-referee", r.stderr)
        self.assertIn("red-team", r.stderr)
        self.assertIn("needs a passing claim-auditor last look", r.stderr)
        self.known("hall.md", "firsthand")
        self.conj.write_text(CONJ.format(status="proved") + "settled-by: known-results/hall.md#R1\n")
        self.git("add", "--", str(self.conj))
        r = self.commit("proved by citation")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("proof-referee", r.stderr)
        self.assertNotIn("red-team", r.stderr)
        self.assertNotIn("last look", r.stderr)
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        r = self.commit("proved by citation")
        self.assertEqual(r.returncode, 0, r.stderr)

    def known(self, name, read, extra="", head=""):
        d = self.root / "wiki" / "known-results"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(KR.format(read=read, extra=extra, head=head))
        self.git("add", "--", str(d / name))

    def settle(self, line):
        self.conj.write_text(CONJ.format(status="proved") + line + "\n")
        self.git("add", "--", str(self.conj))
        rel = "wiki/conjectures/C001-matching.md"
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        return self.commit("proved by citation")

    # 2c'. the target of `settled-by:` is checked: it must exist and be a proved result that
    # was read firsthand or corroborated, not retired, and stated by its source's author
    def test_settled_by_target(self):
        r = self.settle("settled-by: known-results/nope.md")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("names no known-results file", r.stderr)
        self.known("hall.md", "checked (by hand)")
        r = self.settle("settled-by: known-results/hall.md#R1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not settle it", r.stderr)
        self.known("hall.md", "firsthand", extra="- **polarity:** claimed\n")
        r = self.settle("settled-by: known-results/hall.md#R1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("polarity", r.stderr)
        self.known("hall.md", "firsthand", head="SUPERSEDED 2026-11-01: ")
        r = self.settle("settled-by: known-results/hall.md#R2")
        self.assertNotEqual(r.returncode, 0)  # R2 is only observed
        self.assertIn("does not settle it", r.stderr)
        r = self.settle("settled-by: known-results/hall.md#R9")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("names no entry R9", r.stderr)
        self.known("hall.md", "firsthand not possible (paywalled)", extra="- **polarity:** stated\n")
        r = self.settle("settled-by: known-results/hall.md#R1")
        self.assertNotEqual(r.returncode, 0)  # a qualifier that takes the reading back
        self.assertIn("does not settle it", r.stderr)
        self.known("hall.md", "firsthand, in the extraction", extra="- **polarity:** stated\n")
        r = self.settle("settled-by: known-results/hall.md#R1")
        self.assertEqual(r.returncode, 0, r.stderr)  # the same reading as bin/wiki-check --fill
        self.known("hall.md", "corroborated (A; B)", extra="- **polarity:** stated\n")
        r = self.settle("settled-by: known-results/hall.md#R1")
        self.assertEqual(r.returncode, 0, r.stderr)
        # Missing #R<n> on a multi-entry file is refused.
        r = self.settle("settled-by: known-results/hall.md")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("#R<n>", r.stderr)
        # Untracked known-results targets are refused (must be staged or at HEAD).
        (self.root / "wiki" / "known-results" / "untracked.md").write_text(KR.format(
            read="firsthand", extra="- **polarity:** stated\n", head=""))
        r = self.settle("settled-by: known-results/untracked.md#R1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("untracked", r.stderr)

    # 2d. a last look never stands in for a review; `proved` by our own proof needs one
    def test_last_look(self):
        rel = self.flip()
        self.dispatch("claim-auditor", rel)
        self.dispatch("red-team", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND", "last-look").returncode, 0)
        self.assertEqual(self.stamp("red-team", rel, "SURVIVED", "exchange").returncode, 0)
        r = self.commit("promote")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs a passing claim-auditor review", r.stderr)
        self.assertNotIn("red-team", r.stderr)
        self.assertNotIn("last look", r.stderr)
        self.conj.write_text(CONJ.format(status="proved"))
        self.git("add", "--", str(self.conj))
        for gate, verdict in (("claim-auditor", "SOUND"), ("proof-referee", "CLEAN"),
                              ("red-team", "SURVIVED")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("proved")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("claim-auditor last look is stale", r.stderr)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND", "last-look").returncode, 0)
        r = self.commit("proved")
        self.assertEqual(r.returncode, 0, r.stderr)

    # 3. bypass: GATE_OK=1 is logged; refuse = "once" lets an identical retry through
    def test_bypass(self):
        self.flip()
        r = self.commit("promote", env={**self.env, "GATE_OK": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [json.loads(x) for x in
                (self.root / "logs" / "feedback.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["kind"], "bypass")
        self.config("once")
        self.note.write_text(NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "-A")
        self.assertNotEqual(self.commit("proof").returncode, 0)
        self.assertEqual(self.commit("proof").returncode, 0)

    # 3b. a failing bin/question-check refuses the commit
    def test_question_check(self):
        qc = self.root / "bin" / "question-check"
        qc.write_text("#!/bin/sh\necho 'FAIL Q001 active with empty activated-by'\nexit 1\n")
        qc.chmod(0o755)
        (self.root / "README.md").write_text("hello\n")
        self.git("add", "README.md")
        r = self.commit("readme")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("activated-by", r.stderr)

    # a binary file (a PDF) staged under a status rule: refused with a message, not a crash
    def paper(self, status, root="paper.tex"):
        """A paper home: writeups/flows/README.md (frontmatter status and root) and its root
        file; the reader reviewers' verdicts and the release rule in project.toml."""
        cfg = CONFIG.format(refuse="always").replace(
            'severity-check = ["NO-MAJOR"]\n',
            'severity-check = ["NO-MAJOR"]\ncold-reader = ["SELF-CONTAINED"]\n'
            'expositor = ["READER-READY"]\nprovenance = ["ATTRIBUTION-CLEAN"]\n', 1)
        (self.root / "project.toml").write_text(cfg + RELEASE_RULE)
        d = self.root / "writeups" / "flows"
        d.mkdir(parents=True, exist_ok=True)
        (d / "README.md").write_text(PAPER_README.format(status=status, root=root))
        if not (d / "paper.tex").exists():
            (d / "paper.tex").write_text(PAPER_TEX)
        self.git("add", "-A")

    def test_reader_reviews_required_only_at_release(self):
        """The reader chain is required when a paper's README is set to release, on the root
        file the README names, at its current content; never on a draft's edits."""
        self.paper("draft")
        r = self.commit("start the paper")
        self.assertEqual(r.returncode, 0, r.stderr)
        tex = self.root / "writeups" / "flows" / "paper.tex"
        tex.write_text(PAPER_TEX.replace("one flow", "one steady flow"))
        self.git("add", "-A")
        r = self.commit("edit the draft")
        self.assertEqual(r.returncode, 0, r.stderr)   # a draft: no reader reviews
        self.paper("release")
        r = self.commit("release")
        self.assertNotEqual(r.returncode, 0)
        rel = "writeups/flows/paper.tex"
        for gate in ("provenance", "expositor", "cold-reader"):
            self.assertIn(f"{rel}: needs a passing {gate} review", r.stderr)
        self.assertIn("writeups/flows/README.md status draft -> release", r.stderr)
        self.assertNotIn("README.md: needs", r.stderr)  # not on the README itself
        for gate, verdict in (("provenance", "ATTRIBUTION-CLEAN"), ("expositor", "READER-READY")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("release")
        self.assertNotEqual(r.returncode, 0)   # the cold-reader is still missing
        self.assertIn("cold-reader", r.stderr)
        self.assertNotIn("expositor", r.stderr)
        # the root file edited after review, in the same commit: its stamps are stale
        tex.write_text(PAPER_TEX.replace("one flow", "one slow flow"))
        self.git("add", "-A")
        r = self.commit("release")
        self.assertIn(f"{rel}: expositor stamp is stale", r.stderr)
        for gate, verdict in (("provenance", "ATTRIBUTION-CLEAN"), ("expositor", "READER-READY"),
                              ("cold-reader", "SELF-CONTAINED")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("release")
        self.assertEqual(r.returncode, 0, r.stderr)
        # status unchanged afterwards: no new requirement
        (self.root / "writeups" / "flows" / "README.md").write_text(
            PAPER_README.format(status="release", root="paper.tex") + "More goals.\n")
        self.git("add", "-A")
        self.assertEqual(self.commit("goals").returncode, 0)

    def test_spine_adds_the_structure_editor_at_release(self):
        """A paper whose README names a spine (`spine: spine.md`) needs the structure-editor on
        its root file at release, besides the reader reviewers; an empty `spine:` line (the
        template's, with only a comment) does not."""
        self.paper("draft")
        self.assertEqual(self.commit("start the paper").returncode, 0)
        cfg = (self.root / "project.toml").read_text().replace(
            'provenance = ["ATTRIBUTION-CLEAN"]\n', 'provenance = ["ATTRIBUTION-CLEAN"]\n'
            'structure-editor = ["ON-SPINE", "ON-SPINE-MINOR"]\n', 1)
        (self.root / "project.toml").write_text(cfg + SPINE_RULE)
        readme = self.root / "writeups" / "flows" / "README.md"
        readme.write_text(PAPER_README.format(status="release", root="paper.tex").replace(
            "pages:\n", "pages:\nspine:          # the approved spine, if any\n"))
        self.git("add", "-A")
        r = self.commit("release")
        rel = "writeups/flows/paper.tex"
        self.assertIn(f"{rel}: needs a passing expositor review", r.stderr)
        self.assertNotIn("structure-editor", r.stderr)
        readme.write_text(PAPER_README.format(status="release", root="paper.tex").replace(
            "pages:\n", "pages:\nspine: spine.md\n"))
        self.git("add", "-A")
        r = self.commit("release")
        self.assertIn(f"{rel}: needs a passing structure-editor review", r.stderr)
        for gate, verdict in (("provenance", "ATTRIBUTION-CLEAN"), ("expositor", "READER-READY"),
                              ("cold-reader", "SELF-CONTAINED"), ("structure-editor", "ON-SPINE-MINOR")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("release")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_release_names_a_missing_root(self):
        self.paper("draft")
        self.assertEqual(self.commit("start the paper").returncode, 0)
        self.paper("release", root="main.tex")
        r = self.commit("release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("`root: main.tex` names writeups/flows/main.tex, which is not in git", r.stderr)
        self.assertNotIn("crashed", r.stderr)

    def test_cut_proof_needs_no_review(self):
        """A proof the owner asked to remove, kept under writeups/<paper>/cut/, records no
        finding: the default proof excludes and a configured list both skip it."""
        cut = self.root / "writeups" / "flows" / "cut"
        cut.mkdir(parents=True)
        for n, cfg in enumerate((CONFIG.format(refuse="always").replace(
                'exclude = ["docs/**"]', 'exclude = ["docs/**", "writeups/*/cut/**"]'),
                CONFIG.format(refuse="always").replace('exclude = ["docs/**"]\n', ""))):
            (self.root / "project.toml").write_text(cfg)
            (cut / f"old-lemma-{n}.md").write_text(NOTE)
            self.git("add", "-A")
            r = self.commit(f"keep the cut proof {n}")
            self.assertEqual(r.returncode, 0, r.stderr)
        (self.root / "writeups" / "flows" / "kept.md").write_text(NOTE)  # outside cut/: gated
        self.git("add", "-A")
        r = self.commit("a proof beside the paper")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("writeups/flows/kept.md: needs a passing proof-referee review", r.stderr)

    # literature records: outside the proof check; one transcription review per version
    def raw_config(self, extra=RAW_RULE):
        cfg = CONFIG.format(refuse="always").replace('exclude = ["docs/**"]\n', "")
        (self.root / "project.toml").write_text(cfg + extra)

    def write_raw(self, name, text):
        (self.root / "wiki" / "raw").mkdir(parents=True, exist_ok=True)
        (self.root / "wiki" / "raw" / name).write_text(text)
        self.git("add", "-A")
        return f"wiki/raw/{name}"

    def test_proof_in_a_literature_record_does_not_need_the_proof_gate(self):
        self.raw_config()
        rel = self.write_raw("flows-2024.md", RECORD)
        r = self.commit("ingest the flow paper")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("proof-referee", r.stderr)
        self.assertNotIn("proof edited", r.stderr)
        self.assertIn(f"{rel}: needs a passing claim-auditor review", r.stderr)
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        r = self.commit("ingest the flow paper")
        self.assertEqual(r.returncode, 0, r.stderr)   # no referee, no proof gate

    def test_transcription_review_once_per_record_version(self):
        self.raw_config()
        rel = self.write_raw("flows-2024.md", RECORD)
        self.assertNotEqual(self.commit("ingest").returncode, 0)
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        self.assertEqual(self.commit("ingest").returncode, 0)
        # unchanged content never asks again: other commits, the index, a pure move
        (self.root / "wiki" / "raw" / "_index.md").write_text("| flows-2024 | A flow paper |\n")
        (self.root / "README.md").write_text("hello\n")
        self.git("add", "-A")
        r = self.commit("index and readme")
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.root / "wiki" / "raw" / "kept").mkdir()
        self.git("mv", rel, "wiki/raw/kept/flows-2024.md")
        r = self.commit("move the record")
        self.assertEqual(r.returncode, 0, r.stderr)
        # a full-text copy is outside the check; a changed record is a new version, reviewed again
        self.write_raw("whole-paper.md", RECORD.replace("kind: pointer", "kind: text"))
        r = self.commit("ingest a full text")
        self.assertEqual(r.returncode, 0, r.stderr)
        moved = "wiki/raw/kept/flows-2024.md"
        self.write_raw("kept/flows-2024.md", RECORD.replace("steady", "stable"))
        r = self.commit("re-transcribe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{moved}: needs a passing claim-auditor review", r.stderr)
        self.assertNotIn("proof-referee", r.stderr)

    def test_markdown_with_a_proof_but_no_statement_is_not_gated(self):
        (self.root / "wiki" / "sketch.md").write_text(SKETCH)
        self.git("add", "-A")
        self.assertEqual(self.commit("add the sketch").returncode, 0)
        (self.root / "wiki" / "sketch.md").write_text(SKETCH.replace("twice", "three times"))
        self.git("add", "-A")
        r = self.commit("edit the sketch")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("proof-referee", r.stderr)
        # the file starts to state a result: its proof is gated from then on
        stated = SKETCH.replace("Proof.", "**Lemma 2.** The sum is even.\n\nProof.")
        (self.root / "wiki" / "sketch.md").write_text(stated)
        self.git("add", "-A")
        self.assertNotEqual(self.commit("state a lemma").returncode, 0)

    def test_markdown_that_states_a_lemma_is_gated(self):
        text = SKETCH.replace("Proof.", "**Lemma 2.** The sum is even.\n\n*Proof.*")
        (self.root / "wiki" / "stated.md").write_text(text)
        self.git("add", "-A")
        r = self.commit("add the lemma")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("wiki/stated.md: needs a passing proof-referee review", r.stderr)
        for gate, verdict in (("proof-referee", "CLEAN"), ("claim-auditor", "SOUND")):
            self.dispatch(gate, "wiki/stated.md")
            self.assertEqual(self.stamp(gate, "wiki/stated.md", verdict).returncode, 0)
        self.assertEqual(self.commit("add the lemma").returncode, 0)
        # deleting the statement together with a proof line is still a proof edit
        (self.root / "wiki" / "stated.md").write_text(
            text.replace("**Lemma 2.** The sum is even.\n\n", "").replace("Differentiate twice; ", ""))
        self.git("add", "-A")
        r = self.commit("drop the statement")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("proof-referee", r.stderr)

    def test_tex_proof_is_gated_without_a_statement_marker(self):
        tex = "\\documentclass{article}\n\\begin{document}\n\\begin{proof}\nBy induction.\n\\end{proof}\n\\end{document}\n"
        (self.root / "wiki" / "p.tex").write_text(tex)
        self.git("add", "-A")
        r = self.commit("add a tex proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("wiki/p.tex: needs a passing proof-referee review", r.stderr)

    def test_statement_markers_choose_the_markdown_files_that_are_checked(self):
        spec = importlib.util.spec_from_loader(
            "pre_commit_hook2", importlib.machinery.SourceFileLoader("pre_commit_hook2", str(PRE_COMMIT)))
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        marks = hook.STATEMENT_MARKERS
        for text in ("**Lemma 2.** Let x.", "*Lemma 3*", "_Theorem 1.1._ x", "Lemma 1. The sum", "Theorem. X",
                     "Theorem 2.1: X", "- **Theorem (Hall).** X", "## Lemma 3", "### **Proposition 4** (crux)",
                     "Corollary 1 (Hall). X", "\\begin{lemma}", "\\begin{theorem*}",
                     "**Definition 1.** X", "Assumption 2. Y", "**Conjecture 3.** Z", "\\begin{definition}"):
            with self.subTest(statement=text):
                self.assertTrue(hook.states_result("a.md", f"Intro.\n{text}\n", marks))
        for text in ("Proof of Lemma 3.", "**Proof of Lemma 3.** Let x.", "Lemma 3 shows that x.",
                     "The Lemma 2. here", "## Lemmas used", "Proposition 2 is false.", "## Proof of Theorem 2",
                     "\\begin{proof}"):
            with self.subTest(prose=text):
                self.assertFalse(hook.states_result("a.md", f"Intro.\n{text}\n", marks))
        self.assertTrue(hook.states_result("a.tex", "no statement\n", marks))  # .tex: always
        self.assertTrue(hook.states_result("a.md", "no statement\n", []))      # no markers: no requirement

    def test_binary_under_a_status_rule_is_refused(self):
        with (self.root / "project.toml").open("a") as f:
            f.write('\n[[gates.rules]]\npaths = ["**/*.pdf"]\nstatus = ["supported"]\n'
                    'gates = ["claim-auditor"]\n')
        (self.root / "paper.pdf").write_bytes(b"%PDF-1.5\n%\xd0\xd4\xc5\xd8\n\x00")
        self.git("add", "--", "paper.pdf", "project.toml")
        r = self.commit("add the paper")
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("crashed", r.stderr)
        self.assertIn("paper.pdf is a PDF or other non-text file", r.stderr)
        self.assertIn("`exclude`", r.stderr)
        self.assertFalse((self.root / "logs" / "state" / "hook-errors.log").exists())
        # the owner's bypass still works, and logs the refusal
        env = {**self.env, "GATE_OK": "1"}
        self.assertEqual(self.commit("add the paper", env=env).returncode, 0)

    def test_binary_outside_every_status_rule_is_unaffected(self):
        (self.root / "paper.pdf").write_bytes(b"%PDF-1.5\n%\xd0\xd4\xc5\xd8\n\x00")
        self.git("add", "--", "paper.pdf")
        r = self.commit("add the paper")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("crashed", r.stderr)
        self.assertFalse((self.root / "logs" / "state" / "hook-errors.log").exists())

    def test_binary_does_not_hide_an_unreviewed_proof(self):
        with (self.root / "project.toml").open("a") as f:
            f.write('\n[[gates.rules]]\npaths = ["**/*.pdf"]\nstatus = ["supported"]\n'
                    'gates = ["claim-auditor"]\n')
        (self.root / "paper.pdf").write_bytes(b"%PDF-1.5\n\xd0\xd4\x00")
        self.note.write_text(NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "--", "paper.pdf", "project.toml", "wiki/note.md")
        r = self.commit("binary plus proof edit")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("paper.pdf is a PDF or other non-text file", r.stderr)
        self.assertIn("proof-referee", r.stderr)

    # proof detection needs a proof marker, not just a line that starts with the word
    def test_prose_starting_with_proof_is_not_a_proof_block(self):
        text = NOTE.replace("Afterword: more examples to come.",
                            "Proofreading is next.\nProof-of-concept run finished.\n"
                            "Proof that the family is infinite remains open.\n"
                            "Proof of concept runs are listed below.")
        self.note.write_text(text)
        self.git("add", "-A")
        self.assertEqual(self.commit("add prose lines").returncode, 0)
        self.note.write_text(text.replace("is next", "comes next").replace("finished", "done")
                             .replace("remains open", "is missing").replace("listed", "kept"))
        self.git("add", "-A")
        r = self.commit("edit the prose lines")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("proof-referee", r.stderr)

    def test_proof_markers_start_a_proof_block(self):
        spec = importlib.util.spec_from_loader(
            "pre_commit_hook", importlib.machinery.SourceFileLoader("pre_commit_hook", str(PRE_COMMIT)))
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        proof = hook.DEFAULT_PROOF
        for marker in ("Proof.", "Proof:", "Proof", "*Proof.*", "_Proof._", "**Proof.**", "**Proof**.",
                       "\\textit{Proof.}", "\\emph{Proof}.", "\\begin{proof}", "Proof (sketch).",
                       "Proof of Lemma 3.", "Proof of Theorem 2.1:", "Proof of the Main Theorem.",
                       "**Proof of Lemma 3 (continued).**", "Proof of C004.", "  Proof. Indented.",
                       "## Proof", "### Proof of the density estimate", "## Proof (sketch)",
                       "## **Proof of the key step**", "**Proof of the main bound.** Let x be given.",
                       "*Proof of the upper estimate.*", "_Proof of the lower estimate._",
                       "\\textit{Proof of the key inequality.}", "\\emph{Proof of the bound}",
                       "\\textbf{Proof of the main bound.} Let x be given."):
            with self.subTest(marker=marker):
                got = hook.proof_lines(f"Intro.\n{marker}\nbody\n", proof["start"], proof["end"])
                self.assertIn(2, got)
        # Nested Markdown sub-headings stay inside a ## Proof block until level <= 2.
        nested_md = "## Proof\nMain idea.\n### Step 1\nInside step.\n## After\nOutside.\n"
        self.assertEqual(hook.proof_lines(nested_md, proof["start"], proof["end"]), {1, 2, 3, 4})
        # \\begin{proof} stays open across # and □ until \\end{proof}.
        nested_env = "\\begin{proof}\n# inner heading\nhas □ inside\n\\end{proof}\nOutside.\n"
        self.assertEqual(hook.proof_lines(nested_env, proof["start"], proof["end"]), {1, 2, 3, 4})
        for prose in ("Proofreading is next.", "Proof-of-concept run finished.",
                      "Proof that X is open remains to be written.", "Proof of concept runs follow.",
                      "Proofs are in section 2.", "Proof of Lemma 3 remains open.",
                      "## Proofreading notes", "**Proofreading** is next.",
                      "*Proof-of-concept* run finished.", "Proof of the density estimate is next.",
                      "# Introduction"):
            with self.subTest(prose=prose):
                got = hook.proof_lines(f"Intro.\n{prose}\nbody\n", proof["start"], proof["end"])
                self.assertEqual(got, set())

    # gate-stamp: a tie-auditor verdict is not stamped; the refusal says where it goes
    def test_stamp_of_a_tie_auditor_verdict_points_to_the_tie_procedure(self):
        r = self.stamp("tie-auditor", "wiki/note.md", "TIED")
        self.assertEqual(r.returncode, 1)
        self.assertIn("tie-auditor", r.stderr)
        self.assertIn("no stamp", r.stderr)
        self.assertIn("question-ties.md", r.stderr)
        r = self.stamp("no-such-gate", "wiki/note.md", "TIED")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown gate 'no-such-gate'", r.stderr)

    # statement-and-proof keys: the referee's stamp outlives edits to the header and prose
    def stage(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.git("add", "-A")

    def stage_reviewed(self, rel, text, gates=(("proof-referee", "CLEAN"), ("claim-auditor", "SOUND"))):
        self.stage(rel, text)
        for gate, verdict in gates:
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)

    def test_header_and_prose_edits_keep_the_referee_stamp(self):
        rel = "wiki/degrees.md"
        self.stage_reviewed(rel, PROOF_NOTE)
        edited = (HEADER_EDIT.replace("Why this matters", "Why this result matters")
                  .replace("more examples", "two more examples"))
        self.stage(rel, edited)
        r = self.commit("header and prose")
        self.assertNotEqual(r.returncode, 0)   # the claim-auditor's stamp is on the whole file
        self.assertIn(f"{rel}: claim-auditor stamp is stale", r.stderr)
        self.assertNotIn("proof-referee", r.stderr)
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        r = self.commit("header and prose")
        self.assertEqual(r.returncode, 0, r.stderr)
        # bin/gate-stamp agrees: --check, and a referee sent the text before a header edit
        # can be stamped after it
        check = [sys.executable, str(self.root / "bin" / "gate-stamp"), "--check", "proof-referee", rel]
        (self.root / rel).write_text(edited.replace("Afterword", "Postscript"))
        self.assertEqual(subprocess.run(check, cwd=self.root, env=self.env).returncode, 0)
        other = "wiki/other.md"
        self.stage(other, PROOF_NOTE)
        self.dispatch("proof-referee", other)
        self.stage(other, HEADER_EDIT)
        self.assertEqual(self.stamp("proof-referee", other, "CLEAN").returncode, 0)

    def test_statement_or_proof_edit_needs_a_new_referee_review(self):
        rel = "wiki/degrees.md"
        self.stage_reviewed(rel, PROOF_NOTE)
        for what, text in (("statement", HEADER_EDIT.replace("finite graph", "finite multigraph")),
                           ("proof", HEADER_EDIT.replace("contributes 2", "contributes exactly 2"))):
            with self.subTest(edit=what):
                self.stage(rel, text)
                r = self.commit(what)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(f"{rel}: proof-referee stamp is stale", r.stderr)
        self.stage(rel, HEADER_EDIT)
        r = self.commit("header only")
        self.assertNotIn("proof-referee", r.stderr)
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        self.assertEqual(self.commit("header only").returncode, 0)
        # in a later commit, an edit to the statement alone needs the proof reviews again
        self.stage(rel, HEADER_EDIT.replace("finite graph", "finite multigraph"))
        r = self.commit("statement only")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{rel}: proof-referee stamp is stale (statement edited", r.stderr)
        # and prose alone still needs none
        self.stage(rel, HEADER_EDIT.replace("Afterword", "Postscript"))
        r = self.commit("prose only")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_proof_and_prose_edits_keep_the_claim_auditor_stamp(self):
        """The claim-auditor's stamp is keyed to the stated results and the claim lines: a proof
        or plain-prose edit (the referee's minor points applied) leaves it current; an edit to a
        heading, a summary section or a statement does not."""
        rel = "wiki/degrees.md"
        note = PROOF_NOTE.replace("Afterword:", "## Summary\n\nThe degree sum is even.\n\nAfterword:")
        self.stage_reviewed(rel, note)
        self.stage(rel, note.replace("contributes 2", "contributes exactly 2")
                   .replace("Why this matters", "Why this result matters"))
        r = self.commit("proof and prose")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{rel}: proof-referee stamp is stale", r.stderr)
        self.assertNotIn("claim-auditor", r.stderr)
        for what, text in (("heading", note.replace("# Degree sums", "# Degree sums are even")),
                           ("summary", note.replace("sum is even.", "sum is always even.")),
                           ("statement", note.replace("finite graph", "finite multigraph"))):
            with self.subTest(edit=what):
                self.stage(rel, text)
                r = self.commit(what)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(f"{rel}: claim-auditor stamp is stale", r.stderr)
                self.assertIn("a statement or a claim line", r.stderr)
        self.assertTrue(HOOK.dispatch_key(self.root, "claim-auditor", rel).startswith("cl1-"))
        self.assertIsNone(HOOK.dispatch_key(self.root, "red-team", rel))

    def test_whole_file_stamps_from_before_the_key(self):
        """Rows written before stamps carried the statement-and-proof key (no `pkey`) are
        honoured at the exact content they name; after an edit, the referee is asked again
        once, and from then on its stamps carry the key."""
        rel = "wiki/degrees.md"
        self.stage(rel, PROOF_NOTE)

        def old_rows():
            blob = self.git("hash-object", "--", rel).stdout.strip()
            d = self.root / ".gates"
            d.mkdir(exist_ok=True)
            for g, v in (("proof-referee", "CLEAN"), ("claim-auditor", "SOUND")):
                with open(d / "dispatches.jsonl", "a") as f:
                    f.write(json.dumps({"id": f"old-d-{g}-{blob[:8]}", "gate": g, "path": rel,
                                        "blob": blob, "ts": "2026-01-01T00:00:00"}) + "\n")
                with open(d / "stamps.jsonl", "a") as f:
                    f.write(json.dumps({"id": f"old-s-{g}-{blob[:8]}", "gate": g, "path": rel,
                                        "blob": blob, "verdict": v, "pass": True, "kind": "review",
                                        "ts": "2026-01-01T00:00:01"}) + "\n")
        old_rows()
        r = self.commit("reviewed under the old stamps")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.stage(rel, PROOF_NOTE.replace("contributes 2", "adds 2"))
        old_rows()
        self.stage(rel, HEADER_EDIT.replace("contributes 2", "adds 2"))
        r = self.commit("header edit after an old stamp")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{rel}: proof-referee stamp is stale", r.stderr)

    def test_plans_readmes_checkpoints_and_briefs_need_no_review(self):
        """Working documents that record no result are outside the proof check, so they need
        neither the claim-auditor nor the referee; a result beside them still does, and so does
        a promotion."""
        self.raw_config(extra="")   # the hook's default proof excludes
        for rel in ("work/graphs/README.md", "work/graphs/plan.md", "work/graphs/degree-plan.md",
                    "work/graphs/session-checkpoint.md", "work/graphs/scratch/referee-task.md",
                    "work/graphs/referee-brief.md", "work/graphs/owner-summary.md", "work/_index.md",
                    "notes/procedures.md"):
            self.stage(rel, PROOF_NOTE)
        r = self.commit("plans and checkpoints")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.stage("work/graphs/degrees.md", PROOF_NOTE)
        self.flip()
        r = self.commit("a result and a promotion")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("work/graphs/degrees.md: needs a passing claim-auditor review", r.stderr)
        self.assertIn("work/graphs/degrees.md: needs a passing proof-referee review", r.stderr)
        self.assertIn("wiki/conjectures/C001-matching.md: needs a passing claim-auditor review", r.stderr)

    def test_shipped_proof_excludes_cover_working_documents(self):
        shipped = BASE / "project.toml"
        if not shipped.is_file():
            self.skipTest("runs in a rendered project")
        import tomllib
        cfg = tomllib.loads(shipped.read_text()).get("gates", {}).get("proof", {})
        excl = cfg.get("exclude", HOOK.DEFAULT_PROOF["exclude"])
        for rel in ("work/x/README.md", "work/x/plan.md", "work/x/a-plan.md", "work/x/a-checkpoint.md",
                    "work/x/scratch/b.md", "work/x/a-brief.md", "work/x/a-summary.md", "notes/n.md"):
            with self.subTest(path=rel):
                self.assertTrue(HOOK.matches(rel, excl), rel)
        self.assertFalse(HOOK.matches("work/x/degrees.md", excl))

    def test_red_team_on_promotions_and_main_theorems_only(self):
        self.raw_config(extra="")   # the hook's default proof check: `role: main` adds the red-team
        self.stage("wiki/main.md", MAIN_NOTE)
        self.stage("wiki/supporting.md", PROOF_NOTE)
        r = self.commit("a main theorem and a supporting lemma")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("wiki/main.md: needs a passing red-team review", r.stderr)
        self.assertIn("wiki/supporting.md: needs a passing proof-referee review", r.stderr)
        self.assertNotIn("wiki/supporting.md: needs a passing red-team", r.stderr)
        for rel, gates in (("wiki/main.md", ("proof-referee", "claim-auditor", "red-team")),
                           ("wiki/supporting.md", ("proof-referee", "claim-auditor"))):
            for gate in gates:
                self.dispatch(gate, rel)
                verdict = {"proof-referee": "CLEAN", "claim-auditor": "SOUND"}.get(gate, "SURVIVED")
                self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("a main theorem and a supporting lemma")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.flip()
        r = self.commit("promote")
        self.assertIn("needs a passing red-team review", r.stderr)

    # gate-stamp: a pass on text the same reviewer failed needs a newer dispatch (a fresh reviewer)
    def test_pass_after_fail_on_the_same_text_needs_a_fresh_dispatch(self):
        rel = "wiki/degrees.md"
        self.stage(rel, PROOF_NOTE)
        self.dispatch("proof-referee", rel, ts="2026-01-01T00:00:00")
        self.assertEqual(self.stamp("proof-referee", rel, "NEEDS-WORK").returncode, 0)
        failed = self.last_stamp_ts()
        r = self.stamp("proof-referee", rel, "CLEAN")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("fresh", r.stderr)
        # a header edit leaves the referee's text unchanged
        self.stage(rel, HEADER_EDIT)
        self.assertEqual(self.stamp("proof-referee", rel, "CLEAN").returncode, 1)
        self.dispatch("proof-referee", rel, ts=self.later(failed))
        r = self.stamp("proof-referee", rel, "CLEAN")
        self.assertEqual(r.returncode, 0, r.stderr)
        # whole-file reviewers too
        self.dispatch("claim-auditor", rel, ts="2026-01-01T00:00:00")
        self.assertEqual(self.stamp("claim-auditor", rel, "OVER-CLAIMED").returncode, 0)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 1)
        self.dispatch("claim-auditor", rel, ts=self.later(self.last_stamp_ts()))
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        r = self.commit("reviewed twice")
        self.assertEqual(r.returncode, 0, r.stderr)

    # 3f. a fix-check: the same reviewer re-confirming only the minors it listed with a pass
    def test_fix_check_counts_only_after_a_pass_in_the_cycle(self):
        rel = self.flip()
        for gate, verdict in (("claim-auditor", "SOUND"), ("red-team", "SURVIVED")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        self.conj.write_text(CONJ.format(status="supported") + "\nA typo fixed.\n")
        self.git("add", "--", rel)
        self.dispatch("claim-auditor", rel)
        self.dispatch("red-team", rel)
        self.assertEqual(self.stamp("red-team", rel, "SURVIVED").returncode, 0)
        r = self.stamp("claim-auditor", rel, "SOUND", "fix-check")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.commit("promote")
        self.assertEqual(r.returncode, 0, r.stderr)
        # a fix-check with no earlier pass is refused at stamping, and a hand-written one
        # does not satisfy the gate
        self.conj.write_text(CONJ.format(status="open"))
        self.git("add", "--", rel)
        self.commit("demote")
        self.conj.write_text(CONJ.format(status="supported") + "\nAgain.\n")
        self.git("add", "--", rel)
        time.sleep(1.1)  # stamps carry whole seconds: keep the earlier pass before the new cycle
        call = [sys.executable, str(self.root / "bin" / "gate-stamp"), "--new-cycle", rel, "new evidence"]
        self.assertEqual(subprocess.run(call, cwd=self.root, env=self.env, capture_output=True).returncode, 0)
        time.sleep(1.1)
        for gate in ("claim-auditor", "red-team"):
            self.dispatch(gate, rel)
        self.assertEqual(self.stamp("red-team", rel, "SURVIVED").returncode, 0)
        r = self.stamp("claim-auditor", rel, "SOUND", "fix-check")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("fix-check", r.stderr)
        blob = self.git("hash-object", "--", rel).stdout.strip()
        with open(self.root / ".gates" / "stamps.jsonl", "a") as f:
            f.write(json.dumps({"id": "fc-hand", "gate": "claim-auditor", "path": rel, "blob": blob,
                                "verdict": "SOUND", "kind": "fix-check",
                                "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")
        r = self.commit("promote again", rel)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("claim-auditor", r.stderr)

    # 3g. a cycles file gate-stamp created can be named in a path-listed commit
    def test_new_cycles_file_commits_by_path(self):
        call = [sys.executable, str(self.root / "bin" / "gate-stamp"), "--new-cycle", "wiki/note.md",
                "the claim was recorded"]
        self.assertEqual(subprocess.run(call, cwd=self.root, env=self.env, capture_output=True).returncode, 0)
        r = self.commit("cycle", ".gates/cycles.jsonl")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".gates/cycles.jsonl", self.git("ls-files").stdout)

    # 3h. a changed tracked log left out of a path-listed commit is named, never refused
    def test_warns_when_a_changed_log_is_left_out(self):
        log = self.root / "logs" / "events.jsonl"
        log.parent.mkdir(exist_ok=True)
        log.write_text('{"a": 1}\n')
        self.git("add", "--", "logs/events.jsonl")
        self.assertEqual(self.commit("log").returncode, 0)
        log.write_text('{"a": 1}\n{"a": 2}\n')
        (self.root / "README.md").write_text("plain\n")
        self.git("add", "README.md")
        r = self.commit("readme", "README.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("left out of this commit: logs/events.jsonl", r.stderr)
        r = self.commit("log too", "logs/events.jsonl")
        self.assertNotIn("left out", r.stderr)

    # 3i. a Status line that disagrees with the stamps is named, never refused
    def test_status_line_disagreeing_with_the_stamps_warns(self):
        rel = "wiki/note.md"
        self.note.write_text("**Status:** under review\n\n" + NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "--", rel)
        for gate, verdict in (("proof-referee", "CLEAN"), ("claim-auditor", "SOUND")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("reviewed")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Status line '**Status:** under review'", r.stderr)
        self.assertIn("bin/gate-state wiki/note.md", r.stderr)
        self.note.write_text("**Status:** reviewed (claim-auditor, proof-referee)\n\n"
                             + NOTE.replace("contributes 2", "adds 2"))
        self.git("add", "--", rel)
        for gate, verdict in (("proof-referee", "CLEAN"), ("claim-auditor", "SOUND")):
            self.dispatch(gate, rel)
            self.stamp(gate, rel, verdict)
        r = self.commit("status fixed")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Status line", r.stderr)

    # 3j. `argued: none` is no argued claim (hedge-scan reads it the same way)
    def test_argued_none_is_not_argued_evidence(self):
        text = (CONJ.format(status="supported") + "\n## Evidence\n"
                "- 2026-01-01 · exhaustive run · experiments/x/\n  argued: none\n")
        r = self.promoted_with_stamps(text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(HOOK.ARGUED_RE.match("  argued: heuristic — work/x/a.md"))
        self.assertFalse(HOOK.ARGUED_RE.match("  argued: none"))
        self.assertFalse(HOOK.ARGUED_RE.match("- argued: n/a"))

    # 4. failure: a broken config fails open, loudly
    LABEL_RULE = """
[[gates.rules]]
paths = ["work/**/*.md"]
exclude = ["work/*/README.md", "work/TEMPLATE/**"]
changed_when = '(?i)\\[(?:computed|proved)'
gates = ["claim-auditor"]
"""

    def test_labelled_line_in_a_work_note_needs_the_claim_auditor(self):
        """A work note whose added line carries a [computed]/[proved] label needs the
        claim-auditor; an unlabelled edit, an edit away from the label and the work folder's
        README do not."""
        with open(self.root / "project.toml", "a") as f:
            f.write(self.LABEL_RULE)
        wdir = self.root / "work" / "line"
        wdir.mkdir(parents=True)
        rel = "work/line/finding.md"
        note = self.root / rel
        note.write_text("# Finding\n\nPlain text.\n")
        (wdir / "README.md").write_text("# Line\n- the count is 7 [computed]\n")
        self.git("add", "-A")
        r = self.commit("unlabelled note and README")
        self.assertEqual(r.returncode, 0, r.stderr)
        note.write_text("# Finding\n\nPlain text.\nThe count is 42 [Computed: bin/count 9].\n")
        self.git("add", "--", rel)
        r = self.commit("labelled finding")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{rel}: needs a passing claim-auditor review (labelled line 4 changed)", r.stderr)
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        self.git("add", "-A")
        r = self.commit("labelled finding, audited")
        self.assertEqual(r.returncode, 0, r.stderr)
        note.write_text("# Finding\n\nPlain text, reworded.\nThe count is 42 [Computed: bin/count 9].\n")
        self.git("add", "--", rel)
        r = self.commit("edit away from the label")
        self.assertEqual(r.returncode, 0, r.stderr)
        # Nested subdirectories under work/ are also checked.
        deep = "work/line/sub/nested.md"
        (self.root / deep).parent.mkdir(parents=True, exist_ok=True)
        (self.root / deep).write_text("Derived value 9 [computed].\n")
        self.git("add", "--", deep)
        r = self.commit("nested labelled finding")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{deep}: needs a passing claim-auditor review", r.stderr)

    # G7: a stamped result is not undone on an objection alone
    def commit_reviewed(self, rel, text):
        self.stage_reviewed(rel, text)
        r = self.commit("reviewed " + rel)
        self.assertEqual(r.returncode, 0, r.stderr)

    def age_stamps(self, rel, seconds):
        """Move the stamps on `rel` `seconds` into the past (a review made earlier)."""
        f = self.root / ".gates" / "stamps.jsonl"
        rows = [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        for row in rows:
            if row.get("path") == rel:
                row["ts"] = self.later(row["ts"], -seconds)
        f.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_deleting_a_stamped_proof_needs_cited_evidence(self):
        rel = "wiki/degrees.md"
        self.commit_reviewed(rel, PROOF_NOTE)
        self.git("rm", "-q", "--", rel)
        r = self.commit("drop the lemma")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{rel}: deletes a result that claim-auditor, proof-referee passed", r.stderr)
        self.assertIn("--new-cycle", r.stderr)
        gs = [sys.executable, str(self.root / "bin" / "gate-stamp")]
        run = lambda *a: subprocess.run([*gs, *a], cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(run("--new-cycle", rel, "the referee says the proof is wrong").returncode, 0)
        self.git("add", "-A")
        r = self.commit("drop the lemma")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cites nothing checkable", r.stderr)
        self.assertEqual(run("--new-cycle", rel, "counterexample: the loop graph, "
                             "work/degrees/loops.md:12").returncode, 0)
        self.git("add", "-A")
        r = self.commit("drop the lemma")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_reverting_to_an_older_stamped_version_needs_evidence(self):
        rel = "wiki/degrees.md"
        first = PROOF_NOTE
        second = PROOF_NOTE.replace("contributes 2 to the sum", "has two ends, so it contributes 2")
        self.commit_reviewed(rel, first)
        self.age_stamps(rel, 120)
        self.commit_reviewed(rel, second)
        # back to the first version: its stamps are current for that text, but older than the
        # ones on the text it replaces
        self.stage(rel, first)
        r = self.commit("revert the proof")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"{rel}: removes or rewords lines of a result", r.stderr)
        # a fresh review of the reverted text answers it
        for gate, verdict in (("proof-referee", "CLEAN"), ("claim-auditor", "SOUND")):
            self.dispatch(gate, rel)
            self.assertEqual(self.stamp(gate, rel, verdict).returncode, 0)
        r = self.commit("revert the proof, reviewed")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_edits_that_keep_the_stamped_lines_are_not_rewrites(self):
        rel = "wiki/degrees.md"
        self.commit_reviewed(rel, PROOF_NOTE)
        # prose and header edits leave the result's lines in place; so does moving them
        moved = PROOF_NOTE.replace("Why this matters: the counting argument uses it.\n\n", "") \
            + "\nWhy this matters: the counting argument uses it.\n"
        self.stage(rel, moved)
        r = self.commit("move the motivation")
        self.assertNotIn("passed on", r.stderr)

    def test_malformed_project_toml_refuses(self):
        (self.root / "project.toml").write_text("[gates\nbroken")
        self.flip()
        r = self.commit("malformed config")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("project.toml", r.stderr)
        self.assertFalse((self.root / "logs" / "state" / "hook-errors.log").exists())
        env = {**self.env, "GATE_OK": "1"}
        r = self.commit("malformed config bypassed", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_lean_sorry_and_axiom_refused(self):
        # Comments containing sorry/admit/axiom are allowed; code tokens are refused unless LEAN_SORRY_OK=1.
        ok_lean = self.root / "formal" / "Ok.lean"
        ok_lean.parent.mkdir(parents=True, exist_ok=True)
        ok_lean.write_text("-- sorry in line comment\n/- nested /- admit -/ axiom foo : Prop -/\ntheorem t : True := trivial\n")
        self.git("add", "--", "formal/Ok.lean")
        self.assertEqual(self.commit("clean lean").returncode, 0)

        bad_lean = self.root / "formal" / "Bad.lean"
        for kw, body in (("sorry", "theorem t1 : True := sorry\n"),
                         ("admit", "theorem t2 : True := by admit\n"),
                         ("native_decide", "theorem t3 : 1 = 1 := by native_decide\n"),
                         ("axiom", "axiom bogus : False\n")):
            bad_lean.write_text(body)
            self.git("add", "--", "formal/Bad.lean")
            r = self.commit(f"bad lean {kw}")
            self.assertNotEqual(r.returncode, 0, kw)
            self.assertIn(kw, r.stderr, kw)
        env = {**self.env, "LEAN_SORRY_OK": "1"}
        self.assertEqual(self.commit("scaffolded lean", env=env).returncode, 0)

    def test_failure(self):
        (self.root / "project.toml").write_text('[gates]\nrules = "not-a-list"\n')
        self.flip()
        r = self.commit("promote")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((self.root / "logs" / "state" / "hook-errors.log").exists())

    def test_warns_on_unstamped_dispatch_for_staged_file(self):
        rel = "notes/draft.md"
        self.stage(rel, "A draft note.\n")
        self.dispatch("claim-auditor", rel)
        r = self.commit("draft without stamp")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"{rel}: claim-auditor was dispatched on the staged text but no verdict is stamped",
                      r.stderr)
        self.stage(rel, "A draft note v2.\n")
        self.dispatch("claim-auditor", rel)
        self.assertEqual(self.stamp("claim-auditor", rel, "SOUND").returncode, 0)
        r2 = self.commit("draft with stamp")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("no verdict is stamped", r2.stderr)

    def test_dual_harness_parity_warnings(self):
        # Single-harness repo: never warns even when .claude/ files are staged alone.
        self.stage(".claude/settings.json", "{}\n")
        r_single = self.commit("single harness settings")
        self.assertEqual(r_single.returncode, 0, r_single.stderr)
        self.assertNotIn("dual-harness parity", r_single.stderr)

        # Dual repo: both .claude/settings.json and .agents/hooks.json exist.
        self.stage(".agents/hooks.json", "{}\n")
        self.commit("enable dual marker")

        self.stage(".claude/settings.json", '{"a": 1}\n')
        self.stage(".claude/skills/my-skill/SKILL.md", "# my skill\n")
        self.stage(".claude/agents/worker.md", "# worker\n")
        self.stage(".claude/agents/severity-check.md", "# claude only\n")
        r_warn = self.commit("one-sided edits")
        self.assertEqual(r_warn.returncode, 0, r_warn.stderr)
        self.assertIn(".claude/settings.json is staged without .agents/hooks.json", r_warn.stderr)
        self.assertIn(".claude/skills/my-skill is staged without .agents/skills/my-skill", r_warn.stderr)
        self.assertIn(".claude/agents/worker.md is staged without its .agents/plugins/*-agents/agents/worker.md counterpart", r_warn.stderr)
        self.assertNotIn("severity-check.md", r_warn.stderr)

        # Staging both sides emits no parity warning.
        self.stage(".claude/settings.json", '{"a": 2}\n')
        self.stage(".agents/hooks.json", '{"a": 2}\n')
        self.stage(".claude/skills/my-skill/SKILL.md", "# my skill v2\n")
        self.stage(".agents/skills/my-skill/SKILL.md", "# my skill v2\n")
        self.stage(".claude/agents/worker.md", "# worker v2\n")
        self.stage(".agents/plugins/demo-agents/agents/worker.md", "# worker v2\n")
        r_clean = self.commit("mirrored edits")
        self.assertEqual(r_clean.returncode, 0, r_clean.stderr)
        self.assertNotIn("dual-harness parity", r_clean.stderr)


if __name__ == "__main__":
    unittest.main()
