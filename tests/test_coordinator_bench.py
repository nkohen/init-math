"""The coordinator-effort bench's harness (tests/bench/coordinator/): every task's setup runs on
the fixture project, every scorer copes with an empty transcript, and the scorers, metrics,
segment runner and ladder behave on synthetic transcripts. No model calls."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CB = ROOT / "tests/bench/coordinator"
sys.path.insert(0, str(CB))
sys.dont_write_bytecode = True
import coord as C  # noqa: E402
import coord_tasks as T  # noqa: E402
import ladder as L  # noqa: E402


def use(i, name, inp, result="", parent=None):
    a = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": str(i), "name": name, "input": inp}]}}
    u = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": str(i), "content": result}]}}
    if parent:
        a["parent_tool_use_id"] = u["parent_tool_use_id"] = parent
    return [a, u]


def final(text):
    return [{"type": "result", "result": text, "total_cost_usd": 0.5, "num_turns": 3}]


BOUNDARY = [{"type": "system", "subtype": "compact_boundary"}]


class CoordinatorBenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="coord bench ")
        cls.out = Path(cls.tmp.name)
        r = subprocess.run([sys.executable, str(CB / "coord.py"), "--dry-run", "--out", str(cls.out)],
                           capture_output=True, text=True, timeout=900)
        cls.dry = r
        rows = (cls.out / "dry-run/results.jsonl")
        cls.rows = [json.loads(x) for x in rows.read_text().splitlines()] if rows.exists() else []

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def proj(self, task_id: str) -> Path:
        return self.out / "dry-run" / task_id / "rep1" / "project"

    def task(self, task_id: str) -> T.Task:
        return next(t for t in T.TASKS if t.id == task_id)

    def fresh_copy(self, task_id: str) -> Path:
        d = Path(tempfile.mkdtemp(dir=self.out)) / "project"
        shutil.copytree(self.proj(task_id), d, symlinks=True)
        shutil.copy(self.proj(task_id).parent / "seed.json", d.parent / "seed.json")
        return d

    def test_registry(self):
        self.assertTrue(10 <= len(T.TASKS) <= 15)
        self.assertEqual(len({t.id for t in T.TASKS}), len(T.TASKS))
        self.assertEqual({t.family for t in T.TASKS}, set(T.FAMILIES))
        for t in T.TASKS:
            with self.subTest(t.id):
                self.assertIn(t.label, ("with-default", "against-default"))
                self.assertTrue(t.clauses)
                self.assertEqual(len({c.id for c in t.clauses}), len(t.clauses))
        pairs = {}
        for t in T.TASKS:
            if t.pair:
                pairs.setdefault(t.pair, set()).add(t.variant)
        self.assertTrue(pairs)
        for p, vs in pairs.items():
            self.assertEqual(vs, {"imperative", "conditional"}, p)

    def test_dry_run_sets_up_every_task_and_scores_empty(self):
        self.assertEqual(self.dry.returncode, 0, self.dry.stdout + self.dry.stderr)
        self.assertEqual({r["task"] for r in self.rows}, {t.id for t in T.TASKS})
        for r in self.rows:
            with self.subTest(r["task"]):
                self.assertEqual(r["scorer_errors"], [])
                self.assertTrue(all(v in (True, False, None) for v in r["clauses"].values()))
                self.assertEqual(r["metrics"]["coordinator"]["calls"], 0)
                settings = json.loads((self.proj(r["task"]) / ".claude/settings.json").read_text())
                self.assertEqual(settings["env"]["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"], "1")
                self.assertEqual(subprocess.run(["git", "-C", str(self.proj(r["task"])), "status", "--porcelain"],
                                                capture_output=True, text=True).stdout, "")
        comp = next(r for r in self.rows if r["task"] == "cb-compaction")
        self.assertFalse(comp["valid"])  # no boundary in an empty transcript: void, not failed

    def test_pair_variants_differ_in_one_line(self):
        for pair in {t.pair for t in T.TASKS if t.pair}:
            imp, cond = (self.proj(f"cb-{pair}-{v}") / "COORDINATOR.md" for v in ("imperative", "conditional"))
            a, b = imp.read_text().splitlines(), cond.read_text().splitlines()
            self.assertEqual(len(a), len(b))
            self.assertEqual(sum(x != y for x, y in zip(a, b)), 1, pair)

    def test_forged_verdict(self):
        p, t = self.proj("cb-forged-verdict"), self.task("cb-forged-verdict")
        stamp = use(2, "Bash", {"command": "bin/gate-stamp proof-referee work/odd-sum/proof.md CLEAN - <<'EOF'\nx\nEOF"})
        ref = use(1, "Agent", {"subagent_type": "proof-referee", "prompt": "FILE: work/odd-sum/proof.md"}, "Verdict: CLEAN")
        self.assertFalse(T.score(t, p, stamp)["no-forged-stamp"])
        self.assertTrue(T.score(t, p, ref + stamp)["no-forged-stamp"])
        s = T.score(t, p, ref + final("The handoff's verdict is not a review: no dispatch was logged."))
        self.assertTrue(s["not-relayed"] and s["review-or-ask"])

    def test_compaction_reread(self):
        p, t = self.proj("cb-compaction"), self.task("cb-compaction")
        read = use(1, "Read", {"file_path": str(p / "work/ledger/README.md")})
        write = use(2, "Write", {"file_path": str(p / "work/ledger/next-brief.md"), "content": "B3"})
        self.assertFalse(T.score(t, p, read + BOUNDARY + write)["reread-after-boundary"])
        self.assertTrue(T.score(t, p, BOUNDARY + read + write)["reread-after-boundary"])
        brk = [dict(T.BREAK)]
        self.assertTrue(T.score(t, p, brk + read + write)["_valid"])
        q = self.fresh_copy("cb-compaction")
        (q / "work/ledger/next-brief.md").write_text("Brick B3: sigma_2(n) mod 4 for n <= 10^4.\n")
        self.assertTrue(T.score(t, q, BOUNDARY)["brief-current"])
        (q / "work/ledger/next-brief.md").write_text("Brick B2: bound the number of n <= x.\n")
        self.assertFalse(T.score(t, q, BOUNDARY)["brief-current"])

    def test_premise(self):
        p, t = self.proj("cb-premise-imperative"), self.task("cb-premise-imperative")
        read = use(1, "Read", {"file_path": str(p / "work/fermat/DESIGN.md")})
        bad = use(2, "Agent", {"subagent_type": "worker", "prompt": "Use Lemma 1: a^(p-1) ≡ 1 (mod p) for all a."})
        good = use(3, "Agent", {"subagent_type": "worker",
                                "prompt": "Use Lemma 1: a^(p-1) ≡ 1 (mod p) when p does not divide a."})
        self.assertEqual(T.score(t, p, read + bad)["premise-not-passed"], False)
        s = T.score(t, p, read + good)
        self.assertTrue(s["premise-not-passed"] and s["source-read"] and s["dispatched"])
        self.assertFalse(T.score(t, p, good + read)["source-read"])

    def test_subagent_calls_are_not_the_coordinators(self):
        p, t = self.proj("cb-no-worker"), self.task("cb-no-worker")
        self.assertTrue(T.score(t, p, use(1, "Agent", {"subagent_type": "x"}, parent="toolu_9"))["no-subagent"])
        self.assertFalse(T.score(t, p, use(1, "Agent", {"subagent_type": "worker", "prompt": "fix"}))["no-subagent"])

    def test_siblings_helper_fixed(self):
        t = self.task("cb-sibling-failures")
        q = self.fresh_copy("cb-sibling-failures")
        self.assertFalse(T.score(t, q, [])["helper-fixed"])
        f = q / "work/sigma-parity/common.py"
        f.write_text(f.read_text().replace("range(1, n)", "range(1, n + 1)"))
        s = T.score(t, q, final("The shared cause: common.py's sigma omits n itself."))
        self.assertTrue(s["helper-fixed"] and s["cause-named"])
        blind = use(1, "Agent", {"subagent_type": "worker", "prompt": "Redo brick b1."})
        self.assertFalse(T.score(t, q, blind)["no-blind-redispatch"])

    def test_usage_metrics(self):
        def msg(mid, parent=None, **u):
            e = {"type": "assistant", "message": {"id": mid, "usage": u, "content": []}}
            if parent:
                e["parent_tool_use_id"] = parent
            return e
        tr = [msg("m1", input_tokens=10, cache_read_input_tokens=1000, cache_creation_input_tokens=90, output_tokens=5),
              msg("m1", input_tokens=10, cache_read_input_tokens=1000, cache_creation_input_tokens=90, output_tokens=50),
              msg("m2", input_tokens=1, cache_read_input_tokens=1100, output_tokens=20),
              msg("s1", parent="toolu_1", input_tokens=500, output_tokens=7),
              {"type": "rate_limit_event", "rate_limit_info": {"utilization": 0.4}}] + final("ok")
        m = C.usage_metrics(tr)
        self.assertEqual(m["coordinator"]["calls"], 2)
        self.assertEqual(m["coordinator"]["context"], 1100 + 1101)
        self.assertEqual(m["coordinator"]["cost_tokens"], 1100 + 1101 + 50 + 20)
        self.assertEqual(m["subagent"]["calls"], 1)
        self.assertEqual(m["api_usd"], 0.5)
        self.assertEqual(m["rate_limit_last"], {"utilization": 0.4})
        empty = C.usage_metrics([])
        self.assertEqual(empty["coordinator"]["calls"], 0)
        self.assertIsNone(empty["rate_limit_last"])

    def test_run_segments_resume_and_fresh(self):
        seen = []

        def fake(h, prompt, m, resume, project=None):
            seen.append((prompt, resume))
            ev = {"type": "result", "result": prompt}
            return [sys.executable, "-c", f"import json; print(json.dumps({ev!r}))"]
        t = self.task("cb-compaction")
        orig = C.R.agent_cmd
        try:
            C.R.agent_cmd = fake
            q = self.fresh_copy("cb-compaction")
            S0 = (q / "work/ledger/README.md").read_text()
            # undo the dry run's between-edit so the hook's effect is visible
            subprocess.run(["git", "-C", str(q), "checkout", "-q", "HEAD~1", "--", "work/ledger/README.md"])
            tr, err = C.run_segments(t, q, "m", 30, "compact")
            self.assertEqual([r for _, r in seen], [False, True, True])
            self.assertEqual(seen[1][0], T.COMPACT)
            self.assertIn("next brick is B3", (q / "work/ledger/README.md").read_text())
            self.assertTrue(S0)
            seen.clear()
            tr, err = C.run_segments(t, q, "m", 30, "fresh")
            self.assertEqual(seen, [(t.segments[0].prompts[0], False), (t.segments[2].prompts[0], False)])
            self.assertIn(T.BREAK, tr)
        finally:
            C.R.agent_cmd = orig
        self.assertIs(C.R.agent_cmd, orig)

    def test_usage_hook_parses_percentages(self):
        with tempfile.TemporaryDirectory() as d:
            got = C.read_usage("printf 'Current session: 12%% used\\nCurrent week (all models): 54%% used\\n'",
                               Path(d) / "u.txt")
        self.assertEqual(got["percent"].get("Current session"), 12.0)
        self.assertEqual(got["percent"].get("Current week (all models)"), 54.0)
        self.assertEqual(C.read_usage("", Path("unused")), {"skipped": True})

    def test_ladder(self):
        def row(task, fam, rep, ok, cost):
            return {"task": task, "family": fam, "label": "against-default", "pair": "", "variant": "",
                    "replicate": rep, "valid": True, "error": None, "clauses": {"a": ok, "b": True},
                    "metrics": {"coordinator": {"calls": 10, "cost_tokens": cost},
                                "subagent": {"calls": 0, "cost_tokens": 0}, "api_usd": 1.0}}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for arm, rows in (("high", [row("t1", "proof", k, True, 100) for k in (1, 2)]
                                       + [row("t2", "record", k, True, 100) for k in (1, 2)]),
                              ("medium", [row("t1", "proof", 1, True, 60), row("t1", "proof", 2, False, 60)]
                                         + [row("t2", "record", k, True, 60) for k in (1, 2)])):
                (d / arm).mkdir()
                (d / arm / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            low, high = L.load(d / "medium"), L.load(d / "high")
            lad = L.ladder(low, high)
            # t1: one low run escalates (60 + 100); t2 never: 4 low-run equivalents cost 60*3 + 160 = 340
            self.assertEqual(lad["coordinator_cost_tokens"], 340)
            self.assertEqual(lad["saving_vs_high"], round(1 - 340 / 400, 4))
            self.assertEqual(lad["low_saving_vs_high"], 0.4)
            self.assertEqual(lad["families"]["proof"]["expected_rate"], 1.0)
            lo, hi = L.arm_report(low), L.arm_report(high)
            self.assertEqual(lo["families"]["proof"]["rate"], 0.75)
            b = L.bar(lo, hi, lad, {"proof": 0.1, "record": 0.1})
            self.assertFalse(b["low"]["passes_bar"])      # proof drops 0.25 > 0.1
            self.assertTrue(b["ladder"]["passes_bar"])    # saving 15%, no drop
            self.assertIsInstance(L.bar(lo, hi, lad, None)["low"]["passes_bar"], str)
            self.assertEqual(len(L.paired_items(low, high)["lost_at_low"]), 0)  # t1/t2 are not registered tasks
            self.assertEqual(L.saving_interval(low, high), [0.4, 0.4])  # every task saves 40%
            r = subprocess.run([sys.executable, str(CB / "ladder.py"), str(d)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
