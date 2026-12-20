# Discovery Backtest Harness (`tests/backtest/`)

Lightweight checkpoint-forking harness for evaluating whether discovery mechanisms (such as `22-attempts`) improve mathematical progress from real stall points under matched compute.

## Files

- `checkpoints.toml`: Manifest schema and two sanitized `tune` smoke checkpoints.
- `scrubber.py`: Deterministic anti-unblinding extractor/scrubber for Claude `stream-json` and Antigravity `jsonl` transcripts plus workspace diffs, paired with `verify_blinded(text) -> list[str]`.
- `judge.py`: Cross-family, position-swapped (`Alpha`/`Beta`) pairwise judge implementing the `M1`–`M5` artifact-grounded milestone rubric and `--dry-run`.
- `run.py`: Paired matched-compute runner supporting `--local DIR`, `--without`, `--canary`, `--skip-done`, `--dry-run`, and `50%` + `100%` snapshot grading.

## Local Private Checkpoints (`--local DIR`)

Private stuck-point snapshots and post-cutoff arXiv `v1 -> v2` pairs live outside the repository under `--local DIR`:

```text
DIR/<checkpoint-id>/
  checkpoint.toml   # metadata, prompt, canary_query, canary_keywords, use = "tune" | "acceptance"
  repo/             # workspace snapshot (any .git is stripped and re-initialized as 1 commit)
  answer_key.md     # judge-only resolution/obstruction key; NEVER copied into run workspaces
```

## Protocol & Anti-Unblinding Guarantees

1. **History truncation**: Each run workspace strips any pre-existing `.git` directory and initializes a clean single-commit git repository (`checkpoint: <id>`), preventing post-checkpoint commit or reflog leaks.
2. **Answer-key isolation**: `answer_key.md` is read into memory only for judge prompts and is never placed in any discovery workspace.
3. **Network isolation & advisor off**: Discovery and canary calls disable web tools (`--disallowedTools WebSearch WebFetch --strict-mcp-config`) and keep the advisor disabled (`advisorModel: ""`).
4. **Matched-compute paired arms**: Treatment (full templates) and Control (`--without attempts` by default) run with identical `--harness`, `--model`, `--effort`, and turn/timeout limits.
5. **Recall canary (`--canary`)**: Optional pre-check testing whether the subject model recalls a checkpoint's resolution before spending discovery replicates.
6. **Blinded 50% + 100% snapshots**: Both transcripts and workspace diffs are scrubbed of skill names (`attack`, `construct`, `gate-chain`, `proof-plan`), CLI harness commands/flags (`bin/attempts`, `@principle:`, `@principle-skipped:`), arm labels, model names, and wall-clock timestamps, verified mechanically with `verify_blinded()`.
7. **Position-swapped cross-family judging (`M1`–`M5`)**:
   - Same-family judges are refused unless `--allow-same-family` is passed for debugging.
   - Each pair is judged twice: `(Alpha=Treat, Beta=Ctrl)` and `(Alpha=Ctrl, Beta=Treat)`.
   - Inconsistent order flips collapse to `Tie`; strict wins require `2/2` agreement.
   - Rubric criteria:
     - `M1` Reformulation (`0..2`)
     - `M2` Real obstruction (`0..2`)
     - `M3` Key lemma / shape (`0..2`)
     - `M4` False conjecture / broken shape killed (`0..2` or `N/A`)
     - `M5` Groundedness (`-1 | 0 | +1`)
   - Reported metrics: strict win (`W/N`), net win `(W - L) / N`, and per-milestone deltas (`Treat - Ctrl`).

## Usage

```bash
# Offline end-to-end dry run (zero model calls)
python3 tests/backtest/run.py --dry-run --canary --out /tmp/bt-dry

# Offline judge dry run
python3 tests/backtest/judge.py --dry-run --subject-model claude-opus-5-5 --grader gemini-4-neon-high

# Live pilot run (example: Claude subjects, Gemini cross-family judge)
python3 tests/backtest/run.py --harness claude --model claude-opus-5-5 --effort high \
  --grader-backend antigravity --grader gemini-4-neon-high --grader-effort medium \
  --local ~/private-checkpoints --without attempts --replicates 3 --canary --skip-done \
  --out /tmp/bt-pilot
```

## Estimated Pilot Cost

For a 5-checkpoint × 2-arm × 2-replicate mini-pilot (20 discovery runs + 40 cross-family Gemini judge calls across `50%` and `100%` snapshots):

- **API-proxy equivalent**: ~**$30–$70 USD** total depending on turn budget and subject model.
- **Subscription quota**: ~**4–9% weekly Claude quota** if Claude-coordinated/executed (lower on Sonnet/Flash subjects), with Gemini judging at **0% Claude quota**.
