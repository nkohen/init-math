"""Unit tests for quota accounting in tools/prices.toml, tools/spend.py, and 21-usage."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


spend = _load("spend_quota_mod", ROOT / "tools/spend.py")
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
from renderer import render  # noqa: E402
from renderer.answers import validate  # noqa: E402


def _row(agent: str, model: str, inp: int = 0, out: int = 0, cache_read: int = 0,
         kind: str = "message", harness: str | None = None) -> dict:
    r = {
        "source": "t", "session": "s1", "agent_id": "a1", "agent": agent, "depth": 0,
        "model": model, "kind": kind, "caller_model": model, "speed": "standard",
        "input": inp, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": cache_read,
        "output": out, "web_search": 0, "web_fetch": 0, "ts": "2026-12-10T00:00:00",
        "request": f"req-{agent}-{model}", "version": "1", "low_output": False,
    }
    if harness:
        r["harness"] = harness
    return r


class PricesTomlQuotaTests(unittest.TestCase):
    def test_prices_toml_models_intact_and_quota_tables_valid(self):
        p = tomllib.loads((ROOT / "tools/prices.toml").read_text(encoding="utf-8"))
        for m in ("claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5",
                  "claude-haiku-5-5", "claude-opus-4-8"):
            self.assertIn(m, p["models"])
        qc = p["quota"]["claude"]
        self.assertEqual(qc["claude-opus-5-5"], {"pct_per_usd": 1.25, "bucket": "main", "status": "measured"})
        self.assertEqual(qc["claude-sonnet-5-5"], {"pct_per_usd": 1.47, "bucket": "main", "status": "measured"})
        self.assertEqual(qc["claude-fable-5-1"], {"pct_per_usd": 2.11, "bucket": "fable", "status": "measured"})
        self.assertEqual(qc["claude-haiku-5-5"], {"pct_per_usd": 1.90, "bucket": "main", "status": "measured"})
        self.assertEqual(qc["claude-opus-4-8"]["status"], "unmeasured")
        qa = p["quota"]["antigravity"]
        self.assertTrue(qa)
        for model, entry in qa.items():
            with self.subTest(model=model):
                self.assertEqual(entry["status"], "unmeasured")
                self.assertIn("pct_per_usd", entry)
                self.assertIn("bucket", entry)


class SpendQuotaTests(unittest.TestCase):
    def setUp(self):
        self.prices = spend.load_prices(spend.PRICES, [])
        # 1M input opus-5-5 = $4 * 1.25 = 5.00 quota% (main)
        # 1M input sonnet-5-5 = $2 * 1.47 = 2.94 quota% (main)
        # 1M input fable-5-1 = $10 * 2.11 = 21.10 quota% (fable)
        self.rows = [
            _row("main", "claude-opus-5-5", inp=1_000_000),
            _row("proof-referee", "claude-sonnet-5-5", inp=1_000_000),
            _row("main", "claude-fable-5-1", inp=1_000_000, kind="advisor"),
            _row("exp-worker", "claude-opus-4-8", inp=1_000_000),
            _row("ag-worker", "gemini-4-neon-high", inp=1_000_000, harness="antigravity"),
        ]

    def test_report_usd_backward_compatible(self):
        claude_only = [r for r in self.rows if r["model"] in self.prices["models"]]
        self.assertEqual(spend.report(claude_only, ["agent"], self.prices),
                         spend.report(claude_only, ["agent"], self.prices, unit="usd"))

    def test_report_quota_and_both_modes(self):
        out_q = spend.report(self.rows, ["agent", "model"], self.prices, unit="quota")
        self.assertIn("total 29.04 quota%", out_q)
        self.assertIn("buckets: fable 21.10%, main 7.94%", out_q)
        self.assertIn("unmeasured models (not equated to USD): claude-opus-4-8, gemini-4-neon-high", out_q)

        out_b = spend.report(self.rows, ["agent", "model"], self.prices, unit="both")
        self.assertIn("total 21.00 USD", out_b)
        self.assertIn("total quota 29.04%", out_b)
        self.assertIn("buckets: fable 21.10%, main 7.94%", out_b)
        self.assertIn("unmeasured models (not equated to USD): claude-opus-4-8, gemini-4-neon-high", out_b)
        self.assertIn("unpriced models (excluded from USD): gemini-4-neon-high", out_b)

    def test_whatif_quota_and_cli(self):
        claude_rows = self.rows[:4]
        out = spend.whatif(claude_rows, {"main": "claude-sonnet-5-5", "exp-worker": "claude-haiku-5-5"},
                           self.prices, sweep=True, unit="quota")
        self.assertIn("5.00 -> 2.94 quota%", out)
        self.assertIn("unmeasured models (not equated to USD): claude-opus-4-8", out)

        out_both = spend.whatif(claude_rows[:2], {"main": "claude-sonnet-5-5"},
                                self.prices, sweep=True, unit="both")
        self.assertIn("6.00 -> 4.00 USD", out_both)
        self.assertIn("7.94 -> 5.88 quota%", out_both)

        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "ledger.jsonl"
            lp.write_text("".join(json.dumps(r) + "\n" for r in self.rows), encoding="utf-8")
            r = subprocess.run(
                [sys.executable, str(ROOT / "tools/spend.py"), "report", str(lp), "--unit", "quota"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("total 29.04 quota%", r.stdout)
            self.assertIn("claude-opus-4-8", r.stdout)


class UsageModuleQuotaTests(unittest.TestCase):
    def test_rendered_project_has_empty_quota_weights_and_default_report_unchanged(self):
        given = json.loads((ROOT / "tests/fixtures/answers-claude-lean.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "proj"
            render.render_project(validate(given), proj, render.TEMPLATES_DIR, given)
            cfg = tomllib.loads((proj / "project.toml").read_text(encoding="utf-8"))
            self.assertEqual(cfg["usage"]["prices"], {})
            self.assertEqual(cfg["usage"]["quota_weights"], {})

            (proj / "logs").mkdir(exist_ok=True)
            (proj / "logs/usage.jsonl").write_text(json.dumps({
                "kind": "usage", "harness": "claude", "session": "s1", "role": "main",
                "agent_type": "", "model": "claude-opus-5-5", "calls": 1, "input": 1_000_000,
                "output": 0, "cache_read": 0, "cache_write": 0, "reasoning": 0,
                "ts": "2026-12-10T00:00:00Z", "src": "s1", "upto": 10,
            }) + "\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(proj / "bin/usage-report")],
                               capture_output=True, text=True, check=True)
            self.assertIn("tokens only", r.stdout)
            self.assertNotIn("quota units", r.stdout)

            # Populate [usage.prices] and [usage.quota_weights] and verify quota_units & unweighted_models.
            with open(proj / "project.toml", "a", encoding="utf-8") as f:
                f.write('\n[usage.prices."claude-opus-5-5"]\ninput = 4.0\noutput = 20.0\n'
                        'cache_read = 0.2\ncache_write = 5.0\n'
                        '[usage.quota_weights."claude-opus-5-5"]\npct_per_usd = 1.25\n'
                        'bucket = "main"\nstatus = "measured"\n'
                        '[usage.quota_weights."claude-opus-4-8"]\npct_per_usd = 0.0\n'
                        'bucket = "main"\nstatus = "unmeasured"\n')
            with open(proj / "logs/usage.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "kind": "usage", "harness": "claude", "session": "s1", "role": "subagent",
                    "agent_type": "exp-worker", "model": "claude-opus-4-8", "calls": 1, "input": 100,
                    "output": 50, "cache_read": 0, "cache_write": 0, "reasoning": 0,
                    "ts": "2026-12-10T00:01:00Z", "src": "a1", "upto": 10,
                }) + "\n")
            jr = json.loads(subprocess.check_output(
                [sys.executable, str(proj / "bin/usage-report"), "--json"], text=True
            ))
            self.assertAlmostEqual(jr["quota"]["quota_units"], 5.0)
            self.assertEqual(jr["quota"]["unweighted_models"], ["claude-opus-4-8"])
            tr = subprocess.check_output([sys.executable, str(proj / "bin/usage-report")], text=True)
            self.assertIn("estimated quota units at [usage.quota_weights]: 5.00", tr)
            self.assertIn("unweighted (unmeasured or unpriced; not equated to USD): claude-opus-4-8", tr)


if __name__ == "__main__":
    unittest.main()
