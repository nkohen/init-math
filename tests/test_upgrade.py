"""Tests for upgrade_project.py: upgrading a project made with an older init-math.

The older project is made by init-math itself as it was at the branch point of the second
early-trial fixes (commit OLD_COMMIT, unpacked with `git archive` into the test's temporary
folder), from that version's own fixture, so its stored answers lack every question added since.
The local edits are chosen from the difference between the old and the new render, so the test
keeps working as the templates change: edits in unchanged regions must survive, and one edit on a
line the new templates also change must come back as a listed conflict.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/init-math/scripts"
UPGRADE = SCRIPTS / "upgrade_project.py"
OLD_COMMIT = "37ebff7"
FIXTURE = "tests/fixtures/answers-codex-theory.json"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True

ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
       # an isolated git identity, so the test never depends on the machine's config
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ME = ("-c", "user.name=Test Owner", "-c", "user.email=owner@example.org")


def git(cwd: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=ENV)
    if check and r.returncode:
        raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
    return r.stdout


def upgrade(project: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(UPGRADE), "--project", str(project), *args],
                          capture_output=True, text=True, env=ENV, timeout=900)


def _files(d: Path) -> dict[str, Path]:
    return {p.relative_to(d).as_posix(): p for p in sorted(d.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(d).parts}


def _lines(p: Path) -> list[str]:
    return p.read_text(encoding="utf-8").splitlines(keepends=True)


def _quiet_line(old: list[str], new: list[str]) -> int:
    """Index (in `old`) of a non-blank line in the middle of a run of at least seven lines the
    new templates leave alone, so an edit there cannot touch a template change."""
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, _, _ in sm.get_opcodes():
        if tag == "equal" and i2 - i1 >= 7:
            for i in range(i1 + 3, i2 - 3):
                if old[i].strip():
                    return i
    raise AssertionError("no unchanged region of seven lines")


class UpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{OLD_COMMIT}^{{commit}}"],
                          capture_output=True, env=ENV).returncode:
            raise unittest.SkipTest(f"{OLD_COMMIT} is not in this checkout's history")
        cls._tmp = tempfile.TemporaryDirectory(prefix="init-math upgrade ")
        cls.tmp = Path(cls._tmp.name)
        cls.old = cls.tmp / "old-init-math"
        cls.old.mkdir()
        arch = subprocess.run(["git", "-C", str(ROOT), "archive", OLD_COMMIT], capture_output=True,
                              env=ENV, check=True).stdout
        subprocess.run(["tar", "x", "-C", str(cls.old)], input=arch, check=True)
        cls.pristine = cls.tmp / "pristine"
        r = subprocess.run([sys.executable, str(cls.old / "skills/init-math/scripts/init_project.py"),
                            "--answers", str(cls.old / FIXTURE), "--out", str(cls.pristine),
                            "--no-selftest"], capture_output=True, text=True, env=ENV, timeout=600)
        assert r.returncode == 0, r.stdout + r.stderr
        # What the current templates render from the same stored answers: the edits are chosen
        # against it.
        cls.new = cls.tmp / "new-render"
        r = subprocess.run([sys.executable, "-m", "renderer", "--answers",
                            str(cls.pristine / "docs/init-answers.json"), "--out", str(cls.new)],
                           cwd=SCRIPTS, capture_output=True, text=True, env=ENV)
        assert r.returncode == 0, r.stderr
        old_f, new_f = _files(cls.pristine), _files(cls.new)
        cls.added = sorted(set(new_f) - set(old_f))
        both = sorted(set(old_f) & set(new_f))
        cls.changed = [f for f in both if old_f[f].read_bytes() != new_f[f].read_bytes()]
        hooks = [f for f in both if f.startswith("hooks/") and f.endswith(".py")
                 and "selftest" not in f]
        cls.hook = next(f for f in hooks if f in cls.changed) if any(
            f in cls.changed for f in hooks) else hooks[0]
        # Files made from the seeds are the owner's research: the upgrade leaves them alone,
        # so they are not candidates for a template change that conflicts.
        cls.seeded = [f for f in both if re.match(r"wiki/(?:questions/Q|conjectures/C)\d{3}-|wiki/inbox/(?!_index)", f)]
        skip = {"AGENTS.md", cls.hook, "docs/init-answers.json", "docs/init-report.json", *cls.seeded}
        cls.conflict = None
        for f in cls.changed:
            if f in skip:
                continue
            try:
                o, n = _lines(old_f[f]), _lines(new_f[f])
            except UnicodeDecodeError:
                continue
            ops = [op for op in difflib.SequenceMatcher(None, o, n, autojunk=False).get_opcodes()
                   if op[0] == "replace"]
            if ops:
                cls.conflict, cls.conflict_span = f, ops[0][1:3]
                break
        assert cls.conflict, "the new templates change no line of any file"
        cls.untouched = next(f for f in cls.changed if f not in skip | {cls.conflict})

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.proj = self.tmp / f"proj-{self._testMethodName}"
        shutil.copytree(self.pristine, self.proj, symlinks=True)

    def tearDown(self):
        shutil.rmtree(self.proj, ignore_errors=True)

    def _edit(self, rel: str, at: int, text: str, replace: bool = False) -> str:
        p = self.proj / rel
        lines = _lines(p)
        if replace:
            lines[at] = lines[at].rstrip("\n") + text + "\n"
            mark = lines[at]
        else:
            lines.insert(at, text + "\n")
            mark = text + "\n"
        p.write_text("".join(lines), encoding="utf-8")
        return mark

    def _local_edits(self, with_conflict: bool) -> dict[str, str]:
        """Commit local harness edits; returns {file: a line that must survive}."""
        keep = {}
        old_a, new_a = _lines(self.pristine / "AGENTS.md"), _lines(self.new / "AGENTS.md")
        keep["AGENTS.md"] = self._edit("AGENTS.md", _quiet_line(old_a, new_a),
                                       " (local wording: the owner's addition)", replace=True)
        old_h, new_h = _lines(self.pristine / self.hook), _lines(self.new / self.hook)
        keep[self.hook] = self._edit(self.hook, _quiet_line(old_h, new_h),
                                     "# local: tuned for this project's sources")
        tool = self.proj / "bin/local-report"
        tool.write_text("#!/bin/sh\necho local report\n", encoding="utf-8")
        tool.chmod(0o755)
        keep["bin/local-report"] = "echo local report\n"
        if with_conflict:
            i, j = self.conflict_span
            p = self.proj / self.conflict
            lines = _lines(p)
            lines[i:j] = ["LOCAL CHOICE: the owner rewrote this line\n"]
            p.write_text("".join(lines), encoding="utf-8")
        git(self.proj, "add", "-A")
        git(self.proj, *ME, "commit", "-q", "--no-verify", "-m", "local harness edits")
        return keep

    def _assert_kept(self, keep: dict[str, str]):
        for rel, line in keep.items():
            self.assertIn(line, (self.proj / rel).read_text(encoding="utf-8"), rel)
        self.assertTrue(os.access(self.proj / "bin/local-report", os.X_OK))

    def test_upgrade_keeps_local_edits_lists_the_conflict_and_is_found_next_time(self):
        keep = self._local_edits(with_conflict=True)
        before = git(self.proj, "rev-parse", "HEAD").strip()
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        out = r.stdout
        # Stored answers from before the plan's questions: each one is answered by its default,
        # and the upgrade says so.
        for key in ("codex.network = true", "seeds.problem_names = []"):
            self.assertIn(key, out)
        stored_old = json.loads((self.pristine / "docs/init-answers.json").read_text())
        self.assertNotIn("network", stored_old["codex"])
        self.assertNotIn("problem_names", stored_old["seeds"])
        # Exactly one conflict, the colliding edit, and it is listed.
        self.assertIn("1 conflict(s)", out)
        self.assertIn(f"  {self.conflict}: changed both here and by the new templates", out)
        self.assertIn("<<<<<<< HEAD", (self.proj / self.conflict).read_text(encoding="utf-8"))
        # Files both sides changed that merged cleanly are listed for a look (a fix made twice,
        # text that restates a changed setting); the conflict is not listed twice.
        both = out.split("merged without a conflict", 1)[1].split("\n\n", 1)[0] + "\n"
        for rel in ("AGENTS.md", self.hook):
            if rel in self.changed:
                self.assertIn(f"  {rel}\n", both)
        self.assertNotIn(f"  {self.conflict}\n", both)
        # Local edits kept, template changes and additions applied.
        self._assert_kept(keep)
        for rel in self.added:
            self.assertTrue((self.proj / rel).exists(), rel)
        self.assertEqual((self.proj / self.untouched).read_bytes(),
                         (self.new / self.untouched).read_bytes(), self.untouched)
        for rel in ("docs/init-answers.json", "docs/init-report.json"):
            self.assertEqual((self.proj / rel).read_bytes(), (self.new / rel).read_bytes(), rel)

        # Unresolved: --finish refuses.
        r = upgrade(self.proj, "--finish", "--no-selftest")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(self.conflict, r.stdout)
        # The owner keeps their version; --finish commits.
        git(self.proj, "checkout", "--ours", "--", self.conflict)
        git(self.proj, "add", self.conflict)
        r = upgrade(self.proj, "--finish", "--no-selftest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        parents = git(self.proj, "log", "-1", "--format=%P").split()
        self.assertEqual(parents[0], before)
        render = parents[1]
        self.assertRegex(git(self.proj, "log", "-1", "--format=%s", render),
                         r"^render: .* \(generated by init-math\)$")
        self.assertEqual(git(self.proj, "rev-parse", f"{render}^").strip(),
                         git(self.proj, "rev-list", "--max-parents=0", "HEAD").strip())
        self.assertIn("Defaults applied", git(self.proj, "log", "-1", "--format=%b"))
        self._assert_kept(keep)
        self.assertEqual(git(self.proj, "status", "--porcelain"), "")

        # The next upgrade finds the render commit as its base, and with the same templates
        # there is nothing to do.
        head = git(self.proj, "rev-parse", "HEAD")
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"PASS base found: {render[:12]} \"render: ", r.stdout)
        self.assertIn("Already current", r.stdout)
        self.assertEqual(git(self.proj, "rev-parse", "HEAD"), head)

    def test_clean_upgrade_commits_in_one_step(self):
        keep = self._local_edits(with_conflict=False)
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Committed the upgrade", r.stdout)
        self.assertRegex(git(self.proj, "log", "-1", "--format=%s"), r"^init-math upgrade: ")
        self.assertEqual(len(git(self.proj, "log", "-1", "--format=%P").split()), 2)
        self._assert_kept(keep)
        self.assertEqual(git(self.proj, "status", "--porcelain"), "")
        first_render = git(self.proj, "log", "-1", "--format=%P").split()[1]

        # Changing an answer and upgrading again turns a module on through the same merge, and
        # the new render commit continues the chain of renders.
        p = self.proj / "docs/init-answers.json"
        ans = json.loads(p.read_text())
        self.assertNotIn("experiments", json.loads(
            (self.proj / "docs/init-report.json").read_text())["modules_on"])
        ans["modules"]["enable"] = ["experiments"]
        p.write_text(json.dumps(ans, indent=2, sort_keys=True) + "\n")
        git(self.proj, *ME, "commit", "-q", "--no-verify", "-am", "turn on experiments")
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"PASS base found: {first_render[:12]}", r.stdout)
        self.assertTrue((self.proj / "bin/exp-run").exists())
        second_render = git(self.proj, "log", "-1", "--format=%P").split()[1]
        self.assertEqual(git(self.proj, "rev-parse", f"{second_render}^").strip(), first_render)
        self._assert_kept(keep)

    def test_seeded_files_are_left_alone(self):
        """A file made from a seed keeps the owner's text and the last render's layout, an edited
        one its edits and a deleted one stays deleted; the upgrade says when the templates now
        write such files differently."""
        self.assertTrue(self.seeded, "the fixture seeds no question, conjecture or source")
        edited, *rest = self.seeded
        p = self.proj / edited
        p.write_text(p.read_text(encoding="utf-8") + "\nThe owner's notes on this question.\n",
                     encoding="utf-8")
        mine = p.read_text(encoding="utf-8")
        gone = rest[0] if rest else None
        if gone:
            (self.proj / gone).unlink()
        git(self.proj, "add", "-A")
        git(self.proj, *ME, "commit", "-q", "--no-verify", "-m", "research notes")
        r = upgrade(self.proj, "--no-selftest")
        self.assertIn(r.returncode, (0, 3), r.stdout + r.stderr)
        self.assertEqual((self.proj / edited).read_text(encoding="utf-8"), mine)
        if gone:
            self.assertFalse((self.proj / gone).exists())
        self.assertNotIn(edited, git(self.proj, "diff", "--name-only", "--diff-filter=U"))
        changed_by_templates = [f for f in self.seeded if f in self.changed]
        if changed_by_templates:
            self.assertIn("made from the interview's seeds are left as you have them", r.stdout)
        if r.returncode == 0:
            # Said once: the next preview, with the same templates, does not repeat it.
            r = upgrade(self.proj, "--check")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("made from the interview's seeds", r.stdout)

    def test_finish_activates_the_gate_shows_its_output_and_the_undo_and_refuses_repeats(self):
        """A fresh clone has no core.hooksPath: --finish points git at .githooks before it
        commits, so the merge commit goes through the gate; the gate's warnings on a passing
        commit are shown, and so is the undo command. A definition the merge left twice is
        refused before the commit."""
        if self.hook not in self.changed:
            self.skipTest(f"{self.hook} is not changed by the new templates")
        self._local_edits(with_conflict=True)
        before = git(self.proj, "rev-parse", "HEAD").strip()
        git(self.proj, "config", "--unset", "core.hooksPath", check=False)
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("INFO the commit gate is not active in this clone", r.stdout)
        self.assertIn("Run `bin/setup-hooks` yourself before any other commit", r.stdout)
        git(self.proj, "checkout", "--ours", "--", self.conflict)
        gate = self.proj / ".githooks/pre-commit"
        gate.parent.mkdir(exist_ok=True)
        gate.write_text("#!/bin/sh\necho 'WARN the stub gate warns' >&2\nexit 0\n", encoding="utf-8")
        gate.chmod(0o755)
        hook = self.proj / self.hook
        merged = hook.read_text(encoding="utf-8")
        name = re.search(r"^def (\w+)\(", merged, re.M).group(1)
        hook.write_text(merged + f"\n\ndef {name}(*a):\n    return None\n", encoding="utf-8")
        git(self.proj, "add", self.conflict, ".githooks/pre-commit", self.hook)
        r = upgrade(self.proj, "--finish", "--no-selftest")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"{self.hook}: the definition `{name}` appears 2 times", r.stdout)
        hook.write_text(merged, encoding="utf-8")
        git(self.proj, "add", self.hook)
        r = upgrade(self.proj, "--finish", "--no-selftest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.proj, "config", "--get", "core.hooksPath").strip(), ".githooks")
        self.assertIn("WARN the stub gate warns", r.stdout)
        self.assertIn(f"git reset --keep {before[:12]}", r.stdout)
        self.assertIn("It also removes any commit made after the upgrade, such as the "
                      "known-results fill", r.stdout)

    def test_a_clean_merge_that_repeats_a_definition_is_left_uncommitted(self):
        """Both sides add the same function in different places: git merges cleanly, the
        upgrade lists the repeat and leaves the merge for --finish instead of committing it."""
        found = None
        for f in self.changed:
            if not f.endswith(".py") or "selftest" in f:
                continue
            had = set(re.findall(r"^def (\w+)\(", (self.pristine / f).read_text(), re.M))
            added = [n for n in re.findall(r"^def (\w+)\(", (self.new / f).read_text(), re.M)
                     if n not in had]
            # a place the new templates leave alone, just before a top-level def (so the
            # inserted function is code, not part of a docstring)
            old, new = _lines(self.pristine / f), _lines(self.new / f)
            spots = [i for tag, i1, i2, _, _ in difflib.SequenceMatcher(
                None, old, new, autojunk=False).get_opcodes() if tag == "equal"
                for i in range(i1 + 3, i2 - 3) if old[i].startswith("def ")]
            if added and spots:
                found = (f, added[0], spots[0])
                break
        if not found:
            self.skipTest("the new templates add no top-level function to a changed .py file")
        rel, name, at = found
        self._edit(rel, at, f"def {name}(*a):\n    return None\n\n")
        git(self.proj, "add", "-A")
        git(self.proj, *ME, "commit", "-q", "--no-verify", "-m", "the same helper, added here")
        before = git(self.proj, "rev-parse", "HEAD")
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn(f"{rel}: the definition `{name}` appears 2 times", r.stdout)
        self.assertIn("Nothing conflicts, but the merge is left uncommitted", r.stdout)
        self.assertTrue((self.proj / ".git/MERGE_HEAD").exists())
        self.assertEqual(git(self.proj, "rev-parse", "HEAD"), before)

    def test_check_previews_and_changes_nothing(self):
        self._local_edits(with_conflict=True)
        head = git(self.proj, "rev-parse", "HEAD")
        r = upgrade(self.proj, "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        if "needs git 2.38" not in r.stdout:
            self.assertIn(f"  {self.conflict}\n", r.stdout)
        self.assertIn("Nothing in the project was changed.", r.stdout)
        self.assertEqual(git(self.proj, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.proj, "status", "--porcelain"), "")

    def test_setup_check_failure_stops_before_any_change(self):
        (self.proj / "AGENTS.md").write_text("uncommitted\n", encoding="utf-8")
        head = git(self.proj, "rev-parse", "HEAD")
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAIL the project has uncommitted changes", r.stdout)
        self.assertIn("Stopped: nothing in the project was changed.", r.stdout)
        self.assertEqual(git(self.proj, "rev-parse", "HEAD"), head)
        self.assertFalse((self.proj / ".git/MERGE_HEAD").exists())

    def test_no_render_commit_stops(self):
        git(self.proj, *ME, "commit", "-q", "--amend", "--no-verify", "-m", "squashed history")
        r = upgrade(self.proj, "--no-selftest")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("no render commit", r.stdout)

    def test_old_copy_verifies_the_base(self):
        r = upgrade(self.proj, "--check", "--old-init-math", str(self.old))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS the old copy renders the base's own answers to exactly the base's "
                      "files", r.stdout)
        # The current copy is not the one that made the project.
        r = upgrade(self.proj, "--check", "--old-init-math", str(ROOT))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("renders the base's answers differently", r.stdout)

    def test_stamped_base_is_checked_against_the_old_copys_hash(self):
        """A project made by an init-math that records its render stamp: the stamp must match
        the old copy's content hash; a project already current has nothing to do."""
        proj = self.tmp / "stamped"
        r = subprocess.run([sys.executable, str(SCRIPTS / "init_project.py"), "--answers",
                            str(ROOT / FIXTURE), "--out", str(proj), "--no-selftest"],
                           capture_output=True, text=True, env=ENV, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        try:
            r = upgrade(proj, "--no-selftest", "--old-init-math", str(ROOT))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("PASS the base records its render stamp", r.stdout)
            self.assertIn("PASS the old copy's content hash equals the base's stamp", r.stdout)
            self.assertIn("Already current", r.stdout)
            r = upgrade(proj, "--check", "--old-init-math", str(self.old))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("is not the one that made the project", r.stdout)
        finally:
            shutil.rmtree(proj, ignore_errors=True)


class DefaultsAppliedTests(unittest.TestCase):
    def test_lists_only_keys_the_given_answers_lack(self):
        import upgrade_project
        given = {"codex": {"git_commits": True}, "seeds": {"questions": []}, "tiers": {}}
        stored = {"codex": {"git_commits": True, "network": True},
                  "seeds": {"questions": [], "problem_names": []},
                  "tiers": {}, "exposition": {"style": "plain"}}
        self.assertEqual(upgrade_project.defaults_applied(given, stored),
                         [("codex.network", True), ("seeds.problem_names", []),
                          ("exposition", {"style": "plain"})])


class ReviewLimitTests(unittest.TestCase):
    def test_notice_only_when_neither_setting_carries_the_text_number(self):
        import upgrade_project as u
        note = u.review_limit_notice(6, None, 3)
        self.assertTrue(note.startswith("NOTE "))
        self.assertIn('"review": {"limit": 6} in docs/init-answers.json', note)
        self.assertNotIn("or put", note)  # one route
        self.assertIsNone(u.review_limit_notice(6, 6, 3))  # project.toml already carries it
        self.assertIsNone(u.review_limit_notice(6, None, 6))
        self.assertIsNone(u.review_limit_notice(None, None, 3))
        self.assertEqual(u.toml_review_limit("[review]\nlimit = 6\n"), 6)
        self.assertIsNone(u.toml_review_limit("[review\n"))


class ConflictOrderTests(unittest.TestCase):
    def test_harness_files_come_first(self):
        import upgrade_project as u
        rows = [("COORDINATOR.md", "k"), ("hooks/guard.py", "k"), ("bin/gate-stamp", "k"),
                (".claude/settings.json", "k"), (".githooks/pre-commit", "k"), ("AGENTS.md", "k")]
        self.assertEqual([p for p, _ in u.order_conflicts(rows)],
                         [".claude/settings.json", ".githooks/pre-commit", "hooks/guard.py",
                          "AGENTS.md", "COORDINATOR.md", "bin/gate-stamp"])
        self.assertIn("own version of a file init-math now ships", u.CONFLICT_KINDS["AA"])


class MergeRepeatsTests(unittest.TestCase):
    def test_python_definitions(self):
        import upgrade_project as u
        ours = "import os\n\ndef a():\n    pass\n\ndef mine():\n    pass\n"
        theirs = "import os\n\ndef a():\n    pass\n\nclass T:\n    def t(self):\n        pass\n"
        merged = ours + "\ndef a():\n    return 1\n\nclass T:\n    def t(self):\n        pass\n" \
            "    def t(self):\n        pass\n"
        found = u.merge_repeats("hooks/x.py", ours, theirs, merged)
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("`a` appears 2 times" in f for f in found), found)
        self.assertTrue(any("`T.t` appears 2 times" in f for f in found), found)
        # A shebang script without .py, read outside its conflict markers.
        script = "#!/usr/bin/env python3\n" + merged.split("class")[0] + \
            "<<<<<<< HEAD\ndef b():\n=======\ndef b(x):\n>>>>>>> r\n"
        self.assertEqual(len(u.merge_repeats(".githooks/pre-commit", "#!/usr/bin/env python3\n" + ours,
                                             "", script)), 1)
        # Both sides already had it twice: not the merge's doing.
        self.assertEqual(u.merge_repeats("a.py", merged, merged, merged), [])
        self.assertEqual(u.merge_repeats("notes/a.md", "", "", "def a():\ndef a():\n"), [])

    def test_hooks_and_gate_rules(self):
        import upgrade_project as u
        one = {"type": "command", "command": "python3 x/hooks/needs-you.py"}
        side = json.dumps({"hooks": {"Stop": [{"hooks": [one]}]}})
        twice = json.dumps({"hooks": {"Stop": [{"hooks": [one]}, {"hooks": [one]}]}})
        found = u.merge_repeats(".claude/settings.json", side, side, twice)
        self.assertEqual(len(found), 1, found)
        self.assertIn("hooks/needs-you.py on Stop appears 2 times", found[0])
        ag_one = {"command": "python3 ../hooks/needs-you.py --harness antigravity"}
        ag_side = json.dumps({"p": {"Stop": [ag_one]}})
        ag_twice = json.dumps({"p": {"Stop": [ag_one, ag_one]}})
        ag_found = u.merge_repeats(".agents/hooks.json", ag_side, ag_side, ag_twice)
        self.assertEqual(len(ag_found), 1, ag_found)
        self.assertIn("hooks/needs-you.py on Stop appears 2 times", ag_found[0])
        rule = '[[gates.rules]]\npaths = ["notes/*.md"]\nchanged_when = \'%s\'\ngates = ["claim-auditor"]\n'
        mine, new = rule % r"^- \*\*F\d", rule % r"^- \*\*F\d\b"
        found = u.merge_repeats("project.toml", mine, new, mine + "\n" + new)
        self.assertEqual(len(found), 1, found)
        self.assertIn("[[gates.rules]] block", found[0])
        self.assertEqual(u.merge_repeats("project.toml", mine, new, mine), [])


