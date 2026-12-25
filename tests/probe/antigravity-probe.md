# Harness probe (P0): Google Antigravity

Run 2026-12-09 on Google Antigravity 2.0 (CLI `agy` 1.5.26 installed alongside), model
`gemini-4-hydrogen-high`, inside an isolated swarm branch worktree (`probe-setup` ->
fresh `probe-runner` with `.agents/hooks.json`, `.agents/skills/`, `.claude/skills/`,
`.agents/agents/`, `.agents/plugins/probe-plug/`, and `AGENTS.md`). Agent frontmatter
validation was also probed directly with `agy plugin validate --strict --json`, and model
list with `agy models`.

## What was observed directly

| # | Probe | Observed | Consequence for adapter / runtime |
|---|---|---|---|
| 1 | `AGENTS.md` & `.agents/skills/` | `PROBE_AGENTS_MARKER` loaded in `<user_rules>`; `probe-skill` loaded in `<skills>`; `.claude/skills/claude-leak-skill` was **not** loaded | Dual `claude + antigravity` workspaces do not leak `.claude/` skills into Antigravity |
| 2 | `SessionStart` `injectSteps` | ~10 KB `systemMessage` (`PROBE_SESSION_MARKER` ... `PROBE_SESSION_TAIL_MARKER`) arrived intact in `<SYSTEM_MESSAGE>` (no truncation) | `SessionStart` can inject `COORDINATOR.md` cleanly |
| 3 | Hook cwd & env | `os.getcwd()` in hook process is `<workspace>/.agents`; `payload["cwd"]` is `<workspace>`; env includes `ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_VSCODE_HOST`, `AGY_ENABLE_HUB` (no `PLUGIN_*` vars for workspace `.agents/hooks.json`) | Hook commands use `python3 ../hooks/<script>.py --harness antigravity`; `_payload.py` resolves root via `Path(__file__).resolve().parents[1]` |
| 4 | `PreToolUse` allow vs `{}` vs deny | **Empty stdout + exit 0** allows cleanly; **`{}` + exit 0 DENIES** (`tool call denied by pre-tool hook: ` with empty reason); `{"decision": "deny", "reason": "..."}` + exit 0 denies and surfaces `reason`, and exact re-run proceeds (`nudge_once`) | `allow()` on Antigravity `PreToolUse` must emit **empty stdout**, never `{}` and never `{"decision": "allow"}` |
| 5 | Matcher alternation | `"write_file\|edit_file"` (bare `\|`) matched both tools; `"write_file\\|edit_file"` (escaped `\\|`, as written in `hooks.md` L115) matched **neither** | `AntigravityAdapter.matcher_for()` keeps bare `\|` |
| 6 | `PostToolUse` `result` & `error` | Contrary to `hooks.md` L283, `PostToolUse` carries `"result"` in stdin (`false` -> `"error": ""`, `"result": "Command exited with code 1.\n\nNo output from the command."`). Exit-2 stderr is not fed back to model | `reflect-on-failure.py` can inspect `result` directly (incl. `failure_signatures`); PostToolUse nudges queue to `logs/state/pending/<conversationId>.jsonl` and drain on next `PreInvocation` `injectSteps` |
| 7 | `Stop` & `continuationActive` | `Stop` returning `{"decision": "continue", "reason": "..."}` re-entered the loop and delivered `reason` (`Stop hook blocked termination: ...`). On the next `Stop` (`executionNum: 1`, `terminationReason: "TERMINAL_CUSTOM_HOOK"`), **`continuationActive` was still `false`** | Never rely on `continuationActive` alone; keep per-conversation/key `_seen` state in `stop_continue` |
| 8 | Tool names & args | Captured `run_command` (`CommandLine`, `WaitMsBeforeAsync`, `toolSummary`), `read_file` (`Path`), `write_file` (`Path`, `Content`, `Overwrite`), `edit_file` (`Path`, `Target`, `Replacement`), `ask_question` (`questions`; schema requires `minItems: 2` on `options`), `schedule` (`DurationSeconds`, `Prompt`), `post_message`, `swarm_wait` | `_payload.normalize()` maps these into `Event` + synthetic Claude-shaped `ev.raw["tool_input"]` |
| 9 | Workspace `.gemini/` | No `.gemini/` directory was created inside the workspace | No `.gemini/` entry needed in `.gitignore.tmpl` |
| 10 | Transcripts | Both `transcript.jsonl` (truncated fields; `Path` double-quoted in sample) and `transcript_full.jsonl` (untruncated) exist under `<appDataDir>/brain/<cid>/.system_generated/logs/` alongside `chunks/{transcript,transcript_full}/00000000.jsonl`; `PLANNER_RESPONSE` carries `step_index`, `created_at`, `model`, `input_tokens`, `cache_read_tokens`, `output_tokens` | `_usage.py` reads `PLANNER_RESPONSE` from `transcript.jsonl` / `transcript_full.jsonl` and `chunks/` |
| 11 | `agy models` & `agy plugin validate` | `agy models` lists `gemini-4-{neon,carbon,hydrogen}-*` and `claude-{opus,sonnet}-5-5-*`. However, `agy plugin validate` **rejects** concrete model IDs in agent `model:` with `"Invalid model tier ... The loader skips this agent"` and accepts only **`inherit`, `pro`, `flash`, `flash_lite`** (plus `effort:` and explicit `tools:`) | Antigravity agent files must emit tier names (`pro` / `flash` / `inherit`) rather than `gemini-4-*` model IDs, or the loader drops every agent! |

