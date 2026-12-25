"""Tests for the generated project's hook runtime (templates/core/files/hooks/_payload.py)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "skills/init-math/scripts/templates/core/files/hooks"
PAYLOADS = ROOT / "tests" / "payloads"
sys.dont_write_bytecode = True  # never write __pycache__ into the templates
sys.path.insert(0, str(HOOKS))

import _payload  # noqa: E402


def load(rel: str) -> dict:
    return json.loads((PAYLOADS / rel).read_text())


class NormalizeClaude(unittest.TestCase):
    def test_bash(self):
        ev = _payload.normalize(load("claude/pre-bash.json"), "claude")
        self.assertEqual((ev.event, ev.action, ev.command, ev.background),
                         ("PreToolUse", "shell", "rm -rf scratch", True))
        self.assertEqual(ev.transcript_path, "/tmp/t.jsonl")

    def test_edit(self):
        ev = _payload.normalize(load("claude/pre-edit.json"), "claude")
        self.assertEqual(ev.action, "edit")
        self.assertEqual(ev.paths, ["/tmp/proj/wiki/conjectures/C001-x.md"])

    def test_spawn(self):
        ev = _payload.normalize(load("claude/pre-agent.json"), "claude")
        self.assertEqual((ev.action, ev.agent_type), ("spawn", "claim-auditor"))
        self.assertIn("C001", ev.prompt)

    def test_stop(self):
        ev = _payload.normalize(load("claude/stop.json"), "claude")
        self.assertEqual((ev.event, ev.action), ("Stop", None))

    def test_live_captured(self):
        """Payloads captured from real headless Claude sessions (tests/probe, 2026-10-08; the
        Skill payload 2026-10-25, one Haiku session loading a probe skill)."""
        want = {"live-pre-bash": ("PreToolUse", "shell"), "live-post-bash": ("PostToolUse", "shell"),
                "live-pre-write": ("PreToolUse", "edit"), "live-post-write": ("PostToolUse", "edit"),
                "live-pre-agent": ("PreToolUse", "spawn"), "live-stop": ("Stop", None),
                "live-post-skill": ("PostToolUse", "skill")}
        for name, (event, action) in want.items():
            with self.subTest(name):
                ev = _payload.normalize(load(f"claude/{name}.json"), "claude")
                self.assertEqual((ev.event, ev.action), (event, action))
                if action == "edit":
                    self.assertTrue(ev.paths and ev.paths[0].endswith("notes/x.md"), ev.paths)
                if action == "spawn":
                    self.assertEqual(ev.agent_type, "probe-reviewer")
                if action == "shell":
                    self.assertEqual(ev.command, "ls")
        ev = _payload.normalize(load("claude/live-post-bash-failure.json"), "claude")
        self.assertEqual((ev.event, ev.action, ev.command),
                         ("PostToolUseFailure", "shell", "ls /nonexistent-probe-dir"))

    def test_live_captured_in_subagent(self):
        """A call made inside a Claude subagent names the subagent (Claude Code 2.1.332, probe
        2026-11-25): `agent_type` and `agent_id`. The main
        thread's own calls carry neither."""
        want = {"live-pre-write-in-subagent": ("PreToolUse", "edit"),
                "live-post-write-in-subagent": ("PostToolUse", "edit"),
                "live-pre-bash-in-subagent": ("PreToolUse", "shell")}
        for name, (event, action) in want.items():
            with self.subTest(name):
                raw = load(f"claude/{name}.json")
                ev = _payload.normalize(raw, "claude")
                self.assertEqual((ev.event, ev.action, ev.agent_type), (event, action, "worker"))
                self.assertTrue(raw.get("agent_id"))
        for name in ("live-pre-write", "live-pre-bash"):
            with self.subTest(name):
                raw = load(f"claude/{name}.json")
                self.assertEqual(_payload.normalize(raw, "claude").agent_type, "")
                self.assertNotIn("agent_id", raw)

    def test_live_failure_reaches_reflect_hook(self):
        """The live PostToolUseFailure payload, piped through the real failure hook, is logged."""
        hook = ROOT / "skills/init-math/scripts/templates/modules/17-reflect/files/hooks/reflect-on-failure.py"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "hooks").mkdir()
            for src in (HOOKS / "_payload.py", hook):
                (root / "hooks" / src.name).write_text(src.read_text())
            (root / "project.toml").write_text('[stack]\nresearch_commands = ["ls"]\n')
            env = {**os.environ, "CLAUDE_PROJECT_DIR": d, "PYTHONDONTWRITEBYTECODE": "1"}
            env.pop("HOOKS_QUIET", None)
            r = subprocess.run([sys.executable, str(root / "hooks" / hook.name), "--harness", "claude"],
                               input=(PAYLOADS / "claude/live-post-bash-failure.json").read_text(),
                               capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)  # first occurrence: logged, silent
            rows = [json.loads(l) for l in (root / "logs/failures.jsonl").read_text().splitlines()]
            self.assertEqual(rows[0]["signature"], "ls-exit-nonzero")
            self.assertIn("No such file", rows[0]["excerpt"])

    def test_missing_transcript(self):
        p = load("claude/stop.json")
        del p["transcript_path"]
        self.assertIsNone(_payload.normalize(p, "claude").transcript_path)


