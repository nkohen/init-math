"""tools/spend.py: the ledger parser and its pricing, on synthetic session logs."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("spend", REPO / "tools/spend.py")
spend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spend)


def _msg(rid: str, model: str, out: int, iterations: list | None = None, agent: str = "") -> str:
    usage = {"input_tokens": 2, "output_tokens": out, "cache_read_input_tokens": 1000,
             "cache_creation_input_tokens": 300, "speed": "standard",
             "cache_creation": {"ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 100}}
    if iterations:
        usage["iterations"] = iterations
    return json.dumps({"type": "assistant", "requestId": rid, "agentId": agent,
                       "timestamp": "2026-11-01T00:00:00Z",
                       "message": {"model": model, "usage": usage}}) + "\n"


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        advisor = {"type": "advisor_message", "model": "claude-fable-5-1", "input_tokens": 5000,
                   "output_tokens": 400, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        # A streamed reply logs the same request twice; only the last line counts.
        (d / "s1.jsonl").write_text(_msg("r1", "claude-opus-5-5", 10) + _msg("r1", "claude-opus-5-5", 50)
                                    + _msg("r2", "claude-opus-5-5", 20, [{"type": "message"}, advisor])
                                    + json.dumps({"type": "user"}) + "\n")
        sub = d / "s1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-a1.jsonl").write_text(_msg("r3", "claude-sonnet-5-5", 30, agent="a1"))
        (sub / "agent-a1.meta.json").write_text(json.dumps({"agentType": "proof-referee", "spawnDepth": 1}))
        self.rows = spend.extract([d], "t")

    def tearDown(self):
        self.tmp.cleanup()

    def test_rows(self):
        got = sorted((r["agent"], r["model"], r["kind"], r["output"]) for r in self.rows)
        self.assertEqual(got, [("main", "claude-fable-5-1", "advisor", 400),
                               ("main", "claude-opus-5-5", "message", 20),
                               ("main", "claude-opus-5-5", "message", 50),
                               ("proof-referee", "claude-sonnet-5-5", "message", 30)])

    def test_each_request_once(self):
        """A config root symlinked to another, and a resumed session that copies earlier turns
        into a new file, do not count a request twice."""
        d = Path(self.tmp.name)
        (d / "s2.jsonl").write_text(_msg("r1", "claude-opus-5-5", 50) + _msg("r4", "claude-opus-5-5", 7))
        link = d.parent / (d.name + "-link")
        link.symlink_to(d)
        try:
            rows = spend.extract([d, link], "t")
        finally:
            link.unlink()
        self.assertEqual(sorted(r["request"] for r in rows if r["kind"] == "message"),
                         ["r1", "r2", "r3", "r4"])

    def test_unsplit_writes_count_as_five_minute(self):
        r = next(r for r in self.rows if r["request"] == "r1")
        self.assertEqual((r["cache_write_5m"], r["cache_write_1h"]), (200, 100))

    def test_price(self):
        prices = spend.load_prices(spend.PRICES, ["claude-opus-5-5.input=4", "claude-opus-5-5.output=20",
                                                  "claude-opus-5-5.cache_read=0.2"])
        r = next(r for r in self.rows if r["request"] == "r1")
        usd = spend.price_of(r, prices)
        want = (2 * 4 + 200 * 5 + 100 * 8 + 1000 * 0.2 + 50 * 20) / 1e6
        self.assertAlmostEqual(sum(usd.values()), want)
        moved = spend.price_of(r, prices | {"models": prices["models"] | {"x": {"input": 0, "output": 0,
                                                                               "cache_read": 0}}}, "x")
        self.assertEqual(sum(moved.values()), 0)

    def test_bench_breakeven(self):
        prices = {"cache_write_5m_multiplier": 1.25, "cache_write_1h_multiplier": 2.0,
                  "models": {"big": {"input": 1, "output": 0, "cache_read": 0},
                             "small": {"input": 0.5, "output": 0, "cache_read": 0}}}
        z = dict.fromkeys(spend.CLASSES, 0)
        rows = [{"agent": "r:plain", "request": "i:1", "model": "big", "speed": "standard"} | z | {"input": 1_000_000},
                {"agent": "r:cheap", "request": "i:1", "model": "small", "speed": "standard"} | z | {"input": 1_500_000}]
        text = spend.bench(rows, "r:plain", prices)
        # cheap costs 0.75 against 1.00; it stops paying when small's prices pass 1/0.75 = 1.33x.
        self.assertIn("small's prices stay below 1.33x", text)


if __name__ == "__main__":
    unittest.main()