class MarkedFileRepeatsTests(unittest.TestCase):
    """A hooks file or project.toml that still holds conflict markers is read with each side of
    every conflict, so a repeat outside the markers is listed before --finish."""

    def test_sides_of_a_marked_text(self):
        import upgrade_project as u
        for hunk in ("<<<<<<< HEAD\nA\n||||||| base\nB\n=======\nC\n>>>>>>> r\n",
                     "<<<<<<< HEAD\nA\n=======\nC\n>>>>>>> r\n"):
            self.assertEqual(u.marker_sides("x\n" + hunk + "y\n"), ("x\nA\ny\n", "x\nC\ny\n"))
        self.assertIsNone(u.marker_sides("no markers\n"))

    def test_hook_and_rule_repeats_outside_the_markers(self):
        import upgrade_project as u
        one = json.dumps({"type": "command", "command": "python3 x/hooks/needs-you.py"})
        side = '{"hooks": {"Stop": [{"hooks": [%s]}]}}' % one
        merged = ('{\n<<<<<<< HEAD\n "model": "a",\n||||||| b\n "model": "b",\n=======\n'
                  ' "model": "c",\n>>>>>>> r\n "hooks": {"Stop": [{"hooks": [%s]}, {"hooks": [%s]}]}\n}\n'
                  % (one, one))
        found = u.merge_repeats(".claude/settings.json", side, side, merged)
        self.assertEqual(len(found), 1, found)
        self.assertIn("hooks/needs-you.py on Stop appears 2 times (outside the conflict markers",
                      found[0])
        self.assertFalse(u.unreadable_with_markers(".claude/settings.json", merged))
        rule = '[[gates.rules]]\npaths = ["notes/*.md"]\ngates = ["claim-auditor"]\n'
        toml = (rule + "\n<<<<<<< HEAD\n[review]\nlimit = 6\n=======\n[review]\nlimit = 3\n"
                ">>>>>>> r\n\n" + rule)
        found = u.merge_repeats("project.toml", rule, rule, toml)
        self.assertEqual(len(found), 1, found)
        self.assertIn("[[gates.rules]] block", found[0])
        # A side that does not parse: said, and left to --finish.
        broken = '{\n<<<<<<< HEAD\n "x": 1\n=======\n "x": 2,\n>>>>>>> r\n'
        self.assertTrue(u.unreadable_with_markers(".claude/settings.json", broken))
        self.assertFalse(u.unreadable_with_markers("notes/a.md", broken))

    def test_a_repeated_test_is_renamed_not_removed(self):
        import upgrade_project as u
        one = "class Privacy:\n    def test_a(self):\n        pass\n\ndef run_tool():\n    pass\n"
        found = u.merge_repeats("hooks/selftest/test_guard.py", one, one, one + "\n" + one)
        self.assertTrue(found)
        self.assertTrue(all(f.endswith("keep both, rename the project's copy") for f in found), found)
        found = u.merge_repeats("hooks/guard.py", one, one, one + "\n" + one)
        self.assertEqual([f for f in found if "rename" in f],
                         [f for f in found if "Privacy.test_a" in f], found)