class NormalizeCodex(unittest.TestCase):
    def test_argv_command(self):
        """A list command (Codex shape, unverified) becomes the shell text that runs."""
        def cmd(argv):
            return _payload.normalize({"hook_event_name": "PreToolUse", "tool_name": "shell",
                                       "tool_input": {"command": argv}}, "codex").command
        self.assertEqual(cmd(["bash", "-lc", "rm -rf x && ls"]), "rm -rf x && ls")
        self.assertEqual(cmd(["/bin/zsh", "-c", "ls"]), "ls")
        self.assertEqual(cmd(["git", "commit", "-m", "two words"]), "git commit -m 'two words'")

    def test_apply_patch_paths(self):
        ev = _payload.normalize(load("codex/apply-patch-synthetic.json"), "codex")
        self.assertEqual(ev.action, "edit")
        self.assertEqual(sorted(ev.paths),
                         ["new/name.md", "notes/new.md", "old/name.md", "wiki/conjectures/C001-x.md"])

    def test_captured(self):
        captured = [p for p in sorted((PAYLOADS / "codex").glob("*.json")) if "synthetic" not in p.name]
        if not captured:
            self.skipTest("no captured Codex payloads yet (tests/probe/codex-probe.md)")
        # what each captured payload must normalize to (event, action, paths, agent_type, hidden)
        want = {
            "pre-apply-patch.json": ("PreToolUse", "edit", ["notes/y.md"], "", False),
            "post-apply-patch.json": ("PostToolUse", "edit", ["notes/y.md"], "", False),
            "pre-bash-in-subagent.json": ("PreToolUse", "shell", [], "probe-reviewer", False),
            "post-bash-in-subagent.json": ("PostToolUse", "shell", [], "probe-reviewer", False),
            "pre-spawn.json": ("PreToolUse", "spawn", [], "probe-reviewer", True),
            "pre-wait-agent.json": ("PreToolUse", "other", [], "", False),
            "subagent-start.json": ("SubagentStart", None, [], "probe-reviewer", False),
            "subagent-stop.json": ("SubagentStop", None, [], "probe-reviewer", False),
            "stop.json": ("Stop", None, [], "", False),
        }
        self.assertEqual(sorted(p.name for p in captured), sorted(want))
        for p in captured:
            with self.subTest(p.name):
                ev = _payload.normalize(json.loads(p.read_text()), "codex")
                self.assertEqual((ev.event, ev.action, ev.paths, ev.agent_type, ev.prompt_hidden),
                                 want[p.name])
                self.assertTrue(ev.transcript_path)
                if ev.prompt_hidden:
                    self.assertEqual(ev.prompt, "")
        stop = _payload.normalize(json.loads((PAYLOADS / "codex" / "subagent-stop.json").read_text()), "codex")
        self.assertEqual(stop.report, "pong")
        sh = _payload.normalize(json.loads((PAYLOADS / "codex" / "pre-bash-in-subagent.json").read_text()), "codex")
        self.assertEqual(sh.command, "head -n 1 .agents/skills/probe/SKILL.md")

    def test_shell_list_command(self):
        ev = _payload.normalize({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                 "tool_input": {"command": ["bash", "-lc", "ls"]}}, "codex")
        self.assertEqual(ev.command, "ls")


