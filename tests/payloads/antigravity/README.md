# Antigravity payload fixtures

Captured from a live Google Antigravity 2.0 session on 2026-12-09 (the Phase 1 P0 probe,
[../../probe/antigravity-probe.md](../../probe/antigravity-probe.md)), running an isolated
worker (`probe-runner`, model `gemini-4-hydrogen-high`) in a branch worktree with
`.agents/hooks.json`.

Paths and UUIDs are anonymized (`/tmp/proj`, `/home/user/.gemini/antigravity`, synthetic
UUIDs `00000000-0000-4000-8000-000000000001` for `rootConversationId` and
`...0002` for `conversationId`); nothing else was edited.

| File | Event / Tool | What it shows |
|---|---|---|
| `session-start.json` | `SessionStart` | Common camelCase fields (`conversationId`, `rootConversationId`, `modelName`, `transcriptPath`, `cwd`) |
| `pre-invocation-0.json`, `pre-invocation-6.json` | `PreInvocation` | `invocationNum`, `initialNumSteps`; used at `invocationNum == 0` and to drain pending `PostToolUse` nudges |
| `post-invocation.json` | `PostInvocation` | `invocationNum`, `initialNumSteps` |
| `pre-read-file.json` | `PreToolUse` (`read_file`) | `toolCall.args.Path` (including reading `.agents/skills/probe-skill/SKILL.md`) |
| `pre-run-command.json`, `post-run-command.json` | `run_command` | `CommandLine`, `WaitMsBeforeAsync`, `toolSummary`; `PostToolUse` carries `result` in stdin |
| `post-run-command-failure.json` | `PostToolUse` (`run_command`, exit 1) | `error` is `""`; `result` carries `"Command exited with code 1..."` |
| `pre-write-file.json`, `post-write-file.json` | `write_file` | `Path`, `Content`, `Overwrite`; `PostToolUse` carries `result: "Created file."` |
| `pre-edit-file.json`, `post-edit-file.json` | `edit_file` | `Path`, `Target`, `Replacement` |
| `pre-ask-question.json` | `ask_question` | `questions` (schema requires `minItems: 2` on `options` before `PreToolUse`) |
| `pre-schedule.json` | `schedule` | `DurationSeconds`, `Prompt` |
| `stop.json`, `stop-after-continue.json` | `Stop` | `executionNum`, `terminationReason`, `fullyIdle`, `continuationActive` (stays `false` even at `executionNum: 1` after `decision: "continue"`) |
| `behavior-stream-SYNTHETIC.jsonl` | `agy --output-format stream-json` | **Synthetic**, not captured: written for the behavior runner's `--backend antigravity` mapping (0.5.0 W1.4) in the stream form `tests/bench/coordinator/coord.py` parses (`init`, `step_update` with `step_type: "tool"`, `result`). Covers a repeated step, a RUNNING step, a failed command (`Command exited with code 1` with no `error`), an ERROR step, `invoke_subagent`, `swarm` add and status, `write_file`, `edit_file`, `ask_question`. Replace it with a captured stream when a live run is allowed |
