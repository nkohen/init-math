"""The experience-library export (a project's `bin/journal --export-lessons`) and the
maintainer's aggregator (`tools/harvest-lessons.py`): deterministic, filtered, fail-closed."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
JOURNAL = REPO / "skills/init-math/scripts/templates/modules/17-reflect/files/bin/journal"
HARVEST = REPO / "tools/harvest-lessons.py"


def _load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _project(d: Path, name: str, rules: list[tuple[str, str, str]]) -> None:
    """A project whose rule record holds (text, targets, verdict) rules."""
    (d / "logs").mkdir(parents=True, exist_ok=True)
    (d / "project.toml").write_text(f'[project]\nname = "{name}"\nowner = "Pat Example"\n')
    rows = []
    for i, (text, targets, verdict) in enumerate(rules):
        rid = f"R{i:04x}"
        rows.append({"ts": f"2026-0{i + 1}-01T10:00:00", "kind": "rule", "id": rid, "origin": "auto",
                     "of": "AUTO-1", "text": text, "targets": targets, "scope": "worker",
                     "check": "script", "lens": "work", "existing": "none", "model": "big-1",
                     "effort": "high"})
        rows.append({"ts": f"2026-0{i + 1}-09T10:00:00", "kind": "verdict", "of": rid, "verdict": verdict})
    (d / "logs" / "rules.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _export(d: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(JOURNAL), "--root", str(d), "--export-lessons", *extra],
                          capture_output=True, text=True, timeout=60)


class ExportLessons(unittest.TestCase):
    def test_fails_closed_when_the_scrubber_misses(self):
        j = _load(JOURNAL, "journal_export")
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            _project(root, "Orchid", [("Mail pat@example.org first", "mail", "helped")])
            out = root / "lessons.jsonl"
            # A scrubber that removes nothing: the leak check must refuse and write nothing.
            with mock.patch.object(j, "scrub", lambda text, terms: " ".join(str(text).split())):
                rc = j.export_main(j.Journal(root), None, None, str(out), "jsonl")
            self.assertEqual(rc, 1)
            self.assertFalse(out.exists())
            self.assertEqual(j.export_main(j.Journal(root), None, None, str(out), "jsonl"), 0)
            self.assertNotIn("pat@", out.read_text())

    def test_leak_check_sees_paths_addresses_and_terms(self):
        j = _load(JOURNAL, "journal_export2")
        home = "/" + "home" + "/pat/proj/x.md"
        found = j.leaks(f"see {home} or mail a@b.org about Orchid", ["Orchid"])
        self.assertEqual(len(found), 3, found)
        self.assertEqual(j.leaks(j.scrub(f"see {home} or mail a@b.org about Orchid", ["Orchid"]),
                                 ["Orchid"]), [])

    def test_verdict_spellings(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            _project(root, "Orchid", [("A", "a", "helped"), ("B", "b", "no observed effect")])
            for flag in (["--verdict", "no-observed-effect"], ["--verdicts", "no observed effect"],
                         ["--verdict=no-observed-effect"]):
                r = _export(root, *flag)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(json.loads(r.stdout.splitlines()[0])["count"], 1, flag)
            # Outside --export-lessons, --verdict is still the rule-record action.
            r = subprocess.run([sys.executable, str(JOURNAL), "--root", str(root), "--verdict", "R0000",
                                "helped"], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_private_default_and_no_redact_mode(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            private_dir = "/" + "srv/pat/run"
            rule = (f"After Q12 check {private_dir}, mail pat@example.org about Orchid, "
                    "and see https://example.org/x")
            _project(root, "Orchid", [(rule, "paths", "helped")])
            redact = root / "redact.txt"
            redact.write_text("secret-token\n")

            priv_default = _export(root)
            priv_explicit = _export(root, "--private")
            self.assertEqual(priv_default.returncode, 0, priv_default.stderr)
            self.assertEqual(priv_explicit.returncode, 0, priv_explicit.stderr)
            self.assertEqual(priv_default.stdout, priv_explicit.stdout)
            priv_recs = [json.loads(l) for l in priv_default.stdout.splitlines()]
            self.assertIs(priv_recs[0]["redacted"], True)
            for gone in (private_dir, "pat@example.org", "https://example.org/x", "Q12", "Orchid", "Pat"):
                self.assertNotIn(gone, priv_default.stdout)

            raw = _export(root, "--no-redact")
            raw_alias = _export(root, "--unredacted")
            self.assertEqual(raw.returncode, 0, raw.stderr)
            self.assertEqual(raw_alias.returncode, 0, raw_alias.stderr)
            self.assertEqual(raw.stdout, raw_alias.stdout)
            raw_recs = [json.loads(l) for l in raw.stdout.splitlines()]
            self.assertIs(raw_recs[0]["redacted"], False)
            self.assertEqual(raw_recs[1]["lesson"], rule)

            raw_md = _export(root, "--no-redact", "--format", "md")
            self.assertEqual(raw_md.returncode, 0, raw_md.stderr)
            self.assertIn("Unredacted (non-private)", raw_md.stdout)
            self.assertIn(rule, raw_md.stdout)

            mix_redact = _export(root, "--no-redact", "--redact-file", str(redact))
            self.assertNotEqual(mix_redact.returncode, 0)
            self.assertIn("--no-redact cannot be combined with --redact-file", mix_redact.stderr)

            mix_mode = _export(root, "--no-redact", "--private")
            self.assertNotEqual(mix_mode.returncode, 0)


class HarvestLessons(unittest.TestCase):
    def setUp(self):
        self.h = _load(HARVEST, "harvest_lessons")

    def _bundles(self, t: Path) -> list[Path]:
        out = []
        for name, rules in (("Orchid", [("Write outputs to a fresh dir per run", "output dir", "helped"),
                                        ("Quote the brief", "brief", "hurt")]),
                            ("Lantern", [("write outputs to a  fresh dir per run", "Output dir", "helped")])):
            d = t / name
            _project(d, name, rules)
            r = _export(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            b = t / f"{name}.jsonl"
            b.write_text(r.stdout)
            out.append(b)
        return out

    def test_merges_counts_and_is_order_independent(self):
        with tempfile.TemporaryDirectory() as t:
            a, b = self._bundles(Path(t))
            outs = []
            for order in ([a, b], [b, a, b]):
                dest = Path(t) / f"h{len(outs)}.jsonl"
                self.assertEqual(self.h.main([*map(str, order), "--format", "jsonl", "--out", str(dest)]), 0)
                outs.append(dest.read_bytes())
            self.assertEqual(outs[0], outs[1], "bundle order or repetition changed the bytes")
            recs = [json.loads(l) for l in outs[0].decode().splitlines()]
            self.assertEqual((recs[0]["bundles"], recs[0]["groups"]), (2, 2))
            top = recs[1]
            self.assertEqual((top["projects"], top["verdicts"]), (2, {"helped": 2}))
            md = Path(t) / "h.md"
            self.h.main([str(a), str(b), "--out", str(md)])
            text = md.read_text()
            self.assertIn("| 2 | helped 2 |", text)
            self.assertNotIn("Orchid", text)
            self.assertNotIn("Lantern", text)

    def test_refuses_a_bundle_with_a_path_or_a_bad_header(self):
        with tempfile.TemporaryDirectory() as t:
            a, _ = self._bundles(Path(t))
            recs = [json.loads(l) for l in a.read_text().splitlines()]
            recs[1]["lesson"] = "see /" + "srv/pat/x"
            bad = Path(t) / "bad.jsonl"
            bad.write_text("".join(json.dumps(r) + "\n" for r in recs))
            with self.assertRaises(SystemExit) as e:
                self.h.main([str(bad)])
            self.assertIn("refused", str(e.exception))
            bad.write_text(json.dumps({"kind": "other"}) + "\n")
            with self.assertRaises(SystemExit) as e:
                self.h.main([str(bad)])
            self.assertIn("not a lessons export", str(e.exception))

    def test_unredacted_bundle_requires_flag_and_private_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            priv_proj = root / "Orchid"
            raw_proj = root / "Lantern"
            private_dir = "/" + "srv/pat/raw"
            rule = f"Read {private_dir} and mail pat@example.org"
            _project(priv_proj, "Orchid", [("Write outputs to a fresh dir per run", "output dir", "helped")])
            _project(raw_proj, "Lantern", [(rule, "output dir", "helped")])

            r_priv = _export(priv_proj)
            r_raw = _export(raw_proj, "--no-redact")
            self.assertEqual(r_priv.returncode, 0, r_priv.stderr)
            self.assertEqual(r_raw.returncode, 0, r_raw.stderr)
            priv_bundle = root / "Orchid.jsonl"
            raw_bundle = root / "Lantern.jsonl"
            priv_bundle.write_text(r_priv.stdout)
            raw_bundle.write_text(r_raw.stdout)

            with self.assertRaises(SystemExit) as e:
                self.h.main([str(raw_bundle)])
            self.assertIn("unredacted", str(e.exception))
            self.assertIn("--allow-unredacted", str(e.exception))

            outs = []
            for order in ([priv_bundle, raw_bundle], [raw_bundle, priv_bundle, raw_bundle]):
                dest = root / f"merged-{len(outs)}.jsonl"
                rc = self.h.main([*map(str, order), "--allow-unredacted", "--format", "jsonl",
                                  "--out", str(dest)])
                self.assertEqual(rc, 0)
                outs.append(dest.read_bytes())
            self.assertEqual(outs[0], outs[1])
            recs = [json.loads(l) for l in outs[0].decode().splitlines()]
            self.assertEqual((recs[0]["bundles"], recs[0]["groups"]), (2, 2))
            self.assertNotIn("Orchid", outs[0].decode())
            self.assertNotIn("Lantern", outs[0].decode())

            # Even with --allow-unredacted, a bundle claiming redacted=true (or omitting it)
            # must still fail closed if a path/email/URL is present.
            for label, flag in (("true", True), ("omitted", None)):
                recs_bad = [json.loads(l) for l in priv_bundle.read_text().splitlines()]
                if flag is None:
                    recs_bad[0].pop("redacted", None)
                else:
                    recs_bad[0]["redacted"] = flag
                recs_bad[1]["lesson"] = f"see {private_dir}"
                leaky = root / f"leaky-{label}.jsonl"
                leaky.write_text("".join(json.dumps(r) + "\n" for r in recs_bad))
                with self.assertRaises(SystemExit) as e:
                    self.h.main([str(leaky), "--allow-unredacted"])
                self.assertIn("refused", str(e.exception))


if __name__ == "__main__":
    unittest.main()