class BehaviourChangesTests(unittest.TestCase):
    def test_listed_by_version_and_only_where_the_render_has_the_code(self):
        import upgrade_project as u
        every = [text for *_x, text in u.BEHAVIOUR_CHANGES]
        self.assertEqual(u.behaviour_changes("0.3.0 (content abc)", "0.4.0 (content d)",
                                             lambda f, m: True), every)
        self.assertEqual(u.behaviour_changes("unknown", "0.4.0", lambda f, m: True), every)
        self.assertEqual(u.behaviour_changes("0.4.0 (content abc)", "0.4.0", lambda f, m: True), [])
        only_guard = u.behaviour_changes("0.3.0", "0.4.0", lambda f, m: f == "hooks/guard.py")
        self.assertTrue(only_guard)
        self.assertTrue(all("guard" in x for x in only_guard), only_guard)
        self.assertTrue(any("settled-by" in x for x in every))
        self.assertTrue(any("`cp` or `mv`" in x for x in every))

    def test_each_marker_is_in_the_templates(self):
        import upgrade_project as u
        files = {}
        for d in sorted((SCRIPTS / "templates").glob("**/files")):
            for f in d.rglob("*"):
                if f.is_file():
                    rel = f.relative_to(d).as_posix()
                    rel = rel[:-5] if rel.endswith(".tmpl") else rel
                    files.setdefault(rel, "")
                    files[rel] += f.read_text(encoding="utf-8", errors="replace")
        for _v, path, marker, _text in u.BEHAVIOUR_CHANGES:
            self.assertIn(marker, files.get(path, ""), path)