class Responses(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        self.ev = _payload.Event(harness="claude", event="PreToolUse", action="shell", root=self.root)

    def tearDown(self):
        self._t.cleanup()

    def test_nudge_once(self):
        with mock.patch.dict(os.environ, {"HOOKS_QUIET": ""}):
            with self.assertRaises(SystemExit) as cm:
                _payload.nudge_once(self.ev, "h", "k", "msg")
            self.assertEqual(cm.exception.code, 2)
            with self.assertRaises(SystemExit) as cm:
                _payload.nudge_once(self.ev, "h", "k", "msg")
            self.assertEqual(cm.exception.code, 0)
        self.assertTrue((Path(self.root) / "logs/nudges.jsonl").exists())

    def test_logged_rows_record_the_session(self):
        """A row a hook logs through run() carries the payload's session id (rows group
        by chat); with no session id, none is added."""
        def main(ev):
            _payload.log(ev.root, "feedback", {"kind": "bypass", "text": "x"})
        for payload, want in (({"hook_event_name": "Stop", "session_id": "s-77"}, "s-77"),
                              ({"hook_event_name": "Stop"}, None)):
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.root}), \
                    mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                    mock.patch.object(sys, "argv", ["hook", "--harness", "codex"]):
                with self.assertRaises(SystemExit):
                    _payload.run(main, "h")
            row = json.loads((Path(self.root) / "logs/feedback.jsonl").read_text().splitlines()[-1])
            self.assertEqual(row.get("session"), want)
            self.assertEqual(row.get("session_src"), "payload" if want else None)

    def test_quiet(self):
        with mock.patch.dict(os.environ, {"HOOKS_QUIET": "1"}):
            with self.assertRaises(SystemExit) as cm:
                _payload.nudge_once(self.ev, "h", "k2", "msg")
            self.assertEqual(cm.exception.code, 0)

    def test_mark_alive_only_for_harness_events(self):
        """A harness payload (it has a session id) leaves the marker bin/selftest and the
        commit gate look for; a hand-made payload does not."""
        marker = Path(self.root) / "logs/state" / _payload.ALIVE
        _payload.mark_alive(_payload.Event(harness="codex", event="Stop", action=None,
                                           root=self.root))
        self.assertFalse(marker.exists())
        _payload.mark_alive(_payload.Event(harness="codex", event="Stop", action=None,
                                           root=self.root, session_id="s1",
                                           raw={"model": "big-model"}))
        rec = json.loads(marker.read_text())
        self.assertEqual((rec["harness"], rec["main_session"], rec["main_model"]),
                         ("codex", "s1", "big-model"))
        # a subagent's hook refreshes the marker but not the main thread's model
        _payload.mark_alive(_payload.Event(harness="codex", event="PreToolUse", action="shell",
                                           root=self.root, session_id="s1", agent_type="worker",
                                           raw={"model": "small-model"}))
        self.assertEqual(json.loads(marker.read_text())["main_model"], "big-model")
        # Every payload captured from a live session carries a session id, so a real
        # session always leaves the marker (no permanent "hooks never ran" warning).
        for rel in ("codex/stop.json", "codex/subagent-start.json", "codex/pre-apply-patch.json",
                    "codex/post-bash-in-subagent.json", "claude/live-stop.json",
                    "claude/live-pre-bash.json"):
            with self.subTest(rel):
                ev = _payload.normalize(load(rel), rel.split("/")[0])
                self.assertTrue(ev.session_id)

    def test_stop_continue_codex_json(self):
        ev = _payload.Event(harness="codex", event="Stop", action=None, root=self.root)
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf), self.assertRaises(SystemExit) as cm:
            _payload.stop_continue(ev, "h", "k", "keep going")
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(json.loads(buf.getvalue())["decision"], "block")


