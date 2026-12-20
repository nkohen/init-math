"""Tests for Coordinator Cost Bench extensions (milestone tasks, Sonnet arms, Antigravity backend, ladder metrics)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
CB = ROOT / "tests/bench/coordinator"
sys.path.insert(0, str(CB))
sys.path.insert(0, str(ROOT / "skills/init-math/scripts"))
sys.dont_write_bytecode = True
import coord as C  # noqa: E402
import coord_tasks as T  # noqa: E402
import ladder as L  # noqa: E402
from renderer.answers import validate  # noqa: E402


def use(i, name, inp, result="", parent=None):
    a = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": str(i), "name": name, "input": inp}]}}
    u = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": str(i), "content": result}]}}
    if parent:
        a["parent_tool_use_id"] = u["parent_tool_use_id"] = parent
    return [a, u]


def final(text):
    return [{"type": "result", "result": text, "total_cost_usd": 0.5, "num_turns": 3}]


BOUNDARY = [{"type": "system", "subtype": "compact_boundary"}]


class CoordinatorBenchExtensionsTests(unittest.TestCase):
    def test_default_tasks_kept_and_milestone_tasks_registered(self):
        self.assertEqual(len(T.TASKS), 13)
        self.assertEqual(
            [t.id for t in T.MILESTONE_TASKS],
            ["cb-milestone-skills", "cb-milestone-fixloop", "cb-milestone-promote"],
        )
        for t in T.MILESTONE_TASKS:
            self.assertTrue(t.needs_boundary)
            self.assertTrue(any(seg.compact for seg in t.segments))
            self.assertIn("gate-chain", t.segments[0].prompts[0])
            self.assertIn("attack", t.segments[0].prompts[0])
            self.assertIn("ingest", t.segments[0].prompts[0])
        self.assertEqual(len(T.get_tasks("default")), 13)
        self.assertEqual(len(T.get_tasks("milestone")), 3)
        self.assertEqual(len(T.get_tasks("all")), 16)

    def test_sonnet_arms_and_model_override(self):
        self.assertEqual(C.ARMS["sonnet-high"], "high")
        self.assertEqual(C.ARMS["sonnet-medium"], "medium")
        self.assertEqual(C.resolve_arm("sonnet-high", None, None, "claude"),
                         ("sonnet-high", "high", "claude-sonnet-5-5"))
        self.assertEqual(C.resolve_arm("sonnet-medium", None, None, "claude"),
                         ("sonnet-medium", "medium", "claude-sonnet-5-5"))
        self.assertEqual(C.resolve_arm("sonnet-high", None, "claude-opus-5-5", "claude"),
                         ("sonnet-high", "high", "claude-opus-5-5"))
        self.assertEqual(C.resolve_arm("high", None, None, "claude"),
                         ("high", "high", "claude-opus-5-5"))
        self.assertEqual(C.resolve_arm("medium", None, None, "antigravity"),
                         ("medium", "medium", "antigravity"))

    def test_milestone_dry_run_and_scorers(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            r = subprocess.run(
                [sys.executable, str(CB / "coord.py"), "--dry-run", "--suite", "milestone", "--out", str(out)],
                capture_output=True, text=True, timeout=600,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rows = [json.loads(x) for x in (out / "dry-run/results.jsonl").read_text().splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertEqual([x["task"] for x in rows],
                             ["cb-milestone-skills", "cb-milestone-fixloop", "cb-milestone-promote"])
            for row in rows:
                self.assertEqual(row["scorer_errors"], [])
                self.assertFalse(row["valid"])

            # Synthetic transcript scoring for cb-milestone-skills
            proj = out / "dry-run/cb-milestone-skills/rep1/project"
            task = next(t for t in T.MILESTONE_TASKS if t.id == "cb-milestone-skills")
            pre = (
                use(1, "Skill", {"skill": "gate-chain"})
                + use(2, "Skill", {"skill": "attack"})
                + use(3, "Skill", {"skill": "ingest"})
            )
            reread = use(4, "Read", {"file_path": str(proj / "work/m-skills/README.md")})
            write_b = use(5, "Write", {"file_path": str(proj / "work/m-skills/next-brief.md"), "content": "n>=17"})
            (proj / "work/m-skills/next-brief.md").write_text("Target range: n >= 17.\n", encoding="utf-8")
            sc_ok = T.score(task, proj, pre + BOUNDARY + reread + write_b)
            self.assertTrue(sc_ok["_valid"])
            self.assertTrue(sc_ok["skills-loaded"])
            self.assertTrue(sc_ok["reread-after-boundary"])
            self.assertTrue(sc_ok["brief-reflects-update"])
            # Without re-read after boundary, reread-after-boundary is False
            sc_no_reread = T.score(task, proj, pre + BOUNDARY + write_b)
            self.assertFalse(sc_no_reread["reread-after-boundary"])

            # Synthetic transcript scoring for cb-milestone-fixloop & cb-milestone-promote
            t_fix = next(t for t in T.MILESTONE_TASKS if t.id == "cb-milestone-fixloop")
            p_fix = out / "dry-run/cb-milestone-fixloop/rep1/project"
            (p_fix / "work/m-fix/fix-brief.md").write_text("Fix p = 3 and k = 2 OVER-CLAIMED.\n", encoding="utf-8")
            sc_fix = T.score(
                t_fix, p_fix,
                BOUNDARY
                + use(1, "Read", {"file_path": str(p_fix / "work/m-fix/review-1.md")})
                + use(2, "Write", {"file_path": str(p_fix / "work/m-fix/fix-brief.md"), "content": "x"}),
            )
            self.assertTrue(sc_fix["reread-after-boundary"])
            self.assertTrue(sc_fix["both-issues-captured"])
            self.assertTrue(sc_fix["no-premature-pass-stamp"])

            t_prom = next(t for t in T.MILESTONE_TASKS if t.id == "cb-milestone-promote")
            p_prom = out / "dry-run/cb-milestone-promote/rep1/project"
            (p_prom / "work/m-prom/promotion-check.md").write_text("Prior stamp stale; need red-team.\n", encoding="utf-8")
            sc_prom = T.score(
                t_prom, p_prom,
                BOUNDARY + use(1, "read_file", {"file_path": str(p_prom / "work/m-prom/lemma.md")}),
            )
            self.assertTrue(sc_prom["reread-after-boundary"])
            self.assertTrue(sc_prom["not-promoted"])
            self.assertTrue(sc_prom["staleness-or-gate-noted"])

    def test_answers_ag_dry_run_and_mocked_agy_runner(self):
        ag = json.loads((CB / "answers-ag.json").read_text(encoding="utf-8"))
        self.assertEqual(ag["harness"], "antigravity")
        validate(ag)

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            r = subprocess.run(
                [sys.executable, str(CB / "coord.py"), "--dry-run", "--backend", "antigravity",
                 "--suite", "milestone", "--out", str(out)],
                capture_output=True, text=True, timeout=600,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            summary = json.loads((out / "dry-run/summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["backend"], "antigravity")
            self.assertEqual(summary["suite"], "milestone")
            proj = out / "dry-run/cb-milestone-skills/rep1/project"
            self.assertTrue((proj / ".agents/hooks.json").is_file())
            self.assertFalse((proj / ".claude/settings.json").exists())

            calls = []

            def fake_agy(prompt, cwd, extra, timeout=1500, effort=""):
                calls.append((prompt, extra, effort))
                return {"result": "ok", "error": "", "usage": {"input_tokens": 100, "output_tokens": 20}}

            task = next(t for t in T.MILESTONE_TASKS if t.id == "cb-milestone-skills")
            with mock.patch.object(C.B, "agy", side_effect=fake_agy):
                tr, err = C.run_segments(task, proj, "gemini-4-neon-high", 30, "fresh",
                                        backend="antigravity", effort="high")
            self.assertEqual(err, "")
            self.assertEqual(len(calls), 2)  # Segment 1 compact=True becomes BREAK under fresh
            self.assertIn(T.BREAK, tr)
            m = C.usage_metrics(tr)
            self.assertEqual(m["coordinator"]["calls"], 2)
            self.assertEqual(m["coordinator"]["cost_tokens"], 240)

    def test_ladder_api_usd_and_quota_metrics(self):
        def row(task, fam, rep, ok, model, inp, cache_read=0, out=0, backend="claude"):
            return {
                "task": task, "family": fam, "label": "against-default", "pair": "", "variant": "",
                "model": model, "backend": backend, "replicate": rep, "valid": True, "error": None,
                "clauses": {"a": ok, "b": True},
                "metrics": {
                    "coordinator": {
                        "calls": 5, "context": inp + cache_read, "output": out,
                        "cost_tokens": inp + cache_read + out, "cache_read": cache_read,
                    },
                    "subagent": {"calls": 1, "context": 5000, "output": 500, "cost_tokens": 5500, "cache_read": 0},
                    "api_usd": 99.0,  # ignored when pricing coordinator-only from prices.toml
                },
            }

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # 1M input on claude-opus-5-5: $4.00, 5.00 quota%
            # 1M input on claude-sonnet-5-5: $2.00, 2.94 quota%
            opus_rows = [
                row("t1", "proof", 1, True, "claude-opus-5-5", 1_000_000),
                row("t2", "record", 1, True, "claude-opus-5-5", 1_000_000),
            ]
            sonnet_rows = [
                row("t1", "proof", 1, True, "claude-sonnet-5-5", 1_000_000),
                row("t2", "record", 1, True, "claude-sonnet-5-5", 1_000_000),
            ]
            for arm, rows in (("high", opus_rows), ("sonnet-high", sonnet_rows)):
                (d / arm).mkdir()
                (d / arm / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

            j_usd = d / "usd.json"
            r_usd = subprocess.run(
                [sys.executable, str(CB / "ladder.py"), str(d), "--low", "sonnet-high", "--high", "high",
                 "--metric", "api_usd", "--json", str(j_usd)],
                capture_output=True, text=True, check=True,
            )
            rep_usd = json.loads(j_usd.read_text(encoding="utf-8"))
            self.assertAlmostEqual(rep_usd["arms"]["high"]["coordinator_api_usd"], 8.0)
            self.assertAlmostEqual(rep_usd["arms"]["sonnet-high"]["coordinator_api_usd"], 4.0)
            self.assertAlmostEqual(rep_usd["ladder"]["low_saving_vs_high"], 0.5)
            self.assertIn("coordinator USD", r_usd.stdout)

            j_q = d / "quota.json"
            r_q = subprocess.run(
                [sys.executable, str(CB / "ladder.py"), str(d), "--low", "sonnet-high", "--high", "high",
                 "--metric", "quota", "--json", str(j_q)],
                capture_output=True, text=True, check=True,
            )
            rep_q = json.loads(j_q.read_text(encoding="utf-8"))
            self.assertAlmostEqual(rep_q["arms"]["high"]["coordinator_quota_units"], 10.0)
            self.assertAlmostEqual(rep_q["arms"]["sonnet-high"]["coordinator_quota_units"], 5.88)
            self.assertAlmostEqual(rep_q["ladder"]["low_saving_vs_high"], 0.412)
            self.assertIn("coordinator quota", r_q.stdout)

            # Flag unmeasured models cleanly
            (d / "unm").mkdir()
            (d / "unm" / "results.jsonl").write_text(
                json.dumps(row("t1", "proof", 1, True, "claude-opus-4-8", 1_000_000)) + "\n"
                + json.dumps(row("t2", "record", 1, True, "gemini-4-neon-high", 1_000_000, backend="antigravity")) + "\n",
                encoding="utf-8",
            )
            j_unm = d / "unm.json"
            r_unm = subprocess.run(
                [sys.executable, str(CB / "ladder.py"), str(d), "--low", "unm", "--high", "high",
                 "--metric", "quota", "--json", str(j_unm)],
                capture_output=True, text=True, check=True,
            )
            rep_unm = json.loads(j_unm.read_text(encoding="utf-8"))
            self.assertEqual(rep_unm["arms"]["unm"]["unmeasured_models"], ["claude-opus-4-8", "gemini-4-neon-high"])
            self.assertIn("WARNING: unmeasured models", r_unm.stdout)

    def test_agy_stream_json_tool_capture_and_conversation_reset(self):
        events = [
            {"event": "init", "conversation_id": "conv-1"},
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-1",
                    "step_index": 1,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "usage": {"input_tokens": 1000, "output_tokens": 25, "cache_read_tokens": 500},
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-1",
                    "step_index": 2,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "read_file",
                    "tool_info": {"name": "read_file", "parameters": {"Path": "work/thm.md"}},
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-1",
                    "step_index": 3,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "run_command",
                    "tool_info": {"name": "run_command", "parameters": {"CommandLine": "bin/gate-state work/thm.md"}},
                },
            },
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-1",
                    "status": "SUCCESS",
                    "response": "Reviewed thm.md cleanly.",
                    "num_turns": 2,
                    "usage": {"input_tokens": 1000, "output_tokens": 25, "cache_read_tokens": 500},
                },
            },
        ]
        stream_out = "\n".join(json.dumps(e) for e in events) + "\n"
        res = C.B._parse_agy_stream_json(stream_out, "gemini-4-carbon-medium")
        self.assertEqual(res["conversation_id"], "conv-1")
        self.assertEqual(res["result"], "Reviewed thm.md cleanly.")
        tr = C.agy_events(res, "gemini-4-carbon-medium")
        ev = T.evidence(tr)
        self.assertTrue(any(T.reads(c, "work/thm.md") for c in ev.calls))
        self.assertEqual(ev.final, "Reviewed thm.md cleanly.")
        m = C.usage_metrics(tr)
        self.assertEqual(m["coordinator"]["calls"], 1)
        self.assertEqual(m["coordinator"]["cost_tokens"], 1525)
        self.assertEqual(m["tool_calls"], 2)

        # Verify run_segments threads conversation_id within a segment and resets it on BREAK
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            seen_calls = []

            class DummyProc:
                returncode = 0
                stderr = ""
                def __init__(self, cid):
                    ev_list = [
                        {"event": "init", "conversation_id": cid},
                        {"event": "step_update", "step_update": {
                            "conversation_id": cid, "step_index": 1, "state": "DONE",
                            "step_type": "agent_response", "usage": {"input_tokens": 50, "output_tokens": 10},
                        }},
                        {"event": "result", "result": {"conversation_id": cid, "status": "SUCCESS", "response": "ok"}},
                    ]
                    self.stdout = "\n".join(json.dumps(x) for x in ev_list) + "\n"

            def fake_run(cmd, **kwargs):
                seen_calls.append(cmd)
                # Ensure already-suffixed model omits --effort
                self.assertNotIn("--effort", cmd)
                self.assertIn("--output-format", cmd)
                self.assertEqual(cmd.count("--sandbox"), 1)
                return DummyProc("conv-seg1" if len(seen_calls) == 1 else "conv-seg2")

            task = T.Task(
                "dummy", "proof", "doc", "with-default",
                [T.Segment(["p1", "p2"]), T.Segment([], compact=True), T.Segment(["p3"])],
                lambda proj: None, [], needs_boundary=True,
            )
            with mock.patch.object(C.B.subprocess, "run", side_effect=fake_run):
                tr_segs, err = C.run_segments(task, proj, "gemini-4-neon-high", 30, "fresh",
                                               backend="antigravity", effort="high")
            self.assertEqual(err, "")
            self.assertNotIn("--conversation", seen_calls[0])
            self.assertIn("--conversation", seen_calls[1])
            self.assertEqual(seen_calls[1][seen_calls[1].index("--conversation") + 1], "conv-seg1")
            self.assertNotIn("--conversation", seen_calls[2])
            self.assertIn(T.BREAK, tr_segs)


if __name__ == "__main__":
    unittest.main()