## Non-swarm live session verification (2026-12-09)

Run in a fresh non-swarm `agy` CLI session generating and exercising `/tmp/ag-live-test/humanist-chess-openings`:

- **Subagent discovery & model-tier routing:** `invoke_subagent` discovered `.agents/plugins/humanist-chess-openings-agents/agents/*.md`. `worker` (`model: flash`) executed on `gemini-4-hydrogen-tiered-high` (`4` calls); `claim-auditor` (`model: inherit`) executed on the main session's `gemini-4-neon-high` (`2` calls). `agy plugin validate --strict --json` passed across all `14` agents.
- **`invoke_subagent` hooks & child discrimination:** `PreToolUse` (`tie-predispatch` nudged cleanly), `PostToolUse` (`dispatch-record` logged `sent` rows with child `conversationId`), and child `Stop` -> `SubagentStop` (`finished` rows) all fired. `COORDINATOR.md` remained isolated to the main session (`ag-coord-steps.json`). This live run also caught duplicate `pending` rows written when multiple `PreToolUse` hooks ran for one `invoke_subagent` call; `_antigravity_sessions()` in `_payload.py` was fixed to deduplicate by `tool_use_id` and bind `sub[child_cid]` directly on `PostToolUse`.
- **CLI transcript path:** `agy` CLI stores transcripts at `~/.gemini/antigravity-cli/brain/<cid>/.system_generated/logs/transcript_full.jsonl` (vs `~/.gemini/antigravity/brain/...` in App/IDE), and `usage-log.py` / `bin/usage-report` captured both main and subagent rows cleanly via `transcriptPath`.

## Not yet observed live (deferred / verified from docs & validation only)

1. **`tools:` read-only enforcement & interactive CLI behaviors:** Whether runtime enforces `tools: [read_file]` on `invoke_subagent` subagents, `/compact` / `-c` compaction behavior (`initialNumSteps` drop), CLI hook-trust prompts under `-p`, and `agy plugin install` upgrade behavior remain unprobed.
2. **Remaining adapter checks:** `background_callback`, `resume_subagent`, and `tool_allowlist` stay `VERIFIED[...] = False` in `AntigravityAdapter`; `tests/behavior/run.py` Antigravity wiring is deferred (while `tests/bench/bench.py` and `tests/bench/coordinator/coord.py` now support `--backend antigravity`).

## AG4 headless live probes (2026-12-23, `agy` 1.6.0, `gemini-4-hydrogen-high`)

Run in a freshly rendered throwaway Antigravity project (`answers-antigravity-lean.json`, `--output-format stream-json --mode auto --sandbox`):

- **`tool_allowlist` (VERIFIED):** Invoking `proof-referee` (emitted with `tools: [read_file]`) reported its declared tools as only `read_file`, `send_message`, `manage_task`. `write_file` and `run_command` were withheld (unavailable) and the target file `should-not-exist.txt` was not created. Child transcript written cleanly (4 lines).
- **`background_callback` (VERIFIED):** Running `sleep 4 && echo BG_PROBE_OK` with `WaitMsBeforeAsync=500` yielded `root agent idle; waiting for 1 background task(s) to finish`, reactively woke the session on completion, and delivered `BG_PROBE_OK` (exit 0, 4s).
- **`resume_subagent` (VERIFIED):** Calling `send_message` to a finished `worker` subagent's `conversationId` resumed the exact same conversation and recalled the stored codeword from the first turn.
- **Compaction:** `agy conversations compact --dry-run <id>` works on the CLI (skips conversations modified in the last 10m); interactive `/compact` remains unprobed headlessly.

## Recording

Anonymized swarm-worker payloads are in `tests/payloads/antigravity/`. `AntigravityAdapter.VERIFIED` and `support.PROBED["antigravity"]` reflect the initial P0 probe, the live `humanist-chess-openings` verification, and the 2026-12-23 AG4 headless probes above.