class AntigravityRuntime(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name

    def tearDown(self):
        self._t.cleanup()

    def test_all_captured_payloads_normalize(self):
        captured = sorted((PAYLOADS / "antigravity").glob("*.json"))
        self.assertEqual(len(captured), 16, [p.name for p in captured])
        want = {
            "session-start.json": ("SubagentStart", None),
            "pre-invocation-0.json": ("PreInvocation", None),
            "pre-invocation-6.json": ("PreInvocation", None),
            "post-invocation.json": ("PostInvocation", None),
            "pre-read-file.json": ("PreToolUse", "other"),
            "pre-run-command.json": ("PreToolUse", "shell"),
            "post-run-command.json": ("PostToolUse", "shell"),
            "post-run-command-failure.json": ("PostToolUse", "shell"),
            "pre-write-file.json": ("PreToolUse", "edit"),
            "post-write-file.json": ("PostToolUse", "edit"),
            "pre-edit-file.json": ("PreToolUse", "edit"),
            "post-edit-file.json": ("PostToolUse", "edit"),
            "pre-ask-question.json": ("PreToolUse", "ask"),
            "pre-schedule.json": ("PreToolUse", "wakeup"),
            "stop.json": ("SubagentStop", None),
            "stop-after-continue.json": ("SubagentStop", None),
        }
        for p in captured:
            with self.subTest(p.name):
                ev = _payload.normalize(json.loads(p.read_text()), "antigravity")
                self.assertEqual((ev.event, ev.action), want[p.name])
                self.assertEqual(ev.harness, "antigravity")
                self.assertTrue(ev.session_id)
                if ev.action == "edit":
                    self.assertTrue(ev.paths)
                if ev.action == "shell":
                    self.assertTrue(ev.command)

    def test_allow_and_block_and_stop_continue(self):
        # PreToolUse allow outputs empty stdout; Stop allow outputs {}
        buf = io.StringIO()
        with mock.patch.object(_payload, "_ACTIVE_HARNESS", "antigravity"), \
                mock.patch.object(_payload, "_ACTIVE_EVENT", "PreToolUse"), \
                mock.patch("sys.stdout", buf), self.assertRaises(SystemExit) as cm:
            _payload.allow()
        self.assertEqual((cm.exception.code, buf.getvalue()), (0, ""))

        buf2 = io.StringIO()
        with mock.patch.object(_payload, "_ACTIVE_HARNESS", "antigravity"), \
                mock.patch.object(_payload, "_ACTIVE_EVENT", "Stop"), \
                mock.patch("sys.stdout", buf2), self.assertRaises(SystemExit) as cm:
            _payload.allow()
        self.assertEqual((cm.exception.code, json.loads(buf2.getvalue())), (0, {}))

        buf3 = io.StringIO()
        with mock.patch.object(_payload, "_ACTIVE_HARNESS", "antigravity"), \
                mock.patch.object(_payload, "_ACTIVE_EVENT", "PreToolUse"), \
                mock.patch("sys.stdout", buf3), self.assertRaises(SystemExit) as cm:
            _payload.block("nope")
        self.assertEqual((cm.exception.code, json.loads(buf3.getvalue())), (0, {"decision": "deny", "reason": "nope"}))

        raw_stop = load("antigravity/stop.json")
        main_stop = _payload.normalize({**raw_stop, "rootConversationId": raw_stop["conversationId"]}, "antigravity")
        main_stop.root = self.root
        buf4 = io.StringIO()
        with mock.patch.dict(os.environ, {"HOOKS_QUIET": ""}), \
                mock.patch("sys.stdout", buf4), self.assertRaises(SystemExit) as cm:
            _payload.stop_continue(main_stop, "h", "k1", "keep going")
        self.assertEqual((cm.exception.code, json.loads(buf4.getvalue())),
                         (0, {"decision": "continue", "reason": "[h] keep going"}))

        # Child swarm/subagent Stop (rootConversationId != conversationId) -> SubagentStop -> allows {}
        child_stop = _payload.normalize(raw_stop, "antigravity")
        child_stop.root = self.root
        buf4b = io.StringIO()
        with mock.patch.dict(os.environ, {"HOOKS_QUIET": ""}), \
                mock.patch("sys.stdout", buf4b), self.assertRaises(SystemExit) as cm:
            _payload.stop_continue(child_stop, "h", "k1b", "keep going")
        self.assertEqual((cm.exception.code, json.loads(buf4b.getvalue())), (0, {}))

        # stop-after-continue has executionNum == 1 -> stop_hook_active True -> allows silently
        raw_cont = load("antigravity/stop-after-continue.json")
        ev_cont = _payload.normalize({**raw_cont, "rootConversationId": raw_cont["conversationId"]}, "antigravity")
        ev_cont.root = self.root
        self.assertTrue(ev_cont.raw["stop_hook_active"])
        buf5 = io.StringIO()
        with mock.patch.dict(os.environ, {"HOOKS_QUIET": ""}), \
                mock.patch.object(_payload, "_ACTIVE_HARNESS", "antigravity"), \
                mock.patch.object(_payload, "_ACTIVE_EVENT", "Stop"), \
                mock.patch("sys.stdout", buf5), self.assertRaises(SystemExit) as cm:
            _payload.stop_continue(ev_cont, "h", "k2", "keep going")
        self.assertEqual((cm.exception.code, json.loads(buf5.getvalue())), (0, {}))

    def test_post_nudge_drain_and_child_and_by_harness(self):
        ev = _payload.Event(harness="antigravity", event="PostToolUse", action="edit",
                            root=self.root, session_id="cid-p1")
        with mock.patch.object(_payload, "_ACTIVE_HARNESS", "antigravity"), \
                mock.patch.object(_payload, "_ACTIVE_EVENT", "PostToolUse"), \
                mock.patch("sys.stdout", io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            _payload.post_nudge(ev, "h-test", "fix something")
        self.assertEqual(cm.exception.code, 0)
        drain_path = ROOT / "skills/init-math/scripts/base/templates/core/files/@antigravity/hooks/antigravity-drain.py"
        r = subprocess.run([sys.executable, str(drain_path), "--harness", "antigravity"],
                           input=json.dumps({"hookEventName": "PreInvocation", "conversationId": "cid-p1", "cwd": self.root}),
                           capture_output=True, text=True,
                           env={**os.environ, "CLAUDE_PROJECT_DIR": self.root, "PYTHONPATH": str(HOOKS)})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertIn("[h-test] fix something", out["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Child discrimination via rootConversationId != conversationId
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.root}):
            parent = _payload.normalize({
                "hookEventName": "PreToolUse", "conversationId": "root-1",
                "rootConversationId": "root-1", "cwd": self.root,
                "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "proof-referee", "Prompt": "check"}},
            }, "antigravity")
            self.assertEqual((parent.action, parent.agent_type), ("spawn", "proof-referee"))
            child = _payload.normalize({
                "hookEventName": "Stop", "conversationId": "child-1",
                "rootConversationId": "root-1", "cwd": self.root,
                "last_assistant_message": "CLEAN",
            }, "antigravity")
            self.assertEqual((child.event, child.agent_type, child.report), ("SubagentStop", "proof-referee", "CLEAN"))

        # Per-harness mark_alive
        _payload.mark_alive(_payload.Event(harness="claude", event="Stop", action=None,
                                           root=self.root, session_id="c1", raw={"model": "opus"}))
        _payload.mark_alive(_payload.Event(harness="antigravity", event="Stop", action=None,
                                           root=self.root, session_id="a1", raw={"model": "gemini-4-neon-high"}))
        rec = json.loads((Path(self.root) / "logs/state" / _payload.ALIVE).read_text())
        self.assertEqual(rec["by_harness"]["claude"]["main_model"], "opus")
        self.assertEqual(rec["by_harness"]["antigravity"]["main_model"], "gemini-4-neon-high")

    def test_antigravity_sessions_dedup_denied_and_post_tool_binding(self):
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.root}):
            # Multiple PreToolUse hooks for one invoke_subagent share toolCall.id -> only 1 pending row
            for _ in range(5):
                _payload.normalize({
                    "hookEventName": "PreToolUse", "conversationId": "root-2",
                    "rootConversationId": "root-2", "cwd": self.root,
                    "toolCall": {"id": "call_denied", "name": "invoke_subagent",
                                 "args": {"TypeName": "worker", "Prompt": "t1"}},
                }, "antigravity")
            st = json.loads((Path(self.root) / "logs/state" / _payload.AG_SESSIONS).read_text())
            self.assertEqual(len(st["pending"]), 1)

            # Denied PreToolUse leaves call_denied in pending; subsequent accepted worker + claim-auditor
            # must bind cleanly via PostToolUse result AND LIFO fallback on early SessionStart.
            _payload.normalize({
                "hookEventName": "PreToolUse", "conversationId": "root-2",
                "rootConversationId": "root-2", "cwd": self.root,
                "toolCall": {"id": "call_w", "name": "invoke_subagent",
                             "args": {"TypeName": "worker", "Prompt": "t2"}},
            }, "antigravity")
            _payload.normalize({
                "hookEventName": "PostToolUse", "conversationId": "root-2",
                "rootConversationId": "root-2", "cwd": self.root,
                "toolCall": {"id": "call_w", "name": "invoke_subagent",
                             "args": {"TypeName": "worker", "Prompt": "t2"}},
                "result": json.dumps({"conversationId": "child-w"}),
            }, "antigravity")
            _payload.normalize({
                "hookEventName": "PreToolUse", "conversationId": "root-2",
                "rootConversationId": "root-2", "cwd": self.root,
                "toolCall": {"id": "call_ca", "name": "invoke_subagent",
                             "args": {"TypeName": "claim-auditor", "Prompt": "audit"}},
            }, "antigravity")
            # Simulate child-ca SessionStart arriving before parent's PostToolUse
            early_start = _payload.normalize({
                "hookEventName": "SessionStart", "conversationId": "child-ca",
                "rootConversationId": "root-2", "cwd": self.root,
            }, "antigravity")
            self.assertEqual((early_start.event, early_start.agent_type), ("SubagentStart", "claim-auditor"))
            _payload.normalize({
                "hookEventName": "PostToolUse", "conversationId": "root-2",
                "rootConversationId": "root-2", "cwd": self.root,
                "toolCall": {"id": "call_ca", "name": "invoke_subagent",
                             "args": {"TypeName": "claim-auditor", "Prompt": "audit"}},
                "result": json.dumps({"conversationId": "child-ca"}),
            }, "antigravity")
            stop_w = _payload.normalize({
                "hookEventName": "Stop", "conversationId": "child-w",
                "rootConversationId": "root-2", "cwd": self.root, "last_assistant_message": "done",
            }, "antigravity")
            stop_ca = _payload.normalize({
                "hookEventName": "Stop", "conversationId": "child-ca",
                "rootConversationId": "root-2", "cwd": self.root, "last_assistant_message": "PASS",
            }, "antigravity")
            self.assertEqual(stop_w.agent_type, "worker")
            self.assertEqual(stop_ca.agent_type, "claim-auditor")

    def test_usage_parser_and_non_collision(self):
        import importlib.util
        upath = ROOT / "skills/init-math/scripts/base/templates/modules/13-usage/files/hooks/_usage.py"
        spec = importlib.util.spec_from_file_location("_usage_ag_test", upath)
        usage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(usage)
        p1 = Path(self.root) / "brain/cid-one/.system_generated/logs/transcript_full.jsonl"
        p2 = Path(self.root) / "brain/cid-two/.system_generated/logs/transcript_full.jsonl"
        self.assertEqual((usage.src_of(p1), usage.src_of(p2)), ("cid-one", "cid-two"))
        p1.parent.mkdir(parents=True)
        p1.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-09T10:00:00Z", "content": "hi"}) + "\n"
            + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-09T10:00:01Z",
                          "model": "gemini-4-neon-high", "input_tokens": 100, "cache_read_tokens": 500, "output_tokens": 40}) + "\n"
        )
        self.assertEqual(usage.detect_format(p1), "antigravity")
        rows, probs = usage.collect(Path(self.root), [(p1, "")])
        self.assertEqual(probs, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["harness"], rows[0]["src"], rows[0]["output"]), ("antigravity", "cid-one", 40))

    def test_antigravity_bg_threshold_transcript_and_fail_open(self):
        ev_bg = _payload.normalize({
            "hookEventName": "PreToolUse", "conversationId": "ag-bg", "rootConversationId": "ag-bg",
            "cwd": self.root, "toolCall": {"name": "run_command", "args": {"CommandLine": "sleep 5", "WaitMsBeforeAsync": 1000}},
        }, "antigravity")
        self.assertTrue(ev_bg.background)

        self.assertEqual(_payload.ag_user_text("<USER_REQUEST>\nPlease activate Q001.\n</USER_REQUEST>\n<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>"),
                         "Please activate Q001.")
        self.assertIsNone(_payload.ag_user_text("<system-reminder>ignore</system-reminder>"))

        t = Path(self.root) / "ag-child.jsonl"
        t.write_text("\n".join([
            json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nReview.\n</USER_REQUEST>"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "Reviewed: x.md\nVerdict: CLEAN"}),
        ]) + "\n")
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.root}):
            stop = _payload.normalize({
                "hookEventName": "Stop", "conversationId": "child-9", "rootConversationId": "ag-bg",
                "cwd": self.root, "transcriptPath": str(t),
            }, "antigravity")
        self.assertEqual(stop.event, "SubagentStop")
        self.assertEqual(stop.report, "Reviewed: x.md\nVerdict: CLEAN")

        buf = io.StringIO()
        with mock.patch.object(_payload, "_ACTIVE_HARNESS", "antigravity"), \
                mock.patch.object(_payload, "_ACTIVE_EVENT", "Stop"), \
                mock.patch("sys.stdout", buf), mock.patch("sys.stderr", io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            _payload._fail("h", self.root)
        self.assertEqual((cm.exception.code, json.loads(buf.getvalue())), (0, {}))

    def test_antigravity_swarm_add_and_target_line(self):
        ev_add = _payload.normalize({
            "hookEventName": "PreToolUse", "conversationId": "ag-main", "rootConversationId": "ag-main",
            "cwd": self.root, "toolCall": {"name": "swarm", "args": {
                "action": "add", "name": "proof-referee-1", "model": "opus",
                "workspace": "inherit", "brief": "**Reviewed:** work/p.md\nCheck it.",
            }},
        }, "antigravity")
        self.assertEqual((ev_add.action, ev_add.agent_type), ("spawn", "proof-referee"))
        self.assertEqual(ev_add.raw["tool_input"]["model"], "opus")
        self.assertEqual(_payload.target_text(ev_add.prompt), " work/p.md")

        ev_status = _payload.normalize({
            "hookEventName": "PreToolUse", "conversationId": "ag-main", "rootConversationId": "ag-main",
            "cwd": self.root, "toolCall": {"name": "swarm", "args": {"action": "status"}},
        }, "antigravity")
        self.assertEqual(ev_status.action, "other")

    def test_dispatch_record_swarm_is_background(self):
        dr_path = ROOT / "skills/init-math/scripts/base/templates/core/files/@claude+antigravity/hooks/dispatch-record.py"
        base_hooks = ROOT / "skills/init-math/scripts/base/templates/core/files/hooks"
        env = {**os.environ, "CLAUDE_PROJECT_DIR": self.root,
               "PYTHONPATH": f"{HOOKS}{os.pathsep}{base_hooks}",
               "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("HOOKS_QUIET", None)
        pre = {
            "hookEventName": "PreToolUse", "conversationId": "ag-main", "rootConversationId": "ag-main",
            "cwd": self.root,
            "toolCall": {"id": "call_sw1", "name": "swarm", "args": {
                "action": "add", "name": "proof-referee-1", "brief": "Check work/p.md",
            }},
        }
        r1 = subprocess.run([sys.executable, "-B", str(dr_path), "--harness", "antigravity"],
                            input=json.dumps(pre), capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        live = Path(self.root) / "logs/state/dispatches-live.jsonl"
        self.assertFalse(live.exists(), "PreToolUse swarm(add) must not write sent prematurely")
        post = {**pre, "hookEventName": "PostToolUse",
                "result": json.dumps({"conversationId": "ag-cid-777"})}
        r2 = subprocess.run([sys.executable, "-B", str(dr_path), "--harness", "antigravity"],
                            input=json.dumps(post), capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        rows = [json.loads(line) for line in live.read_text().splitlines() if line.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["ev"], rows[0]["bg"], rows[0]["agent"], rows[0]["type"]),
                         ("sent", True, "ag-cid-777", "proof-referee"))


class FailOpen(unittest.TestCase):
    """A crashing hook must exit 0, warn on stderr and log the traceback."""

    def _run(self, script: str, stdin: str):
        with tempfile.TemporaryDirectory() as d:
            hooks = Path(d) / "hooks"
            hooks.mkdir()
            (hooks / "_payload.py").write_text((HOOKS / "_payload.py").read_text())
            (hooks / "boom.py").write_text(script)
            r = subprocess.run([sys.executable, str(hooks / "boom.py"), "--harness", "claude"],
                               input=stdin, capture_output=True, text=True,
                               env={"CLAUDE_PROJECT_DIR": d, "PATH": "/usr/bin:/bin"})
            log = Path(d) / "logs/state/hook-errors.log"
            return r, (log.read_text() if log.exists() else "")

    BOOM = ("import sys; sys.path.insert(0, __import__('os').path.dirname(__file__))\n"
            "import _payload\n"
            "def main(ev):\n    raise RuntimeError('kaboom')\n"
            "_payload.run(main, 'boom')\n")

    def test_crash_fails_open_loudly(self):
        r, log = self._run(self.BOOM, json.dumps({"hook_event_name": "Stop"}))
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertIn("kaboom", log)

    def test_malformed_payload(self):
        r, log = self._run(self.BOOM, "{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertIn("JSONDecodeError", log)


class ReviewerNames(unittest.TestCase):
    def test_reads_gate_tables_and_keeps_base(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "project.toml").write_text(
                '[gates.verdicts]\nproof-referee = ["CLEAN"]\nsevere-x = ["OK"]\n'
                '[gates.failing]\nother-reviewer = ["NO"]\n')
            self.assertEqual(_payload.reviewer_names(d, frozenset({"red-team"})),
                             {"red-team", "proof-referee", "severe-x", "other-reviewer"})

    def test_missing_or_broken_toml_gives_base(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_payload.reviewer_names(d, frozenset({"a"})), {"a"})
            Path(d, "project.toml").write_text("not = [toml")
            self.assertEqual(_payload.reviewer_names(d, frozenset({"a"})), {"a"})


if __name__ == "__main__":
    unittest.main()
