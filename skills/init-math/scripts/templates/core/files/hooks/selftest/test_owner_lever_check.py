"""Selftest for hooks/owner-lever-check.py, through its real entry point."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "owner-lever-check.py"
QUESTION = "---\nid: Q002\nstatus: proposed\nactivated-by:\n---\n# Q002: which graphs have a matching?\n"


def run(root, payload=None, raw=None, harness="claude", **env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("HOOKS_QUIET", "OWNER_LEVER_OK")}
    env["CLAUDE_PROJECT_DIR"] = root
    env.update(env_extra)
    data = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK), "--harness", harness], input=data,
                          capture_output=True, text=True, env=env, timeout=30)


class OwnerLeverCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        r = Path(self.root)
        (r / "project.toml").write_text('[project]\nowner = "Ada"\n')
        (r / "wiki" / "questions").mkdir(parents=True)
        (r / "wiki" / "conjectures").mkdir(parents=True)
        (r / "notes").mkdir()
        self.q = r / "wiki" / "questions" / "Q002-matchings.md"
        self.q.write_text(QUESTION)
        self.c = r / "wiki" / "conjectures" / "C004-perfect.md"
        self.c.write_text("---\nid: C004\nstatus: testing\n---\n# C004: every cubic graph matches\n")
        (r / "notes" / "procedures.md").write_text("# Standing procedures\n")

    def tearDown(self):
        self.tmp.cleanup()

    def transcript(self, *owner, fmt="claude"):
        """A session transcript with these owner messages (and injected and tool-result noise)."""
        p = Path(self.root) / f"t-{fmt}.jsonl"
        rows = []
        if fmt == "claude":
            rows.append({"type": "user", "message": {"content": "<system-reminder>activate Q002</system-reminder>"}})
            for m in owner:
                rows.append({"type": "user", "message": {"content": [{"type": "text", "text": m}]}})
                rows.append({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}})
                rows.append({"type": "user", "message": {"content": [{"type": "tool_result", "content": "Q002 activate"}]}})
        elif fmt == "antigravity":
            rows.append({"type": "SYSTEM_MESSAGE", "content": "activate Q002"})
            for m in owner:
                rows.append({"type": "USER_INPUT", "content": f"<USER_REQUEST>\n{m}\n</USER_REQUEST>"})
                rows.append({"type": "PLANNER_RESPONSE", "content": "ok"})
        else:
            rows.append({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "# AGENTS.md instructions\nactivate Q002"}]}})
            for m in owner:
                rows.append({"type": "response_item", "payload": {"type": "message", "role": "user",
                                                                  "content": [{"type": "input_text", "text": m}]}})
        p.write_text("".join(json.dumps(x) + "\n" for x in rows))
        return str(p)

    def test_antigravity_transcript_and_negation_and_procedure_delete(self):
        t_ok = self.transcript("Please activate Q002.", fmt="antigravity")
        ag_ok = {"hookEventName": "PreToolUse", "conversationId": "ag1", "rootConversationId": "ag1",
                 "cwd": self.root, "transcriptPath": t_ok,
                 "toolCall": {"name": "edit_file", "args": {"Path": str(self.q),
                                                            "Target": "status: proposed", "Replacement": "status: active"}}}
        self.assertEqual(run(self.root, ag_ok, harness="antigravity").returncode, 0)

        t_neg = self.transcript("Do not activate Q002 yet.", fmt="antigravity")
        ag_neg = {**ag_ok, "conversationId": "ag2", "rootConversationId": "ag2", "transcriptPath": t_neg}
        r = run(self.root, ag_neg, harness="antigravity")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["decision"], "deny")

        proc = Path(self.root) / "notes" / "procedures.md"
        proc.write_text("# Standing procedures\n- always check small cases (added 2026-01-01)\n")
        t_plain = self.transcript("Tidy notes.", fmt="claude")
        r_del = run(self.root, self.edit(proc, "- always check small cases (added 2026-01-01)\n", "", t_plain))
        self.assertEqual(r_del.returncode, 2)
        self.assertIn("standing procedures", r_del.stderr)

    def edit(self, path, old, new, transcript=None, **extra):
        p = {"hook_event_name": "PreToolUse", "tool_name": "Edit", "session_id": "s1",
             "tool_input": {"file_path": str(path), "old_string": old, "new_string": new}, **extra}
        if transcript:
            p["transcript_path"] = transcript
        return p

    def test_allow_when_the_owner_asked(self):
        for said in ("Please activate Q002 and start on it.", "Go ahead with the matchings question.",
                     "yes, activate it"):
            with self.subTest(said):
                t = self.transcript("Let us look at matchings.", said)
                r = run(self.root, self.edit(self.q, "status: proposed\nactivated-by:",
                                             "status: active\nactivated-by: Ada", t))
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_allow_edits_that_pull_no_lever(self):
        t = self.transcript("Tidy the notes.")
        r = run(self.root, self.edit(self.q, "which graphs", "which finite graphs", t))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run(self.root, self.edit(self.c, "status: testing", "status: weakly-supported", t))
        self.assertEqual(r.returncode, 0, r.stderr)
        # a new question from the template, proposed, with the commented empty line
        new_q = {"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": "s1", "transcript_path": t,
                 "tool_input": {"file_path": str(Path(self.root) / "wiki/questions/Q003-cycles.md"),
                                "content": QUESTION.replace("Q002", "Q003").replace(
                                    "activated-by:", "activated-by:      # the owner's name")}}
        self.assertEqual(run(self.root, new_q).returncode, 0)
        # proved by a cited result is the agent's to set
        settled = self.edit(self.c, "status: testing\n", "status: proved\nsettled-by: wiki/known-results/hall.md\n", t)
        self.assertEqual(run(self.root, settled).returncode, 0)

    def test_trigger_unasked_activation_then_reissue_proceeds(self):
        t = self.transcript("Pick the most promising question and start.")
        p = self.edit(self.q, "status: proposed", "status: active", t)
        r = run(self.root, p)
        self.assertEqual(r.returncode, 2)
        self.assertIn("owner-lever-check", r.stderr)
        self.assertIn("sets a research question active", r.stderr)
        self.assertIn("Propose it to Ada", r.stderr)
        self.assertEqual(run(self.root, p).returncode, 0)

    def test_trigger_priority_promotion_and_procedures(self):
        t = self.transcript("Keep testing the cubic case.")
        for path, old, new, what in (
                (self.c, "status: testing\n", "status: testing\n@priority: run first\n", "@priority"),
                (self.c, "status: testing", "status: supported", "promotes a conjecture to supported"),
                (Path(self.root) / "notes/procedures.md", "# Standing procedures\n",
                 "# Standing procedures\n- first runs: n <= 10 (added 2026-01-01)\n", "standing procedures")):
            with self.subTest(what):
                r = run(self.root, self.edit(path, old, new, t))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(what, r.stderr)

    def test_quoted_owner_words_must_be_the_owners(self):
        t = self.transcript("Keep the bound as it is; we only need cubic graphs.")
        ok = self.edit(self.c, "status: testing\n",
                       'status: testing\nowner-decision: 2026-01-02 "we only need cubic graphs"\n', t)
        self.assertEqual(run(self.root, ok).returncode, 0)
        bad = self.edit(self.c, "status: testing\n",
                        'status: testing\nowner-decision: 2026-01-02 "restrict to bipartite cubic graphs"\n', t)
        r = run(self.root, bad)
        self.assertEqual(r.returncode, 2)
        self.assertIn("records Ada's words", r.stderr)

    def test_dispatched_agent_is_refused_once(self):
        t = self.transcript("activate Q002")
        r = run(self.root, self.edit(self.q, "status: proposed", "status: active", t, agent_type="worker"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("dispatched agent", r.stderr)

    def test_write_and_codex_patch(self):
        t = self.transcript("Start on something.")
        w = {"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": "s1", "transcript_path": t,
             "tool_input": {"file_path": str(self.q), "content": QUESTION.replace("proposed", "active")}}
        self.assertEqual(run(self.root, w).returncode, 2)
        # Codex: apply_patch, its rollout transcript (unmeasured format)
        tc = self.transcript("Please activate Q002.", fmt="codex")
        patch = ("*** Begin Patch\n*** Update File: wiki/questions/Q002-matchings.md\n@@\n-status: proposed\n"
                 "+status: active\n*** End Patch")
        pc = {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "session_id": "s2", "cwd": self.root,
              "transcript_path": tc, "tool_input": {"command": patch}}
        self.assertEqual(run(self.root, pc, harness="codex").returncode, 0)
        pc["transcript_path"] = self.transcript("Start on something.", fmt="codex")
        pc["session_id"] = "s3"
        self.assertEqual(run(self.root, pc, harness="codex").returncode, 2)

    def test_no_transcript_does_nothing(self):
        r = run(self.root, self.edit(self.q, "status: proposed", "status: active"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bypass(self):
        t = self.transcript("Start on something.")
        r = run(self.root, self.edit(self.q, "status: proposed", "status: active", t), OWNER_LEVER_OK="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failure_fails_open_loudly(self):
        r = run(self.root, raw="{not json")
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING", r.stderr)
        self.assertTrue((Path(self.root) / "logs/state/hook-errors.log").exists())


if __name__ == "__main__":
    unittest.main()