class NewInRenderTests(unittest.TestCase):
    def test_lists_settings_rules_and_hooks_the_project_lacks(self):
        import upgrade_project as u
        hook = lambda name: {"hooks": [{"type": "command", "command": f"python3 d/hooks/{name}"}]}
        base = {"project.toml": "[guard]\nblock_git_add_all = true\n",
                ".claude/settings.json": json.dumps({"model": "m", "hooks": {"Stop": [hook("a.py")]}})}
        render = {"project.toml": "[guard]\nblock_git_add_all = true\nbackup_push = false\n"
                                  '[[gates.rules]]\npaths = ["writeups/*/README.md"]\ngates = ["structure-editor"]\n',
                  ".claude/settings.json": json.dumps({"model": "m", "effortLevel": "medium", "hooks": {
                      "Stop": [hook("a.py"), hook("b.py")],
                      "UserPromptSubmit": [hook("c.py")]}})}
        head = {"project.toml": base["project.toml"],
                ".claude/settings.json": json.dumps({"hooks": {"UserPromptSubmit": [hook("c.py")]}})}
        got = u.new_in_render(base, render, head)
        self.assertEqual(got, [
            "project.toml: new setting guard.backup_push = false",
            '.claude/settings.json: new setting effortLevel = "medium"',
            'project.toml: new [[gates.rules]] block: paths = ["writeups/*/README.md"]; '
            'gates = ["structure-editor"]',
            ".claude/settings.json: new hook hooks/b.py on Stop"])


