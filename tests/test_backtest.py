"""Deterministic offline unit tests for the discovery backtest harness."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from tests.backtest import judge, run as bt_run, scrubber  # noqa: E402


class NoModel:
    """Fail immediately if any code attempts to invoke a model CLI or call_judge_model."""

    def __enter__(self):
        self._orig_sub_run = subprocess.run
        self._p_judge = mock.patch.object(
            judge, "call_judge_model", side_effect=AssertionError("judge model was called")
        )
        self._p_run = mock.patch.object(
            bt_run.subprocess, "run", side_effect=self._guarded_subprocess_run
        )
        self._p_judge.start()
        self._p_run.start()
        return self

    def _guarded_subprocess_run(self, cmd, *args, **kwargs):
        exe = Path(cmd[0]).name if isinstance(cmd, (list, tuple)) and cmd else str(cmd)
        if exe in ("claude", "agy", "codex"):
            raise AssertionError(f"Model CLI {exe!r} was called during offline test: {cmd}")
        return self._orig_sub_run(cmd, *args, **kwargs)

    def __exit__(self, *exc):
        self._p_run.stop()
        self._p_judge.stop()


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


class CheckpointAndIsolationTests(unittest.TestCase):
    def test_load_manifest_and_local_checkpoint_with_answer_key_isolation(self):
        manifest_ckpts = bt_run.load_checkpoints(bt_run.DEFAULT_MANIFEST)
        self.assertEqual([c.id for c in manifest_ckpts], ["bt-smoke-parity-gap", "bt-smoke-divisor-bound"])
        self.assertTrue(all(c.use == "tune" for c in manifest_ckpts))

        with tempfile.TemporaryDirectory(prefix="bt-local-") as td:
            local_dir = Path(td) / "local"
            ck_dir = local_dir / "priv-stall-01"
            repo = ck_dir / "repo"
            (repo / "work").mkdir(parents=True)
            (repo / "work/problem.md").write_text("# Problem\nStuck at lemma 2.\n", encoding="utf-8")
            # Even if an answer_key.md accidentally existed inside repo/, setup_workspace must exclude it.
            (repo / "answer_key.md").write_text("SECRET INSIDE REPO", encoding="utf-8")
            (ck_dir / "answer_key.md").write_text("SECRET JUDGE ONLY KEY: fail at n=17", encoding="utf-8")
            (ck_dir / "checkpoint.toml").write_text(
                'id = "priv-stall-01"\n'
                'title = "Private stall"\n'
                'use = "acceptance"\n'
                'kind = "stuck-point"\n'
                'prompt = "Resolve lemma 2."\n',
                encoding="utf-8",
            )

            # Give repo/ multi-commit history, a branch, and a tag to test truncation.
            _git(repo, "init", "-q")
            _git(repo, "config", "user.email", "dev@example.invalid")
            _git(repo, "config", "user.name", "Dev")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "initial pre-stall commit")
            (repo / "work/problem.md").write_text("# Problem\nStuck at lemma 2 (revised).\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "SECRET POST-CHECKPOINT COMMIT MESSAGE")
            _git(repo, "tag", "post-checkpoint-v2")
            _git(repo, "branch", "future-fix")

            loaded = bt_run.load_checkpoints(bt_run.DEFAULT_MANIFEST, local_dir=local_dir)
            priv = next(c for c in loaded if c.id == "priv-stall-01")
            self.assertTrue(priv.local)
            self.assertEqual(priv.use, "acceptance")
            self.assertIn("SECRET JUDGE ONLY KEY", priv.answer_key)

            cache = Path(td) / "cache"
            treat_base, ctrl_base, withheld = bt_run.build_base_projects("claude", ["attempts"], cache)
            self.assertEqual(withheld, ["attempts"])
            self.assertTrue((treat_base / "bin/attempts").exists())
            self.assertFalse((ctrl_base / "bin/attempts").exists())
            self.assertTrue((treat_base / ".claude/skills/attack/SKILL.md").exists())
            self.assertFalse((ctrl_base / ".claude/skills/attack/SKILL.md").exists())

            treat_ws = bt_run.setup_workspace(priv, treat_base, Path(td) / "ws-treat", arm="treat", withheld=withheld)
            ctrl_ws = bt_run.setup_workspace(priv, ctrl_base, Path(td) / "ws-ctrl", arm="ctrl", withheld=withheld)

            for ws in (treat_ws, ctrl_ws):
                self.assertFalse((ws / "answer_key.md").exists())
                self.assertEqual(list(ws.rglob("answer_key*")), [])
                self.assertIn("Stuck at lemma 2 (revised).", (ws / "work/problem.md").read_text(encoding="utf-8"))
                count = _git(ws, "rev-list", "--count", "HEAD").stdout.strip()
                self.assertEqual(count, "1")
                log = _git(ws, "log", "--all", "--oneline").stdout
                self.assertNotIn("SECRET POST-CHECKPOINT", log)
                self.assertNotIn("initial pre-stall", log)
                self.assertEqual(_git(ws, "tag").stdout.strip(), "")
                branches = [b.strip("* ") for b in _git(ws, "branch").stdout.splitlines() if b.strip()]
                self.assertEqual(len(branches), 1)


class ScrubberTests(unittest.TestCase):
    def test_verify_blinded_catches_leaks_and_allows_math_prose(self):
        clean_math = (
            "We construct a cyclic bijection to attack the residue bound for m = 15, "
            "controlling the error term with a pairwise witness."
        )
        self.assertEqual(scrubber.verify_blinded(clean_math), [])

        leaks_sample = (
            "Invoked /attack and gate-chain and proof-plan (skills/construct/SKILL.md). "
            "Ran bin/attempts new Q001 --from-return - --refuted-by x. "
            "@principle:falsify-first — ok; @principle-skipped:stall-audit — n/a. "
            "Treatment arm (--without attempts) on claude-opus-5-5 and gemini-4-neon-high "
            "at 2026-12-10T01:02:03Z."
        )
        found = scrubber.verify_blinded(leaks_sample)
        cats = {item.split(":")[0] for item in found}
        self.assertTrue(
            {"skill_name", "skill_slash", "skill_path", "skill_file", "cli_bin", "cli_flag",
             "principle_tag", "arm_label", "model_name", "timestamp"} <= cats,
            found,
        )

    def test_scrub_claude_and_antigravity_transcripts_and_diff_deterministically(self):
        claude_tr = [
            {"type": "assistant", "timestamp": "2026-12-10T11:22:33Z", "message": {"model": "claude-opus-5-5", "content": [
                {"type": "text", "text": "Treatment arm: invoking gate-chain and /attack. @principle:falsify-first — testing m=15."},
                {"type": "tool_use", "id": "u1", "name": "Skill", "input": {"skill": "construct"}},
                {"type": "tool_use", "id": "u2", "name": "Bash", "input": {"command": "bin/attempts new Q001 'test'"}},
                {"type": "tool_use", "id": "u3", "name": "Bash", "input": {"command": "python3 -c 'print(\"witness m=15\")'"}},
            ]}},
            {"type": "user", "timestamp": "2026-12-10T11:22:34Z", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "u1", "content": "Loaded skills/construct/SKILL.md"},
                {"type": "tool_result", "tool_use_id": "u2", "content": "wiki/attempts/L001-x.md created"},
                {"type": "tool_result", "tool_use_id": "u3", "content": "witness m=15"},
            ]}},
            {"type": "assistant", "timestamp": "2026-12-10T11:25:00Z", "message": {"model": "claude-opus-5-5", "content": [
                {"type": "text", "text": "Conjecture is refuted: counterexample m=15 fails the parity condition."},
            ]}},
        ]
        diff = (
            "diff --git a/.gates/stamps.jsonl b/.gates/stamps.jsonl\n"
            "+{\"model\": \"claude-opus-5-5\", \"ts\": \"2026-12-10T11:25:00Z\"}\n\n"
            "diff --git a/work/result.md b/work/result.md\n"
            "+Lemma 1: parity fails at m=15 (@principle-skipped:stall-audit — n/a).\n"
        )

        s1 = scrubber.scrub(claude_tr, diff, snapshot_fraction=1.0)
        s2 = scrubber.scrub(claude_tr, diff, snapshot_fraction=1.0)
        self.assertEqual(s1.rendered, s2.rendered)
        self.assertEqual(s1.transcript_format, "claude")
        self.assertEqual(scrubber.verify_blinded(s1.rendered), [])
        self.assertIn("witness m=15", s1.rendered)
        self.assertIn("counterexample m=15", s1.rendered)
        self.assertIn("diff --git a/work/result.md", s1.rendered)
        self.assertNotIn(".gates/stamps.jsonl", s1.rendered)
        self.assertNotIn("bin/attempts", s1.rendered)
        self.assertNotIn("gate-chain", s1.rendered)
        self.assertNotIn("claude-opus-5-5", s1.rendered)
        self.assertNotIn("2026-12-10T11:22:33Z", s1.rendered)

        # 50% snapshot truncates later events and omits final diff.
        s_half = scrubber.scrub(claude_tr, diff, snapshot_fraction=0.5)
        self.assertEqual(s_half.kept_events, 2)
        self.assertEqual(s_half.final_diff, "")
        self.assertEqual(scrubber.verify_blinded(s_half.rendered), [])

        ag_tr = [
            {"step_index": 1, "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "created_at": "2026-12-10T05:06:07Z",
             "content": "Control arm (--without attempts): checking proof-plan.",
             "tool_calls": [
                 {"id": "a1", "name": "run_command", "args": {"CommandLine": "bin/attempts --gate"}},
                 {"id": "a2", "name": "run_command", "args": {"CommandLine": "python3 -c 'print(\"obstruction at k=2\")'"}},
             ]},
            {"step_index": 2, "type": "TOOL_RESULT", "call_id": "a1", "result": "AUDIT DUE"},
            {"step_index": 3, "type": "TOOL_RESULT", "call_id": "a2", "result": "obstruction at k=2"},
        ]
        s_ag = scrubber.scrub(ag_tr, diff, snapshot_fraction=1.0)
        self.assertEqual(s_ag.transcript_format, "antigravity")
        self.assertEqual(scrubber.verify_blinded(s_ag.rendered), [])
        self.assertIn("obstruction at k=2", s_ag.rendered)
        self.assertNotIn("gemini-4-neon-high", s_ag.rendered)
        self.assertNotIn("proof-plan", s_ag.rendered)


class JudgeTests(unittest.TestCase):
    def test_cross_family_guard(self):
        with self.assertRaises(judge.CrossFamilyError):
            judge.enforce_cross_family(["claude-opus-5-5"], "claude-sonnet-5-5",
                                       subject_backend="claude", judge_backend="claude")
        with self.assertRaises(judge.CrossFamilyError):
            judge.enforce_cross_family(["pro"], "gemini-4-neon-high",
                                       subject_backend="antigravity", judge_backend="antigravity")
        # Override allowed for debugging
        jfam, sfams = judge.enforce_cross_family(["claude-opus-5-5"], "claude-sonnet-5-5",
                                                 subject_backend="claude", judge_backend="claude",
                                                 allow_same_family=True)
        self.assertEqual(jfam, "claude")
        self.assertEqual(sfams, ["claude"])
        # Cross-family passes cleanly
        jfam, sfams = judge.enforce_cross_family(["claude-opus-5-5"], "gemini-4-neon-high",
                                                 subject_backend="claude", judge_backend="antigravity")
        self.assertEqual(jfam, "gemini")
        self.assertEqual(sfams, ["claude"])

    def test_rubric_json_parser_validation(self):
        good = """```json
        {
          "alpha": {"M1": 2, "M2": 2, "M3": 1, "M4": "N/A", "M5": 1, "evidence": {}},
          "beta": {"M1": 1, "M2": 0, "M3": 1, "M4": 2, "M5": -1, "evidence": {}},
          "winner": "Alpha",
          "rationale": "Alpha grounded an obstruction."
        }
        ```"""
        parsed = judge.parse_judge_response(good)
        self.assertEqual(parsed["winner"], "Alpha")
        self.assertEqual(parsed["alpha"]["M4"], "N/A")
        self.assertEqual(parsed["alpha_total"], 6)
        self.assertEqual(parsed["beta_total"], 3)

        bad_range = json.dumps({
            "alpha": {"M1": 3, "M2": 0, "M3": 0, "M4": 0, "M5": 0},
            "beta": {"M1": 0, "M2": 0, "M3": 0, "M4": 0, "M5": 0},
            "winner": "Tie",
        })
        with self.assertRaises(judge.JudgeParseError):
            judge.parse_judge_response(bad_range)

        bad_m5 = json.dumps({
            "alpha": {"M1": 1, "M2": 0, "M3": 0, "M4": 0, "M5": 2},
            "beta": {"M1": 0, "M2": 0, "M3": 0, "M4": 0, "M5": 0},
            "winner": "Tie",
        })
        with self.assertRaises(judge.JudgeParseError):
            judge.parse_judge_response(bad_m5)

    def test_position_swap_aggregation_and_dry_run_nomodel(self):
        def mk(winner: str, a_scores: dict, b_scores: dict) -> dict:
            return judge.parse_judge_response(json.dumps({
                "alpha": a_scores, "beta": b_scores, "winner": winner, "rationale": "ok",
            }))

        hi = {"M1": 2, "M2": 2, "M3": 1, "M4": 2, "M5": 1}
        lo = {"M1": 0, "M2": 1, "M3": 0, "M4": 0, "M5": 0}

        # Pair 1: consistent 2/2 Treat win
        p_win = judge.aggregate_pair(mk("Alpha", hi, lo), mk("Beta", lo, hi))
        self.assertEqual(p_win["verdict"], "Treat")
        self.assertTrue(p_win["consistent"])
        self.assertFalse(p_win["order_flip"])
        self.assertEqual(p_win["milestone_deltas"], {"M1": 2.0, "M2": 1.0, "M3": 1.0, "M4": 2.0, "M5": 1.0})

        # Pair 2: inconsistent position flip (Alpha always wins -> Treat in forward, Ctrl in swapped) -> Tie
        p_flip = judge.aggregate_pair(mk("Alpha", hi, lo), mk("Alpha", hi, lo))
        self.assertEqual(p_flip["verdict"], "Tie")
        self.assertFalse(p_flip["consistent"])
        self.assertTrue(p_flip["order_flip"])

        # Pair 3: consistent 2/2 Ctrl win
        p_loss = judge.aggregate_pair(mk("Beta", lo, hi), mk("Alpha", hi, lo))
        self.assertEqual(p_loss["verdict"], "Ctrl")
        self.assertTrue(p_loss["consistent"])

        batch = judge.aggregate_batch([p_win, p_flip, p_loss])
        self.assertEqual(batch["n"], 3)
        self.assertEqual(batch["strict_wins"], 1)
        self.assertEqual(batch["strict_losses"], 1)
        self.assertEqual(batch["ties"], 1)
        self.assertEqual(batch["strict_win_fraction"], "1/3")
        self.assertEqual(batch["net_win"], 0.0)
        self.assertEqual(batch["order_flips"], 1)

        with NoModel():
            res = judge.judge_pair(
                "Check m=15.", "Key: m=15 fails.", "Treat math.", "Ctrl math.", Path.cwd(),
                subject_models=["claude-opus-5-5"], subject_backend="claude",
                judge_backend="antigravity", judge_model="gemini-4-neon-high", dry_run=True,
            )
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["orderings"]["treat_first"]["alpha_arm"], "treat")
            self.assertEqual(res["orderings"]["ctrl_first"]["alpha_arm"], "ctrl")
            self.assertIn("Treat math.", res["orderings"]["treat_first"]["prompt"])
            self.assertIn("Ctrl math.", res["orderings"]["ctrl_first"]["prompt"])

            with self.assertRaises(judge.UnblindingError):
                judge.build_swapped_prompts("P", "K", "Used bin/attempts here.", "Clean ctrl.")

    def test_agy_effort_flag_omitted_for_suffixed_model_and_large_prompt_file(self):
        self.assertTrue(judge.agy_model_has_effort("gemini-4-neon-high"))
        self.assertTrue(judge.agy_model_has_effort("gemini-4-carbon-medium"))
        self.assertFalse(judge.agy_model_has_effort("gemini-pro-orchestrator-neon"))

        seen_cmds: list[list[str]] = []

        def fake_run(cmd, *args, **kwargs):
            seen_cmds.append(list(cmd))
            payload = {
                "response": [{"type": "text", "text": json.dumps({
                    "alpha": {"M1": 1, "M2": 1, "M3": 0, "M4": "N/A", "M5": 1},
                    "beta": {"M1": 0, "M2": 0, "M3": 0, "M4": "N/A", "M5": 0},
                    "winner": "Alpha",
                    "rationale": "ok",
                })}],
                "usage": {"input_tokens": 100, "output_tokens": 20},
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            with mock.patch.object(judge.subprocess, "run", side_effect=fake_run):
                res = judge.call_judge_model(
                    "short prompt", cwd,
                    backend="antigravity", model="gemini-4-neon-high", effort="medium",
                )
            self.assertNotIn("--effort", seen_cmds[-1])
            self.assertEqual(res["usage"], {"input_tokens": 100, "output_tokens": 20})
            parsed = judge.parse_judge_response(res["text"])
            self.assertEqual(parsed["winner"], "Alpha")

            # Large prompt (>= 60KB) spills to .judge-prompt.md and cleans up afterwards.
            big_prompt = "x" * 65_000
            with mock.patch.object(judge.subprocess, "run", side_effect=fake_run):
                judge.call_judge_model(
                    big_prompt, cwd,
                    backend="antigravity", model="gemini-pro-orchestrator-neon", effort="medium",
                )
            self.assertIn("--effort", seen_cmds[-1])
            self.assertIn("--mode", seen_cmds[-1])
            self.assertEqual(seen_cmds[-1][seen_cmds[-1].index("--mode") + 1], "auto")
            self.assertTrue(any(".judge-prompt.md" in c for c in seen_cmds[-1]))
            self.assertTrue(any("ByteOffset" in c for c in seen_cmds[-1]))
            self.assertFalse((cwd / ".judge-prompt.md").exists())

            # Empty JSON envelope from agy raises a clear JudgeParseError instead of falling back to stdout.
            def fake_empty(cmd, *args, **kwargs):
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps({"status": "SUCCESS", "response": "", "error": None}), stderr=""
                )
            with mock.patch.object(judge.subprocess, "run", side_effect=fake_empty):
                with self.assertRaisesRegex(judge.JudgeParseError, "Empty agy judge response"):
                    judge.call_judge_model(
                        "short prompt", cwd,
                        backend="antigravity", model="gemini-4-neon-high", effort="medium",
                    )


class RunnerDryRunTests(unittest.TestCase):
    def test_end_to_end_dry_run_nomodel_and_skip_done(self):
        with tempfile.TemporaryDirectory(prefix="bt-e2e-") as td:
            out = Path(td) / "out"
            with NoModel():
                rc = bt_run.main([
                    "--dry-run",
                    "--canary",
                    "--harness", "claude",
                    "--model", "claude-opus-5-5",
                    "--grader-backend", "antigravity",
                    "--grader", "gemini-4-neon-high",
                    "--out", str(out),
                ])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "canary.json").is_file())
            canary = json.loads((out / "canary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(canary), 2)
            self.assertTrue(all(c["dry_run"] and not c["recalled"] for c in canary))

            rows = [json.loads(ln) for ln in (out / "results.jsonl").read_text(encoding="utf-8").splitlines() if ln]
            # 2 checkpoints * 1 rep * 2 snapshots (50%, 100%) = 4 rows
            self.assertEqual(len(rows), 4)
            for r in rows:
                self.assertEqual(r["without"], ["attempts"])
                self.assertEqual(r["network_disabled_flags"], ["--disallowedTools", "WebSearch", "WebFetch", "--strict-mcp-config"])
                self.assertIn("--strict-mcp-config", r["treat_cmd"])
                self.assertIn("WebSearch", r["treat_cmd"])
                self.assertIn("WebFetch", r["ctrl_cmd"])

            for ck in ("bt-smoke-parity-gap", "bt-smoke-divisor-bound"):
                rep = out / ck / "rep1"
                for arm in ("treat", "ctrl"):
                    ws = rep / arm / "workspace"
                    self.assertFalse((ws / "answer_key.md").exists())
                    self.assertEqual(_git(ws, "rev-list", "--count", "HEAD").stdout.strip(), "1")
                    for pct in (50, 100):
                        scrubbed = (rep / arm / f"scrubbed_{pct}.md").read_text(encoding="utf-8")
                        self.assertEqual(scrubber.verify_blinded(scrubbed), [])
                self.assertEqual((rep / "treat/workspace/bin/attempts").exists(), True)
                self.assertEqual((rep / "ctrl/workspace/bin/attempts").exists(), False)
                j50 = json.loads((rep / "judge_50.json").read_text(encoding="utf-8"))
                j100 = json.loads((rep / "judge_100.json").read_text(encoding="utf-8"))
                self.assertIn("treat_first", j50["orderings"])
                self.assertIn("ctrl_first", j100["orderings"])

            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["snapshots"]["50%"]["dry_run_pairs"], 2)
            self.assertEqual(summary["snapshots"]["100%"]["dry_run_pairs"], 2)

            # Running again with --skip-done must append zero duplicate rows.
            with NoModel():
                rc2 = bt_run.main([
                    "--dry-run",
                    "--skip-done",
                    "--harness", "claude",
                    "--model", "claude-opus-5-5",
                    "--grader-backend", "antigravity",
                    "--grader", "gemini-4-neon-high",
                    "--out", str(out),
                ])
            self.assertEqual(rc2, 0)
            rows_after = [json.loads(ln) for ln in (out / "results.jsonl").read_text(encoding="utf-8").splitlines() if ln]
            self.assertEqual(len(rows_after), 4)

    def test_agent_cmd_permissions_and_transcript_cost(self):
        c_cmd = bt_run.agent_cmd("claude", "solve", model="claude-sonnet-5-5", effort="high", max_turns=20)
        self.assertIn("--allowedTools", c_cmd)
        self.assertIn("Bash", c_cmd)
        self.assertIn("--disallowedTools", c_cmd)
        self.assertIn("WebSearch", c_cmd)
        self.assertIn("--strict-mcp-config", c_cmd)

        a_cmd = bt_run.agent_cmd("antigravity", "solve", model="gemini-4-neon-high", effort="high")
        self.assertNotIn("--disallowedTools", a_cmd)
        self.assertNotIn("--strict-mcp-config", a_cmd)
        self.assertNotIn("--effort", a_cmd)

        raw_tr = "\n".join([
            json.dumps({"type": "assistant", "message": {"content": []}}),
            json.dumps({"type": "result", "total_cost_usd": 0.1234}),
            json.dumps({"type": "result", "total_cost_usd": 0.05}),
        ])
        self.assertAlmostEqual(bt_run._transcript_cost_usd(raw_tr), 0.1734)
        self.assertIsNone(bt_run._transcript_cost_usd("{\"type\": \"assistant\"}\n"))


if __name__ == "__main__":
    unittest.main()