class LocalReviewLimitTests(unittest.TestCase):
    def test_reads_the_limit_the_project_text_states(self):
        import upgrade_project

        class FakeRepo:
            def __init__(self, files):
                self.files = files

            def show(self, rev, path):
                return self.files.get(path)

        p = ".claude/skills/gate-chain/SKILL.md"
        self.assertEqual(upgrade_project.local_review_limit(
            FakeRepo({p: "One reviewer gets **six reviews** of one document per cycle"}), "HEAD"), 6)
        self.assertEqual(upgrade_project.local_review_limit(
            FakeRepo({p: "gets **3 reviews** of one document"}), "HEAD"), 3)
        self.assertIsNone(upgrade_project.local_review_limit(FakeRepo({}), "HEAD"))


class AntigravityUpgradeTests(unittest.TestCase):
    def test_upgrade_single_antigravity_and_claude_to_dual(self):
        import upgrade_project
        with tempfile.TemporaryDirectory(prefix="init-math ag upg ") as d:
            tmp = Path(d)
            # 1. Single Antigravity upgrade on current templates reports already current
            ag = tmp / "ag"
            r = subprocess.run([sys.executable, str(SCRIPTS / "init_project.py"), "--answers",
                                str(ROOT / "tests/fixtures/answers-antigravity-theory.json"),
                                "--out", str(ag), "--no-selftest"],
                               capture_output=True, text=True, env=ENV, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = upgrade(ag, "--no-selftest")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("Already current", r.stdout)

            # 2. Dual Claude+Antigravity upgrade reports already current
            dual = tmp / "dual"
            r = subprocess.run([sys.executable, str(SCRIPTS / "init_project.py"), "--answers",
                                str(ROOT / "tests/fixtures/answers-dual-claude-antigravity.json"),
                                "--out", str(dual), "--no-selftest"],
                               capture_output=True, text=True, env=ENV, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = upgrade(dual, "--no-selftest")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("Already current", r.stdout)

            # 3. Upgrading an existing single-Claude project to dual Claude+Antigravity
            cl = tmp / "cl"
            r = subprocess.run([sys.executable, str(SCRIPTS / "init_project.py"), "--answers",
                                str(ROOT / "tests/fixtures/answers-claude-lean.json"),
                                "--out", str(cl), "--no-selftest"],
                               capture_output=True, text=True, env=ENV, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ans_path = cl / "docs/init-answers.json"
            ans = json.loads(ans_path.read_text())
            ans["harnesses"] = ["claude", "antigravity"]
            ans["tiers_by_harness"] = {"claude": {"strong": "opus", "worker": "sonnet"},
                                       "antigravity": {"strong": "inherit", "worker": "flash"}}
            ans_path.write_text(json.dumps(ans, indent=2, sort_keys=True) + "\n")
            git(cl, *ME, "commit", "-q", "--no-verify", "-am", "add antigravity harness")
            r = upgrade(cl, "--no-selftest")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((cl / "COORDINATOR.md").is_file())
            self.assertTrue((cl / ".claude/settings.json").is_file())
            self.assertTrue((cl / ".agents/hooks.json").is_file())
            plugs = list((cl / ".agents/plugins").glob("*-agents"))
            self.assertEqual(len(plugs), 1)
            ag_agents = "\n".join(p.read_text() for p in (plugs[0] / "agents").glob("*.md"))
            self.assertNotIn("model: opus", ag_agents)
            self.assertIn("model: inherit", ag_agents)
            self.assertTrue(upgrade_project.order_conflicts([("AGENTS.md", "k"), (".agents/hooks.json", "k")])[0][0] == ".agents/hooks.json")


if __name__ == "__main__":
    unittest.main()
