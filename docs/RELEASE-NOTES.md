# Release notes

What changed in each version of init-math, for people who use it. A project made with an
earlier version keeps working as it is; to bring it up to date, see
[Upgrading a project made with an older init-math](../SETUP-GUIDE.md#upgrading-a-project-made-with-an-older-init-math).
What a generated project contains is in [MODULES.md](MODULES.md).

## 0.5.0 (2026-12-24)

Released as <https://github.com/nkohen/init-math/releases/tag/v0.5.0>
(archived as <https://doi.org/10.5281/zenodo.25645002>).

### Reviewer verdicts and calibration

- **`claim-auditor` adds `SOUND-MINOR`.** A repair-based passing verdict for local wording slips,
  stale prose already superseded elsewhere in the same file, or narrow hedges whose fix changes
  no headline conclusion or stated status; minor points are held for the next substantive revision.
  On a 26-item cross-family bench (`claude-opus-5-5` @ `medium`, Gemini grader, 104 runs), control
  failing verdicts dropped from **15/16 (93.8%) to 0/16 (0.0%)**, control false alarms dropped from
  3/16 to 0/16, minor-only failing verdicts fell from 12/12 to 8/12 (flaw-naming retention 11/12 →
  10/12), and strict major catch held within guard (11/24 → 10/24, zero `2/2 → 0/2` drops).
  `minors_only_pass = ["claim-auditor"]` stays on as a legacy safety net.
- **`red-team` adds `SUPPORT-WITHDRAWN`.** Splits argument mode's broken-argument case (perturbation
  broke the argument; claim itself untested) out of `INCONCLUSIVE`, which now means only "the
  falsifier is too expensive to run cheaply". On 8 public items (`claude-opus-5-5` @ `high`, Gemini
  grader, 48 runs): **12/12** broken-argument runs returned `SUPPORT-WITHDRAWN`, **0%** of
  non-argument computational runs used it, and **6/6** controls returned `SURVIVED`.
- **`expositor` adds `READER-READY-MINOR`.** Passing verdict for manuscripts with no remaining major
  exposition barrier; minor polish points are held rather than forcing another round.
- **`severity-check` is now opt-in only.** Cross-family live evaluation (E2, 96 runs on
  `claude-sonnet-5-5` @ `high`) showed `severity-check` lowered flawed keyed recall from 0.657 to
  0.353 (Δ = −0.333, 95% CI [−0.583, −0.111]) and cleared 0/6 screened control false alarms. It is
  no longer auto-dispatched after `proof-referee` `NEEDS-WORK`; the agent file and
  `[gates.overrules]` cross-model overrule guard stay intact for opt-in use and reproducibility.

### Review-limit and workflow fixes

- **Default review limit raised to 4 failing full reviews** per reviewer, file, and cycle (was 3
  total reviews). Passing reviews and `fix-check` rounds no longer count toward the limit;
  `review_counts()` stays for display.
- **4-line stall diagnosis warning** prints when a document hits the limit, helping distinguish
  new defects from oscillating or minor-only rounds.
- **No consecutive passing `fix-check` chains.** `bin/gate-stamp` refuses a `fix-check` right
  after a passing `fix-check` unless `--allow-chain` is passed, and `minors-round-nudge.py` nudges
  against it.

### Cross-provider audit, review-miss anchors, and lesson export

- **Opt-in headless `bin/cross-audit --run`.** Off by default (`[gates.cross_audit.run] enabled =
  false`), gated by `--allow-cross-provider` in an interactive terminal, with minimal env
  passthrough and abstention on errors/timeouts. Verified live in both directions (`claude → agy`
  using `{brief_file}` and `agy → claude -p`), stamping `kind="audit"` and clearing `one_family()`.
- **Anchored `review-miss:` lines.** New `bin/gate-stamp --miss` and `--verify-anchor` emit and
  verify content-hashed anchors (`<commit12|blob>@<path>[:<line>]#<sha256[:12]>`) for the exact
  text that passed review.
- **Dual-mode lesson export.** `bin/journal --export-lessons` defaults to `--private` (scrubbed,
  fail-closed, `"redacted": true`) and offers `--no-redact` / `--unredacted` (`"redacted": false`)
  for sharing with trusted recipients. `tools/harvest-lessons.py` refuses unredacted bundles unless
  `--allow-unredacted` is passed.

### Harnesses and interview additions

- **Dual `codex + antigravity` projects are now supported** (lifting the `0.4.0` deferral). Codex
  split-mode `AGENTS.md` instructs reading `COORDINATOR.md` manually (no Codex hook), and
  `bin/selftest` checks `.codex` vs `.agents` agent parity.
- **Optional interview questions `Q4` and `Q5`.** `Q4` captures `stack.version_cmds` and
  `cache.key_columns`; `Q5` seeds `seeds.known_results` (`wiki/known-results/{id}-{slug}.md`,
  default `[]`).
- **Live Antigravity verification.** Probed and verified `tool_allowlist`, `background_callback`,
  and `resume_subagent` (`AG4`; interactive `/compact` remains unprobed headlessly); added and
  verified `tests/behavior/run.py --backend antigravity` (5/5 core scenarios passing).
- **`bin/doctor`** documents the optional `[work] dir` override (`T13`).

### Reflection-loop hardening and shared `init-project` base

- **Tamper-evident reflection guardrails.** New `hooks/protected-paths-guard.py` blocks unapproved
  edits to hooks, scripts, skills, `.githooks/`, and config (logging owner-approved edits to
  `logs/protected-edits.jsonl`). New `bin/reflect-verify` runs two-worktree replay verification
  for `--check script` fixes. `bin/journal` enforces a strict `--applied` allowlist, fences
  logged tool output in `<untrusted-data>` blocks, and normalizes `Rules.audit()` to per-commit
  rates. `bin/selftest --budget --strict` counts unbaselined rule files in the total, and
  `answers.py` rejects unknown keys strictly on create (warning on upgrade).
- **Composed on `init-project` via `git subtree`.** `init-math` now supplies its math overlay
  (`overlay.toml`, `schema.py`, math templates and modules) on top of the vendored `init-project`
  base renderer and shared templates (`skills/init-math/scripts/base/`), with
  `.githooks/pre-commit` enforcing the one-way subtree boundary. New renders emit two-line
  `init-math version:` and `init-project version:` commit trailers and composite
  `generator`/`overlay` stamps in `docs/init-report.json`. See
  [MIGRATION-WIKI.md](MIGRATION-WIKI.md) for projects that later opt into `init-project`'s
  3-layer wiki.

### Testing and verification

- Added `bench.py run --no-grade` + cross-family `regrade`, judged-clause coordinator tasks
  (`tests/bench/coordinator/judged.py`), the `lemma-divisor-parity` multi-lemma item
  (`bench.py dry --arm all` exits 0 across all 37 arms), a 4-checkpoint discovery backtest (with
  large-prompt `agy` judge spillover fix), and test-suite speedup pass 2.

### Upgrading from 0.4.0

Existing projects keep working as they are. To pull in the new verdict words (`SOUND-MINOR`,
`SUPPORT-WITHDRAWN`, `READER-READY-MINOR`), opt-in `severity-check`, `review.limit = 4` default,
and reflection-loop hardening, follow `upgrade.md` (your local `project.toml` and
`docs/init-answers.json` settings are preserved; new render commits record both
`init-math version:` and `init-project version:` trailers).

## 0.4.0 (2026-12-19)

Released as <https://github.com/nkohen/init-math/releases/tag/v0.4.0>
(archived as <https://doi.org/10.5281/zenodo.25439142>).

### Google Antigravity and dual-harness projects

- init-math now supports **Google Antigravity** (`agy` CLI, App, and IDE; WSL `agy` only on
  Windows) both on its own and alongside Claude Code in the same project
  (`claude + antigravity`). Dual `codex + antigravity` projects are deferred and refused cleanly.
- Antigravity projects use `.agents/hooks.json` (with `PreInvocation` pending-nudge draining via
  `antigravity-drain.py`), explicit `tools:` and tier-based `model:` values on plugin agents,
  and the same `AGENTS.md` / `COORDINATOR.md` split as Claude Code. `AGENTS.md` is capped at
  24,000 bytes (enforced by `bin/selftest`, `tools/check-module.py`, and the test suite).
- Shared hooks run under `@claude+antigravity/` with per-harness stamps in
  `logs/state/harness-hooks-seen`, and `bin/usage-report` parses Antigravity `PLANNER_RESPONSE`
  transcripts.
- **Dual-harness parity checks:** in `claude + antigravity` projects, `bin/selftest` and the
  commit gate warn on unlisted one-sided hook, skill, or agent edits across `.claude/` and
  `.agents/` (add intentional single-harness exceptions under `[selftest] single_harness` in
  `project.toml`).
- **Antigravity `/swarm` cross-model review:** when you start a `/swarm` session targeting
  concrete models (for example a different provider's model), hooks track `swarm(action="add")`
  as a background dispatch, `bin/gate-stamp` looks up Antigravity brain transcripts and records
  the model family (`one_family()`), and `gate-chain` Rule 11 documents the cross-model flow.
- The repository is also packaged as an Antigravity plugin (`.antigravity-plugin/plugin.json`),
  and `setup.sh` / `upgrade_project.py` handle Antigravity and adding Antigravity to an existing
  Claude project.

### Reviewing literature records

- A literature record under `wiki/raw/` is reviewed with a brief that opens
  `LITERATURE RECORD: <path>`: the claim-auditor checks only that each quoted statement is
  transcribed faithfully and applied within its hypotheses, and re-derives nothing. On the bench
  it caught every planted transcription fault, as before, and stopped failing faithful records
  (false alarms from 4 of 4 runs to 1 of 4), at half the time and cost.

### The coordinator's effort

- Claude projects run the main session at `medium` effort (`"effortLevel": "medium"` in
  `.claude/settings.json`); agents that pin their own effort, such as the proof-referee and the
  claim-auditor, keep it. On a 13-task coordinator bench, `medium` lost no measured behaviour
  against `high` and cost about three quarters as much. To change it, edit `effortLevel` in
  `.claude/settings.json`. Codex projects are unchanged.
- After a compaction, the coordinator is told to re-read each active work folder's README, and
  `bin/status` reads a `RESUME HERE:` line written inline as well as under its heading.

### Upgrading from 0.3.0

- The review limit is now a setting (`project.toml` `[review] limit`). The upgrade's preview
  reports a project whose rule text allowed a different number of reviews (unless
  `project.toml` already carries it), and the upgrade procedure has you put that number in
  `docs/init-answers.json` first, so this upgrade and every later one write it everywhere.
  The generated texts no longer say the interview set the limit.
- Known-results entries gain `version:`, `source-kind:` and `polarity:` lines; `bin/wiki-check`
  lists older entries without them. New `bin/wiki-check --fill` (and `--fill-dry`) adds what
  each entry's own lines settle and lists the rest for you: a version when the source line
  names exactly one arXiv id with its version, DOI, ePrint id with an access date or edition;
  an unambiguous source kind; `polarity: stated` for an entry whose `read:` starts with
  firsthand or corroborated (a qualifier may follow) and that names the theorem or page; and,
  for "same paper as R3", R3's version and kind. The upgrade procedure runs it after the
  upgrade, as its own commit, which undoing the upgrade also removes.
- The upgrade activates the project's commit gate in the clone before it commits (a fresh
  clone has none set, and its commits skipped the gate silently), shows the gate's warnings
  when the commit passes, and prints the undo command when `--finish` commits too. When the
  gate is not active, the preview says to run `bin/setup-hooks` before any other commit, such
  as the review limit's.
- While conflicts are open, the conflict list starts with the harness files (hooks, git
  hooks, the settings file), with a warning that the safety guard does not run until they are
  resolved. A file the project had its own version of, which init-math now ships, is labelled
  as such, and the procedure says to re-apply each behaviour the new version lacks.
- The upgrade lists what a merge repeated (a Python function or class defined twice, a hook
  registered twice, a review rule written twice), in the clean parts of conflicted files too
  (a settings file or `project.toml` with markers is read with either side of each conflict).
  A repeated test is marked: keep both and rename the project's copy.
  It does not commit a merge with a repeat, even one with no conflict, and `--finish` refuses
  until each is removed (`--keep-repeats` to keep one on purpose).
- The preview lists new settings in `project.toml` and the settings file (such as
  `effortLevel`), new review rules and new hooks, for the summary you are shown before you
  agree, and the changed checks in code that no setting shows (such as the `settled-by:`
  target check and the guard's new refusals). The review-limit and seed-file notices print as
  `NOTE`, so the agent passes them on; the seed-file notice is given once, not on every later
  preview.
- The upgrade procedure says how to take one side of a file, how to edit Markdown under the
  new guard, to resolve harness files first, and how to merge selftests (same-named classes,
  helpers and fixtures; adapt a project test's assertion when its intent still holds, never
  weaken the harness to pass it).
- Answers stored before `stack.computer_algebra` existed now default it to on when
  `stack.tools` names a computer-algebra system.
- init-math's plugin version says 0.4.0, so an upgrade's commit reads "0.3.0 -> 0.4.0".
- `bin/tie-check`: an empty `No question tie:` no longer counts as exempt by borrowing the
  next line; a bold or `>`-quoted `No question tie:` line is read the same way by
  `bin/tie-check` and the dispatch nudge. `hedge-scan --diff` skips `bin/`, `hooks/` and
  `.githooks/`, whose selftest fixtures quote claims, and the templates (`docs/templates/`,
  the TEMPLATE folders). The coordination page says that a detached experiment counts as a
  running line only when started under `bin/bg-run --runs runs/`.

### For people deciding whether to use init-math, and which checks run where

- New short pages: [what init-math is not](WHAT-INIT-MATH-IS-NOT.md), [what leaves your machine](WHAT-LEAVES-YOUR-MACHINE.md) (which tools call out, and what the agent program sends) and [SECURITY.md](../SECURITY.md) (prompt injection through a fetched source is in scope; how to report).
- [docs/sample-project/](sample-project/) shows what a generated project looks like: the list of every file and three of them (the agents' guide, the owner's manual, `project.toml`). A test keeps it equal to the renderer's output.
- [MODULES.md](MODULES.md) and the generated `docs/OWNER.md` carry a table of which automatic checks run on which agent program: probe-confirmed, documented or absent, with a column for an agent started outside the project's folder (none of the checks run there; `bin/doctor` reports it). The table is generated from the adapters and the modules, so it cannot drift.

### Attempts, experiments and the interview

- `bin/attempts set-aside --kind method` needs `--checked "<how>"`: a worker's "this step is false" is checked fresh (the red-team on a counterexample, the adjudicator or a hand check on a no-go argument) before it closes a route, and the check is recorded with the line. An unverified complaint is `--kind unknown`.
- A new move, `prove-and-refute-in-parallel`: on an open yes/no target with no lean, open one line to prove and one to refute, and record the refute line's near-misses.
- Experiments: `known_answer_check` in `result.json` is now `{case, expected, got, source}`. `bin/exp-run --full` and `--deep` refuse when the latest smoke run has no complete check, when `got` differs from `expected`, when the driver changed after that smoke run, or when the README's `Definition fidelity:` line (each defined object and the driver lines that compute it) is a placeholder. `KAC_OK=1` overrides, and the override is logged. An experiment README has an optional `## Proof role` for a computation that is a step in a proof (state the reduction and have it refereed before the driver is built), and a `Known answer checked:` line the coordinator fills before the first full run. Drivers that write the old string (`"pass"`) must write the structured record before a full run.
- The interview asks whether any question has parts a computer could settle and, when none of the programs they named is a computer-algebra system, offers one. The answers key `stack.computer_algebra` is on when you take the offer, or have computable parts and already use such a system; when on, the project's agents are told to do exact algebra in that tool and to read and retry a failed call.

### A reviewed plan for a long proof

- A proof expected to run past about ten pages, or more than five proof bricks, gets a plan before any worker starts (the new `proof-plan` skill): `work/<slug>/plan.md` states the goal, numbered intermediate statements each with a `uses:` list (other steps, ledger entries, files), and the assembly that deduces the goal from them. The self-critique (the key steps, whether any is as hard as the goal, the smallest case checked) goes in `plan-critique.md`, which the reviewer does not see. Shorter proofs are unchanged.
- The plan is reviewed once by the `proof-referee`, read as a conditional theorem; its blind guess at the hardest step is compared with your key steps. No reviewer prompt changed.
- Each brick's brief names its step (`plan-step: work/<slug>#<n>`). On Claude Code, the brief nudge refuses once a worker brief for a planned folder with no step line, or one on a struck step or a plan not reviewed since its last edit.
- A worker's failure is classed from its `FAILURE:` line: `local` means re-prove under the plan, `plan` means edit the step and have that step and its users re-reviewed, and strategy means a new line of attack.
- `bin/plan-check` lints plans (every step has a statement and a dependency list, the uses resolve, there are no cycles, and the critique answers each key step). `--ready` says whether a worker may start, `--users N` gives the re-review scope after an edit, and `--reviewed` records a review where there is no commit gate.
- Unmeasured: the evidence is one qualitative comparison on two problems in the source. A behaviour scenario (`proof-plan-first`) is registered but has not been run.

### Question ties

- `bin/tie-check` accepts the arrows `->`, `-->`, `=>` and `==>` as well as `→`; an outcome whose arrow and consequence wrap onto a second line now fails with a message that says so ("write each outcome on ONE physical line"). `via: none <reason>` is accepted where no conjecture exists yet; kinds `literature` and `maintenance` take a one-line `reason:` and no outcome map; `tie: exempt (...)` and `No question tie: <reason>` are reported as exempt; a block that builds or designs something and names no `baseline:` gets a warning.
- The question-ties page carries a complete filled block to copy, and new rules: each branch's condition is something the task's own output can show, the branches do not contradict and one covers the empty outcome; per-variant consequences at the source's scope; a build names the generic route it must beat.
- The tie-auditor lists every over-claim it finds in one pass, and checks the new rules. Audit a brief at most twice: after a second WEAK/strength, record the remaining over-claims in the block (an `audited:` line) and dispatch.
- `new-question` asks, for a construction or existence question, for the cheapest object that meets the conditions as written (the zero map, a constant, the empty set); a degenerate one means the conditions say less than intended, and the question's `Cheapest object:` line records what is excluded.

### Scans and scripts

- `hedge-scan`: the stronger-copy check ties a "proved" or "supported" to the nearest conjecture id and its own clause ("C009 proved, C008 open" claims nothing about C008); quoted verdict text under `.gates/` is skipped; a reworded `@assumes` line is not reported as removed; a known-results entry header is not flagged; lines quantifying over a named list ("all six hosts") are listed under `[LIST]`.
- `project.toml [scans] allow_words` lists words `hedge-scan` and `math-hygiene-scan` leave alone (the crypto sense of "classical").
- `stale-status-scan`: ignores spacing and dash differences, accepts a directory, tags each hit with the phrase it matched when you give several, and `--keep "<new wording>"` stops a widened phrase from flagging its own fix.
- `define-check` no longer flags names that the literature records in `wiki/raw` use (a short code such as `M3` still is); `link-check` skips `wiki/raw`, where pdftotext notation looked like links.
- `bin/residues --assumes` sees an `@assumes:` written inside a bullet (when it names a conjecture or a file), and the residue list ends with its own count, so no one counts its lines with grep.
- `bin/attempts`: `show <id>` prints a record; `log <id> "..." --refinement` adds a line to a record that already succeeded; a date at the start of a log text is not doubled; `--obstructions Q<nnn>` lists the set-aside and refuted lines of the conjectures that answer that question.
- `bin/guard-run --stdout` passes the command's output through to the caller (the verdict goes to stderr); `bin/guard-run`, `bin/bg-run` and `bin/heartbeat` report a command that a signal killed as failed (exit 128 plus the signal number) and never as success; `bin/bg-run --running DIR` counts the runs still going by process group.
- `bin/lean-build` counts the `sorry` warning in the backtick form newer Lean prints, and its HEALTH line agrees with the listing; `bin/lib-find` also searches the Lake packages or directories listed in `project.toml` (`[stack] lib_packages`, `lib_dirs`).
- The retro skill's transcript script reads the configured config directory (`CLAUDE_CONFIG_DIR`) instead of `~/.claude`; the `.gitignore` covers a `build/` folder at any depth under `writeups/`.

### Literature and known results

- `lit-search` searches one level up (the general setting) when nothing turns up at the question's level, searches talks, slides and blog posts for where an idea came from (marked "talk evidence"), runs a recency leg when the brief asks (preprint servers on the topic's exact name, last two years, each hit read or unread), gives each source's version and kind, tries the journal copy before giving up, and reads formulas from the PDF page. Opening a line of work now starts a recency leg, recorded under `## Prior art` in the work folder's README and repeated monthly.
- The `ingest` skill reads formulas from the PDF page rather than the text extraction, tries the journal copy before asking you for a PDF, records the source kind, and takes nothing from a reviewer's report.
- New `import` skill and `docs/discipline/importing.md`: bring research over from another project with the source read-only at a fixed commit, its harness never merged, statuses and owner levers reset, and every piece tagged `migrated-from:`.
- Known-results entries carry `version:` (arXiv id with version, DOI, edition), `source-kind:` (published, preprint, notes, talk) and `polarity:` (stated by an author, claimed by a worker, rejected by a reviewer); `bin/wiki-check` lists entries that lack them. A project made with 0.3.0 needs those lines added to its existing entries.
- New `bin/cite-currency`, opt-in: with `--online` it asks arXiv and Crossref whether a pinned source has a later version, a withdrawal or error comment, or a published correction. It sends only the ids and DOIs, and does nothing without the flag.
- The commit gate checks the target of a conjecture's `settled-by: known-results/<file>.md#R<n>` line: the entry must be `kind: proved` with `read: firsthand` or `read: corroborated`, not superseded or narrowed, and polarity `stated`.
- An argued-claim file has a `Known results checked:` line.
- `hedge-scan --diff` also reports a dropped scope qualifier ("assuming GRH", "for n sufficiently large", "in characteristic 0", "almost all") and a citing line whose theorem number or arXiv version changed with no matching change to its known-results record; new `hedge-scan --tex` lists the theorem, lemma, proposition and corollary bodies of a `.tex` file that differ from HEAD.

### The reviewer bench

- The reviewer bench marks each item `tune` or `acceptance`, records the commit, a dirty flag and
  a hash of the items in every result row, and `bin/test` fails when a reviewer's prompt changes
  without a registered measurement.

### Review stamps and the commit gate

- `bin/gate-stamp` takes its options anywhere among the arguments, and `--caveat-ok` once
  per caveat line. The match ignores list markers, emphasis and spacing, and a refusal lists
  every unmatched line at once with the exact form that would be accepted.
- A stamp keeps the reviewer's reply whole up to 20000 characters (8000 for a failing
  verdict; `[gates] excerpt_max` and `fail_excerpt_max`, 0 for no limit). It used to keep
  2000 and 500, which cut off deferred minor points.
- On Claude Code, `bin/gate-stamp ... --from-agent <agent-id>` reads the reviewer's reply
  and model from its saved transcript, in the configured config folder. A stamp typed in by
  hand that matches none of that reviewer's saved replies pauses once. A stamp under 300
  characters prints a warning.
- New stamp kind `--kind fix-check`. A reviewer that passed a file with minor points listed
  is sent only those points and re-confirms them. Its pass counts only after that reviewer's
  pass on an earlier version in the same review cycle, it never counts as a last look, and
  it does not count toward the re-review limit.
- A reviewer reply that errored, timed out or has no readable verdict is an abstention.
  Nothing is recorded, it is not treated as a rejection, and the reviewer is sent again. A
  verdict word that the reply's Verdict line does not give is refused, and every refusal
  about verdict words lists the valid ones.
- Each stamp records the reviewer's model. `bin/gate-stamp --list` shows it and notes a file
  where every passing reviewer ran on one model family.
- `bin/gate-stamp --new-cycle <path>` without a reason now shows the current cycle and
  writes nothing. A `.gates` file the script creates is registered with git, so a commit
  that names it in its path list no longer fails.
- New `bin/gate-state <path>`: per reviewer, the last verdict, whether it is on the current
  or an earlier version, the cycle and review count, and the scope.
- The commit gate warns, without refusing, when a staged file's Status line disagrees with
  its stamps, and when a changed log file is left out of the commit. `argued: none` no
  longer counts as argued evidence.

### Review rounds on minor points

- A passing verdict whose issues are all minor ends the round: commit the text as reviewed,
  and the minor points are held, word for word, for the file's next substantive revision.
  `bin/gate-stamp --held [path]` lists them; a pass with minor points says so when stamped.
  On Claude Code a hook refuses once a reviewer dispatch that looks like a round for held
  minor points alone (re-issue it for a substantive revision or the tidy-up round).
- The gate-chain skill adds: a fix to text that several files restate goes to all of them in
  one brief; a tidy-up round applies the held points in one batch before you read a
  reader-facing document.
- The claim-auditor's stamp, like the proof-referee's, is keyed to part of the file: the
  stated results and the claim lines (headings, frontmatter, bold leads, labelled lines and
  sections such as Summary or Gaps). Applying the referee's minor points to a proof no longer
  voids it. Turn it off with `claim_keyed = []` in `project.toml` `[gates.proof]`.
- The review limit (three reviews of a document per reviewer and cycle) is now
  `project.toml` `[review] limit`. The interview reads the default back to you; raise it there
  any time (and as `review.limit` in `docs/init-answers.json`, so an upgrade keeps it). `bin/gate-stamp` says when a review reaches it.

### Shell, guard and git

- A time limit that works on macOS: `bin/time-limit <seconds> -- <cmd>` kills the command's
  whole process group at the limit (macOS has no `timeout`). The long-run rules and the agent
  brief name it.
- `bin/commit -m '<msg>' -- <paths>` stages and commits exactly the named paths, new files
  included. The guard now refuses the git pathspec traps that fail a commit: a message after
  `--`, a new file in a pathspec commit before it was added, and `git add` of an ignored path.
- The guard refuses a scripted write (a redirect, `tee`, `sed -i`, `cp`, `mv`, `install` or
  `rsync` over it, a Python write) to a Markdown file git tracks and points at the edit tool
  and `bin/replace`.
- A guard refusal of one part of a longer command names that part and says that nothing in
  the call ran, so the rest can be re-issued. Refusals under zsh list the common zsh traps,
  and a variable named `path` (which replaces PATH in zsh) is refused; the agent brief lists
  the same traps.
- Privacy: the guard nudges on a recursive search of your home folder outside the project
  and refuses a network request that carries your git email address (on Claude Code also
  for its search and web tools). Both are on by default and switchable in `project.toml`
  `[guard]`.
- An opt-in backup: with `[guard] backup_push = true`, each commit is pushed to
  `backup_remote` (default `origin`) in the background, never forced and never failing the
  commit. Off by default.
- The failure log reads compound commands properly: a failure is put down to the command
  whose exit status the shell returned, `grep -c` finding nothing is not a failure, output
  read by `grep`/`cat`/`tail` is not taken for a crash, and expected lines (PARI/GP's
  stack-growth warnings, a line marked `(expected ...)`; `[stack] expected_lines`) are
  ignored.

### Dispatch hooks

- Dispatch hooks: the question-tie check stays silent on a brief that says
  `No question tie: <reason>` or `tie: exempt (literature search / scouting / review)`, on a
  fix round or wording-only brief marked `kind: fix` or `kind: wording`, and on a brief that
  only ingests sources; a brief that runs the project's own programs (its run command and
  research commands) still counts as computation.
- Dispatch hooks: re-issuing a nudged dispatch proceeds even when you edited the brief
  (the tie, large-document and brief-lint nudges are keyed on the task, the document and the
  session, not the wording).
- The literature-search hooks no longer treat a reviewer's dispatch, or a drafting brief that
  runs no search, as a search; the commit-time check looks only at the files a pathspec
  commit names (with or without `--`), and not at text moved from committed drafts or at
  citations of keys the project already cites.
- The commit gate's dispatch log reads a brief file the prompt points to, so a reviewer
  briefed by file is recorded against the document the brief names, and only its `FILE:`
  line's files are recorded when it has one.
- The brief-leak check also reads the files a reviewer brief points at: a path under `.gates/`,
  a worker's handback (`CREDENCE NOW`), the author check (`author-miss:`) or a saved passing
  verdict is flagged. A phrase quoted from the document under review ("the previous round of
  the protocol") no longer counts as a leak.
- Fewer false nudges: the orphan check accepts a commit whose own here-document adds the
  index row; the stale-scan nudge skips a `kind: wording` re-review; the brief lint no longer
  reads "time parameters" in a review brief as a timing request; the durable-record guard
  reads "Q001 as written" as a reference, not a claimed write.

### What goes to you

- A report that waits on you ends with a numbered **Needs you** list: one decision per item,
  each phrased as the agent's recommendation so a bare "yes" accepts it, with why it is yours,
  what each answer changes, every label defined, and the exact command or link for a manual
  step. A hook asks the agent once to add the list when a final message asks you something
  without it.
- On Claude Code, a structured question whose options are described in a few words, or that
  uses a label ("option B") it never defines, is refused once. The question nudges stay
  quiet for 30 minutes after a question reached you, so a walkthrough of several decisions
  flows, and the pick-one nudge no longer fires on decisions that are yours by rule.
- New `bin/needs-you` keeps the queue of what waits on you, so agents keep working after
  asking: items are ranked by what they unblock, withdrawn when an agent settles one itself,
  and printed as the list. A request to approve a long run must state its time limit, how it
  is watched and what happens on failure; a manual step must say what the agent tried first.
- New `bin/status`: one screen of what waits on you, documents at the review limit, flagged
  lines of attack, runs not analysed yet, the active questions and each line of work's next
  step.
- A stalled proof with a precise gap becomes a **stuck point**: a five-line block in its work
  folder (the strategy, the gap as the reviewer put it, what was tried, what would close it,
  the question), queued for you while other work goes on.
- Agents settle what a short reading, derivation or small scout can settle before asking you,
  and try a manual step once themselves before handing it to you.
- Reports name each deliverable's file and what started each line of work, put tooling notes
  last, give a milestone's settled cases (`Settled: none` allowed) and a one-row scope for
  each new theorem, and after you were away end with what was **decided without you**, with
  how to undo each.
- New `notes/standing-views.md`: your dated answers on scope and permission, in your words.
  Agents append them when you answer and do not ask again; Claude Code sessions get the file
  at start.
- When you are thinking aloud, the agent discusses (deeper questions, the strongest objection)
  rather than writing a plan or a file.
- Questions get a `## Surface if found` section for results you want reported even when they
  answer nothing; only you add lines, and agents check it before reporting.
- Your yes to a promotion or a `@priority` line is recorded in your words,
  `approved-by: <date> "<your words>"`; `bin/question-check` warns when it is missing and fails
  a malformed one.
- When you keep several questions active, the warning offers to raise `warn_active_over` to
  that number, and a question is never proposed for parking only because it got no recent
  work. A program-review offer says what the review checks and needs.

### Relaying and writing from memory

- New `bin/quote-check`: finds each quoted passage of a draft, a summary or a reviewer's reply
  in its sources (`wiki/raw/` by default, or `--in <file or folder>`) and prints the
  `file:line` it starts on. Matching ignores case, line breaks, quote and dash styles,
  hyphenation and markup; a passage it cannot find is reported "unlocated", never "false".
- New `bin/number-check`: finds each number a text cites in the run outputs it came from (the
  run bundle the file sits in by default, or `--in`), by value, with rounding at the precision
  written ("0.41" matches 0.4127 and says so); labels such as dates, "Lemma 3" and
  identifiers are skipped. Also "unlocated", never "false".
- On Claude Code, a brief to a worker that relays a reviewer's proposed fix (a pasted issue
  line, "the referee's suggested wording", "per the review") without a
  `checked: <file>:<line> — <what was compared>` line is refused once (`relay-check-nudge`).
  The gate-chain skill has a new section, "Relaying a reviewer's text": check a proposed fix
  against its source before relaying it, check what a reply quotes, and re-open a source two
  reviewers read differently and say which reading the text follows.
- A quote, line number, author list or reviewer reply that reached an agent through a context
  summary or memory is re-read from its source before it goes into a record, a stamp or a
  brief (the firsthand-checks rules).
- Every agent's rules now say that on a fact a source (the paper, its `wiki/raw/` copy, a
  run's output, the code) outranks a rule file, a note or memory, and that the agent names
  each stale line it found in its final reply.

### Gate rules, briefs and owner levers

- A line in a work note labelled `[computed: ...]` or `[proved: ...]` records a finding: the commit
  gate now asks for the `claim-auditor` when such a line is added or edited (the work folder's
  README excepted). Any `[[gates.rules]]` entry can do the same with `changed_when`, a regex an
  added or edited line must match.
- A reviewed result is not undone on an objection alone. A commit that deletes, rewrites or
  reverts lines of a statement or proof that passed review is refused unless the new text has
  passed review since, or `bin/gate-stamp --new-cycle <path> "<evidence>"` recorded checkable
  evidence (a file:line, a hash, an id, a URL). The gate-chain skill says the same: check an
  objection before acting on it.
- New `bin/brief-scaffold <gate> <file>` prints a reviewer brief to fill in: the changed line
  ranges, the scope, the citations the changed lines make (each awaiting its pasted statement)
  and the gate's verdict words. `bin/brief-scaffold --markers <file> --lines a-b` lists the
  attribution and status markers a summary, re-sync or gloss brief must keep (the MARKERS block,
  now in the brief checklist).
- On Claude Code, a reviewer brief whose `CITED:` entry names a result without pasting its
  statement is stopped once.
- The gate-chain skill: a document that mostly restates cited sources gets one claim-auditor
  pass on its attributions before the first proof-referee round, and drafts meant for a
  record get an advisory claim-auditor round alongside it; an option recommended to the owner
  on a modelling or scope decision is attacked by the red-team first, and wording options for a
  record are checked by the claim-auditor before the owner is asked.
- New hook `owner-lever-check`: before an agent activates a question, sets `@priority`, promotes
  a conjecture, edits the standing procedures, or writes an `owner-decision:` /
  `owner-override:` / `approved-by:` line, it reads the owner's messages in the session and stops
  the edit once if none asks for it or the quoted words are not the owner's. On Codex its
  reading of the session is untested.

### Mandates, live dispatches and parallel sessions

- `bin/mandate on "<your words>"` records a standing mandate ("I am away until tonight; keep everything running"); `bin/mandate off` clears it. While it is recorded, the coordinator (Claude Code) is reminded of it after every summary, and a turn that ends with fewer than two lines running (background agents and tasks, plus runs tracked by `bin/bg-run --runs runs/`) is asked once an hour to start the open lines or say why none can run. A message from you that reads like a mandate, with none recorded, gets a reminder to record it.
- Every agent the coordinator dispatches is written to `logs/state/dispatches-live.jsonl`. At a session start, after a summary and after your next message, the coordinator sees the dispatches that never finished (lost to a usage limit, an outage or a closed session) and is told to look for their output before dispatching again. `bin/status` lists them, with the mandate, at the top.
- After a summary the coordinator is told that the summary is not the record and re-reads the files that hold the state (the conjecture ledger, the questions, the work folders, what waits on you, review state); the session-start context includes `bin/status` so the first read is already done.
- When the coordinator has itself written more than about 80 lines of drafted text in one turn (wiki pages, notes, write-ups; records and briefs not counted), it is told once that drafting goes to a worker. Bypass: `DELEGATION_OK=1`.
- New page `docs/discipline/coordination.md`: the mandate, live dispatches, re-reading after a summary, drafting through workers, two coordinator sessions in one checkout, and parallel coordinators in git worktrees. The session-start context says when another main session worked in the same folder in the last hour.
- `bin/gate-stamp --withdraw-cycle <id> "<why>"` withdraws a review-cycle marker written by mistake, by its id; `--new-cycle` prints the id. Deleting "the last line" of `.gates/cycles.jsonl` could remove another session's line.
- Every task now includes, without asking you, ingesting a source it needs and a computation expected to finish in under about ten minutes (`docs/discipline/owner-reports.md`).

### The reflection loop and rule maintenance

- Every fix the reflection loop applies is kept in a rule record, `logs/rules.jsonl`: what it targets, which agent and stage it applies to, what checks it (a script, a reviewer, or nothing), and the model and effort it was tested under. `bin/journal --rules` shows, for each fix, how often its friction occurred before and after it and suggests a verdict (`helped`, `hurt`, `no observed effect`, `confounded`); each pass records one. A fix with no observed effect at two passes is moved up the ladder or proposed for removal, and a fix that hurt is proposed for reverting.
- An AUTO fix is recorded with `bin/journal --applied`, which refuses it unless the logged case was replayed once without and once with the fix (or, for a script, its selftest ran the case). A case that cannot be rerun, or a replay that shows no change, sends the fix to you as a proposal instead.
- Proposals from a reflection pass or a retro state their targets, scope and check, and whether they merge with or replace an existing rule; `bin/journal --pending` shows these to you. A fix that adds text to the files every session loads (`AGENTS.md`, `COORDINATOR.md`) names what it cuts there.
- Passes and retros draft each fix twice: once as a change to how the agents work (a hook, script, skill or brief), once as something a mathematician in your field knows (a field rule, a discipline doc, a known result).
- When the coordinator's model or effort changes, `bin/journal --rules` flags each fix tested under the old one for a re-test with and without it; a fix the new model no longer needs is proposed for removal.
- For init-math's own tests: `tests/behavior/run.py --without MODULE` runs the behaviour scenarios on projects without a module, `--compare` sets two batches side by side, and docs/TESTING.md says what to re-run when the default model changes. A new test, `tests/test_drift.py`, checks that the module count, core modules, dependencies, reviewer names and status words stated in the docs and templates match their sources.

### Writing for readers: the writing pipeline

- A paper or chapter that carries proofs now goes through a writing pipeline before any reader prose is written (`docs/discipline/exposition.md`, "The writing pipeline"): a new `digester` agent turns each proof into a proof map (the key idea, each step marked load-bearing or routine, where the difficulty is, what the source has that the result does not use); a referee checks each map; the coordinator drafts a spine (`writeups/<paper-slug>/spine.md`, from `docs/templates/spine.md`): the reader and the facts they lack, each section's question, the minimal path with each item marked `main` or `aside`, proof styles, figures and a budget in words of prose, self-checked against the structure rules. You approve the spine. Then a new `writer` drafts from it, a new `structure-editor` reads the draft as you would, a new `simplifier` shortens it with the same mathematics, the structure-editor reads it a second time for readability, and the fidelity check compares it with the record.
- The `structure-editor`'s verdicts (`ON-SPINE`, `ON-SPINE-MINOR`, `RESTRUCTURE`, `SPINE-DEFECT`) are registered in `project.toml`. `SPINE-DEFECT` comes to you: reviewers do not re-decide the spine. A paper whose README names a spine (`spine:`) needs the structure-editor's pass on its root file at release, besides the reader reviewers.
- New page `docs/discipline/style-guide.md`: a live style guide that wins over the general rules. It starts with general rules (headings that describe content, no section for a bare theorem, each section opened by the question it answers, an overview that prepares rather than convinces, asides in fixed places, length in words of prose) and grows from your notes on each first reading of a draft, which are counted and classified.
- The expositor reads the style guide and the spine, and checks the structure rules (its new item K).
- New script `bin/prose-words <file>`: a write-up's length in words of prose, per section, without displayed mathematics, figures, tables or technical notes; `--budget N` compares with the spine's budget.
- A paper that also serves as a record of the project's work is split into the book and a companion reference (status grids, argued claims, the review record), each chapter ending with a short "Not covered here".
- Restating a gated record elsewhere is pointer-style: its headline with its qualifiers as recorded, then a pointer; a file that does not own the outcome carries a bare pointer (the `gate-chain` skill; the ledger has the same rule for an entry whose result is argued in its own document).
- New script `bin/record-map writeups/<paper-slug>` drafts `ai-use.md`: a map from each theorem of the paper to the record it comes from (status, passing reviews, lines of attack), and what the record shows about AI use (attempts, worker returns, reviews, models). Who proposed each step, every use of AI outside the project's record, and the statement itself are left for you to confirm; `bin/record-map --check` fails until you have, and only then do the map and the statement enter the paper.

### Worker failures, withdrawn questions and ledger dependencies

- A worker's PARTIAL or NEED-DIRECTION return now says `FAILURE: local` (this brick's route failed) or `FAILURE: plan` (a sibling brick built the same way would fail too), and names the one fact that would unblock it on a `MISSING:` line. When a return says `plan`, or two name the same missing fact, the coordinator stops the sibling bricks, checks that fact once and revises the plan.
- A whole subtree of questions can be taken out of work in one edit: `withdrawn: YYYY-MM-DD <reason>` on a question covers it and every satellite and special case below it. `bin/tie-check` refuses tasks tied to them and `bin/question-check` parks their conjectures; deleting the line restores them. Your active questions are never withdrawn by an agent.
- Conjectures can list what they rest on: `rests-on: [C001@supported, wiki/known-results/x.md]`. When a premise is refuted, changes status or is revised (a `revised:` line), `bin/residues --recheck` lists each entry built on it and what is downstream, the plain `bin/residues` report leads with them, and `bin/question-check` warns at commit until each is rechecked and its pin updated. `bin/residues --dependents C<nnn>` shows what rests on an entry before you change it.
- The brief, handoff and experiment templates list all eight tie kinds, `via: none <reason>` and `baseline:`, and carry a filled example block (`bin/tie-check` ignores a `## Question tie (example)` heading).
- The gate chain says how to review a proof that cites a run bundle: the reduction is refereed like any proof step, and the bundle is checked against the experiment's `## Proof role` and its known-answer check before the claim-auditor.

### Workers leave the records to the coordinator

- A new hook, `worker-records-guard`, refuses once when a worker-tier agent (`worker`,
  `exp-worker`, `lean-worker`, `lit-search`, or any agent you add to `[tiers] worker_agents` in
  `project.toml`) edits a question file, the attempt ledger or `.gates/`, adds or changes a
  conjecture's `status:` or owner-lever line, or runs `bin/gate-stamp` or a writing
  `bin/attempts` command (the list is `[tiers] worker_refused_commands`). The worker puts the
  change in its return and the coordinator makes it. The coordinator's own edits are never
  touched. If the hook itself fails, the call goes through and the error is logged.
  `WORKER_RECORDS_OK=1` lets a write through and logs it. A probe on Claude Code 2.1.332
  confirmed that a call made inside a subagent names it; on Codex, edits made by a subagent are
  unmeasured. Other shell writes (a redirection, `sed -i`) are not caught.

### Worker delegation, bookkeeping scripts and slimmed skills

- New hook `worker-model-guard.py` (Claude and Antigravity `PreToolUse` on spawn) blocks
  unjustified strong-model overrides on worker-tier agents unless the brief includes
  `strong-override: <reason>` (or `WORKER_MODEL_OK=1`), closes the parallel `sent` row in
  `logs/state/dispatches-live.jsonl` when hard-blocking, and nudges once when spawning
  `general-purpose` without `strong-agent-reason:`.
- New `fix-worker` agent (worker tier) for applying verified reviewer fixes, paired with
  `bin/brief-scaffold --fix <file>`.
- `bin/brief-scaffold` adds `--fill` and `--per-result` (extracting `CLAIM:`, `CHANGED:`, and
  verbatim `CITED:` blocks), plus an **opt-in** guarded `--scoped` mode that refuses unresolved
  `CITED:` placeholders and briefs over 50,000 characters (`--scoped` is off for
  `claim-auditor` auto-routing after a live paired bench failed the recall and cost bar).
- Mechanical bookkeeping helpers reduce coordinator turns: `bin/gate-step` (stamp + state +
  numbered objections in one call), `bin/sync-claim` (check/sync restating lines), and
  `bin/commit --auto-logs`.
- The `gate-chain`, `manuscript-audit`, `reflect` and `retro` skills were slimmed so far less
  skill text is re-attached after a compaction, with branch details kept in `docs/discipline/`.

### Cross-model audit and severity-check guard

- New `bin/cross-audit` selects a deterministic 1-in-N sample of recently passed claims
  (plus leak-free `--export` for manual cross-model review), recorded with non-blocking
  `bin/gate-stamp --kind audit` (counted by `one_family()`).
- Same-family `severity-check` `NO-MAJOR` can no longer silently overrule a cross-model
  `proof-referee` `NEEDS-WORK` (`bin/gate-stamp` and `.githooks/pre-commit` compare
  `model_family()`, falling back to `.gates/dispatches.jsonl`).

### Construction mode

- New on-demand `construct` skill (`22-attempts`) covering a six-stage construction loop
  (baseline reproduction, parallel shape exploration via `/swarm` `workspace="share"` or
  standard subagents, scaling, repair-and-refute iteration, ablation, and red-teaming) with
  self-contained lemma statements and isolated verification before promotion.
- `bin/attempts` adds `new --parent`/`--shape` and a soft `REPAIR CAP` warning after 4
  consecutive `--repair` entries without a refinement or status change.
- `bin/exp-run` records and checks SHA-256 hashes of the driver and checker files so a
  post-smoke edit cannot run `--full` or `--deep` silently.

### Commit-gate, guard and Lean hardening

- `bin/gate-stamp` refuses verdict-only stubs (under 15 non-header body characters), blocks
  `--caveat-ok` waivers on explicit reviewer scope omissions (`Not checked:`, `Limitation:`,
  etc.) or coordinator self-verification reasons, detects policy refusals as abstentions
  rather than rejections, and folds Unicode dashes/quotes when matching caveats.
- `.githooks/pre-commit` refuses staged `.lean` files containing `sorry`, `admit`,
  `native_decide`, or `axiom` (`LEAN_SORRY_OK=1` bypass), warns on unstamped dispatches for
  staged files, fails closed on `TOMLDecodeError` (`GATE_OK=1` bypass), and checks `settled-by:`
  targets are tracked.
- `hooks/guard.py` refuses `bin/gate-stamp` chained with `git commit`/`bin/commit` across any
  separator other than `&&`, and guards `git config core.hooksPath` and cache/override bypasses.
- `bin/lean-build` adds `--strict` and stale `.olean` rebuilds in `--axioms`.

### Measured coordinator notes (Claude and Antigravity)

- On the 3-replicate `milestone` coordinator bench (`27` clauses per arm):
  - **Claude:** `sonnet` `high` compact scored `24/27` (`88.9%`, `$8.03`) and `opus` fresh
    scored `26/27` (`96.3%`, `$9.10`), both ahead of `opus` compact (`22/27`, `$17.24`).
    However, **combining `sonnet` + fresh sessions did not stack** (`21/27`, `77.8%`, `$4.32`).
    Claude's default `strong` tier remains `opus`; `tiers.md` and `stopping.md` record the
    measured tradeoffs.
  - **Antigravity (`fresh`):** both `gemini-4-neon-high` and `gemini-4-carbon-medium` scored
    `27/27` (`100.0%`), with `gemini-4-neon-high` running 2.5× faster (`1,811s` vs `4,578s`)
    and using 3.3× fewer coordinator tokens (`7.48M` vs `24.64M`).
- **`red-team` `effort@claude: high` (`df-*`, 6 items × 2 runs, cross-family Gemini grader):**
  both `medium` and `high` (`claude-opus-5-5`) hit `1.00` catch (`8/8` flawed, `6/6` major) and
  `0.00` false alarms (`0/4` controls), ceiling-saturated (`MDE = 0.00`); `high` took `29s`
  median / `$0.197` per run vs `25s` / `$0.180` for `medium`.

### Known limitations and unmeasured parts

- **Antigravity unprobed behaviors:** runtime `tools:` read-only enforcement on
  `invoke_subagent` workers, background callbacks, subagent resume, and interactive `/compact`
  step counts remain documented-only (`tests/behavior/run.py` does not yet drive `agy`).
- **Codex 0.4.0 changes** (including `worker-records-guard`, `owner-lever-check`, and the
  `COORDINATOR.md` split) are unmeasured on live Codex sessions.
- **Not yet live-benched in multi-day projects:** the delegation/bookkeeping tools
  (`worker-model-guard`, `fix-worker`, `bin/gate-step`, `bin/sync-claim`, slimmed skills),
  `bin/cross-audit`, `proof-plan`, and `construct` are covered by unit
  tests, selftests, and smoke checks, not multi-day telemetry.
- **`severity-check`** remains `unmeasured` (adopted earlier on the owner's waiver; its shipped
  agent reads files directly rather than pasted proof text).

## 0.3.0 (2026-11-22)

Released as <https://github.com/nkohen/init-math/releases/tag/v0.3.0>
(archived as <https://doi.org/10.5281/zenodo.24449455>).

Most of this release answers feedback from early use on Codex: reports that put a
reviewed lemma ahead of an unproved target, corrections that had to be given again, coined
vocabulary and heavy notation, a manuscript nobody could find, and a great deal of review
spent on text that had not changed. Several changes are specific to Codex and could not be
run on Codex before release; they are listed under [Unmeasured on Codex](#unmeasured-on-codex).

**Notice for Codex users: reviewers there are not read-only.** Codex's documentation says an
agent file's sandbox setting does not override the session's, so a reviewer has the
session's write access (and now its network). Agent files no longer carry a `sandbox_mode`
that suggested otherwise; a reviewer's instructions still say not to edit, and nothing
enforces it.

### Reports and stopping

- A report's first sentence says whether the target was reached to the extent intended, and
  if not, what it now rests on. Results marked new, known or inherited come next, then what
  is open; reviewers' verdicts come last. Reducing a target to a hypothesis is reported as
  "target not closed; it now rests on H", never as progress.
- "Complete X", "finish X" and "stop only at a theorem or an obstruction" are standing
  instructions: the agent carries on until X is done or it can name an obstruction. The
  continue-nudge (the hook that stops an agent ending a turn with work unfinished) now
  catches them; on Codex they become the session's goal.
- A step that will wait on an approval prompt is announced first.
- Multi-step work updates its RESUME HERE (the note in a work folder saying where to pick
  up) at the end of every working turn, so another session can pick it up.

### Corrections and the reflection loop

- A correction given twice becomes a proposed line in `notes/procedures.md`, the owner's
  standing procedures, which the main session reads at its start; `bin/selftest` fails when
  the file is missing or empty. Its "Proofs and write-ups" section is what the expositor
  reviews write-ups against.
- A question tie whose target is a single case (one family, one example) needs a
  `why-specific:` line, or `bin/tie-check` fails it. The tie-auditor checks the requested
  implication first, existence and coverage separately, and treats a requested answer of a
  different shape from the question's as a new goal. (The tie-auditor is the reviewer that
  checks a result answers the question it is tied to.)
- Rule files are counted: the render records each one's word count, `bin/selftest --budget`
  warns when one grows more than 15%, and the reflection pass then proposes a consolidation.
  A problem that recurs despite a rule gets a mechanism, or the rule is deleted.
  `bin/journal --archive` moves reviewed history to `notes/archive/`.
- Proposals waiting for the owner are shown only in the session that queued them, as a
  short addendum below the answer, not in place of it. Reflection passes and retrospectives
  put all pending proposals in one numbered message. Journal rows record their session.
- A lower auto-compaction limit is no longer offered as a way to save money. The owner's
  manual and the reflection pass now present it as a way to keep sessions focused: on two
  long-running projects, cheaper turns were offset by more compactions, each of which rebuilds
  the context.

### Language and notation

- Agents use the owner's words: a term the owner has not used is explained at first use or
  replaced, and an existing object never gets a new name. Feedback rows quote the owner
  verbatim.
- `bin/term-scan` lists terms in a manuscript or long reply that the owner never used, the
  glossary does not define and common English does not cover. `bin/notation-register` lists
  each symbol's first definition and uses, and flags one defined twice, defined differently in
  an appendix, or never used.
- Two exposition rules: economy of notation (one symbol per concept, proof-local symbols,
  declared free choices and the dependencies of constants), and a paper is not a briefing (no
  symbol tables, no agent aids, no citations in the abstract). The expositor runs a
  whole-document notation pass.
- A write-up states its exact relation to prior work in both directions. The provenance
  reviewer reports under-credit, overstatement and a missing relation; the first two fail it.
- Problem identity in the literature: a known-results entry states its problem by the class
  of objects and the defining conditions; `SEARCH-ALIASES.md` gains a "Problem names" table
  (same problem, different problem, special case, more general), which the interview offers
  and the first ingest fills; the literature search searches every name. Worker and proof
  briefs carry a `Known-results checked:` line, so a known result is cited rather than proved
  again.

### Write-ups and papers

- Each paper lives in `writeups/<paper-slug>/`, with a README that records its status
  (`draft`, `release`, `submitted`, `superseded`), root file, PDF, page count, target length,
  what it reports, and its Goals and Motivation in the owner's own words (asked once when
  empty). Removed text goes to `cut/`; `writeups/_index.md` marks which papers are current.
  No versioned copies: git holds the versions.
- `bin/build-paper` builds a paper outside the source folder and writes its page count, and
  the change, into the README.
- The reader reviewers run when a paper's status turns to `release` or `submitted`; the
  commit gate then requires their passes on the root file. Edits to a draft do not need them.
- `bin/hedge-scan --paper` flags phrases that concede more about novelty than the facts
  support, citations in the abstract, and symbol tables; also what only the project knows
  (question, conjecture or attempt ids, paths into its own folders, references to internal
  notes) and sentences that report a review ("passed review", a verdict word): a reader has
  public sources only, and review status lives in the project's records.
- The warning about work left in git-ignored `scratch/` folders counts only manuscripts and
  proof notes, never briefs, and shows once per session. `bin/doctor` adds warnings for TeX
  installed only on the Windows side and a side branch with week-old unmerged work, and notes
  (not warnings, so no agent reorganises work in progress) for a work folder of more than 150
  files and a LaTeX document outside `writeups/`.

### Review

- **Less churn.** The proof-referee's pass is tied to the stated results and their proofs, so
  editing a header or the surrounding prose no longer calls for a new review, while editing a
  statement or a proof does. Working documents (a work folder's README, plans, checkpoints,
  briefs, summaries, `scratch/`, `notes/`) are outside the proof check. A Markdown file is
  proof-checked only when it states a theorem, proposition, lemma or corollary. The red-team
  is required on promotions (raising a conjecture to a stronger status) and on a paper's main
  theorems (those marked `role: main`), not on supporting lemmas.
- **Re-reviews.** After a failing verdict, the re-review goes to a new reviewer with the full
  brief and what changed, never as a follow-up message to the reviewer that failed it. On
  Claude Code the commit gate enforces this.
- **Literature records** leave the proof check. A new or changed record gets one check that
  each quoted statement matches its source.
- **Manuscript audit.** A new `manuscript-audit` skill audits a whole paper when you ask:
  quick scans first (a new `bin/statement-inventory` lists numbered statements, what each
  uses, references to statements that do not exist and circular proofs), then referees on
  groups of statements, stress tests on the principal theorems, repairs attempted before
  reporting, and whole-paper passes for novelty, the literature, completeness, strength,
  simplification, notation, the paper's Goals and its length. It ends with issues rated
  Critical, Major, Moderate or Minor, an overall assessment, a dependency map and a numbered
  list of decisions.
- **An interrupted review is not an objection.** A review cut off by a usage limit or a tool
  failure is recorded as interrupted (`bin/gate-stamp --interrupted`): neither a pass nor a
  fail, and listed until it is re-run.
- **A dead route says what it rules out.** Setting a line of attack aside records what failed
  and on which class, and whether the needed statement failed or only a stronger sufficient
  condition did, so a cruder bound failing does not close a route that may still work.
- **Review misses.** When the owner finds an error in text a reviewer passed, a
  `review-miss:` line records it; the program review counts misses per reviewer.
- **Fewer scan runs.** `bin/check-changed` runs each applicable scan once over the changed
  files and prints one report grouped by file; it replaces running each scan on each file
  before every review. It prints every problem but only the advisories that matter first
  (headlines, invented codes, hygiene and scope flags), counting the rest; `--all` lists every
  one. On two research projects' recent commits that cut a report from a median of 452 and 131
  lines to 19 and 16.
- **Briefs kept in a file.** The hooks that check a dispatch (large documents, stale scans,
  question ties) read the brief file the prompt names, and take the brief's `FILE:` line as the
  document under review, so a tie or a target written in the file no longer draws a refusal.
- The red-team reads and searches files directly and runs only computations through
  `bin/guard-run` (the project's guarded runner). Measured on the reviewer bench (a fixed set
  of test claims the reviewers are scored on) before and after: 11 items, 3 runs each, no
  loss; both at the ceiling.

### Codex

- **Effort.** Each agent file sets its reasoning effort: `medium` for workers and the
  literature search, `high` for most reviewers. The claim-auditor and the proof-referee
  inherit the session's, so the owner's manual says to start `codex` at `high`.
- **Network.** Agents' commands may reach the network by default, so they can fetch papers;
  one interview answer keeps them offline. The ingest skill and the literature search say
  how to fetch a paper and what to do when a site refuses.
- **Edits.** `bin/replace` makes an exact-text edit and reads it back, for edits a patch tool
  gets wrong (LaTeX backslashes and braces, long lines). It works on both harnesses.
- **Delegation.** Agents spawn only the project's own roles (a default agent needs a stated
  reason), never override a role's model, give proofs and route choices to the strong tier,
  wake an idle agent with `followup_task` (Codex's message to an agent already running), and
  list their agents after a compaction.
- A Python traceback in a research command's output counts as a failed run (Codex's hook
  payload carries no exit code).

### Upgrading a project

- Files made from your interview answers (the first questions, conjectures and sources to
  read) are your research from day one: an upgrade leaves them exactly as you have them,
  edited or deleted, and says when init-math now writes such files differently.
- The upgrade also lists the files that both your project and the new version changed and that
  merged without a conflict, for the agent to look over: a fix your project already made can
  otherwise appear twice, and new text can restate a setting you changed.
- A project made with an older init-math can now be upgraded. The upgrade renders the
  project's stored answers with the newer init-math and merges the result in with git: your
  changes stay, files where both sides changed the same lines are listed for you, and
  questions added since take their defaults, which it reports. It refuses to start only if
  something basic is wrong (unsaved changes, or it cannot tell which version made the
  project), pushes nothing, and can be undone in one step. Its Codex steps (saving into the
  project's history from inside Codex's sandbox, approving the project's hooks again) are
  untested on Codex. Ask an agent in the project to
  follow init-math's `skills/init-math/upgrade.md`; the same route turns on a module you left
  out. See
  [the setup guide](../SETUP-GUIDE.md#upgrading-a-project-made-with-an-older-init-math).
- `docs/init-report.json` names the init-math that made a project by version and a hash of
  its renderer and templates, the same for every install of the same files (a download, a
  plugin install or a git checkout).

### Scripts fixed

- **Python older than 3.11.** Hooks, the commit gate and every `bin/` script re-run themselves
  under Python 3.11 or newer when an older `python3` starts them (macOS's own is 3.8 or 3.9;
  a version manager can put 3.10 first). Before, the commit gate skipped itself and let the
  commit through. `HOOK_PYTHON` names the interpreter to use.
- `bin/define-check` no longer flags a citation key (BR93, NRS21) the project cites as one
  somewhere.

- Commit gate: a staged binary file under a review rule is refused with an explanation
  instead of crashing the check; a proof starts only at a proof marker, not at prose that
  begins with the word "Proof"; a clearer message when a tie-auditor verdict is stamped.
- `bin/link-check` skips git-ignored files unless named, and ignores TeX math and operator
  notation; `bin/define-check` ignores DOIs; the "recorded" check pairs a verb and a record
  only within one sentence.
- `bin/guard-run` writes a unique log, passes standard input through (here-documents work)
  and can show the end of the child's errors (`--tail`); `bin/cache` reads negative numbers
  as values; PDFs and other binary files are marked binary for git; `bin/doctor`'s hooks
  check no longer fails a session whose hooks simply have not run yet; `bin/glossary` skips
  table headers. `bin/guard-run --selftest` no longer fails falsely on a busy machine: its
  memory check's child keeps its pages resident, and its timing check allows for a slow start.
  (The memory limit itself counts resident memory, so memory the system has paged out is not
  counted against it.)

### Reviewer changes measured on Claude Code

- The proof-referee rates a citation problem by its repair, like any other point, and runs on
  Sonnet 5.5 at `high` effort.
- When the proof-referee fails a proof, a new `severity-check` agent rules on each point it
  rated major; if none stays major, the review counts as passed with minor points.
- The claim-auditor runs at `medium` effort, on the strong model.
- Generated Claude projects switch off Claude Code's advisor tool: on the referee it gave no
  measurable gain at about 2.5 times the cost.

Each of these was measured on the reviewer bench (a fixed set of test claims the reviewers
are scored on) before it shipped ([TESTING.md](TESTING.md)); see Known limitations for the
one place each fell short.

### For contributors

- A generated `AGENTS.md` may be up to 24 KiB (Codex stops reading at 32 KiB).
- Behaviour scenarios (scripted test conversations) added: `target-not-closed`, `finish-means-finish`,
  `known-special-case`, `notation-load`, `fresh-rereview` and `manuscript-audit-novelty`. The
  scenario runner pins the model's effort on Claude runs too.
- `tools/codex-telemetry/` turns a Codex session export into a metrics table, so the effect
  of a change can be measured on the next export ([TESTING.md](TESTING.md)).

### Unmeasured on Codex

These behaviours were built from Codex's documentation or from what a Codex project showed,
and tested without a model, but not yet run in a Codex session:

- reasoning effort set per agent file, and starting a session at `high`;
- network access on by default, and the interview's opt-out;
- `bin/replace` in place of failed patch edits;
- the delegation rules: own roles only, no model overrides, `followup_task` to wake an idle
  agent, listing agents after a compaction;
- a "complete X" instruction set as the session's goal;
- a re-review going to a new reviewer (on Codex this is the procedure only; nothing enforces
  it);
- `Known-results checked:` in briefs, enforced on Codex by the worker's own instructions
  (Codex hooks cannot read a brief);
- `notes/procedures.md` read at the start of a session;
- session tags on journal rows and the per-session proposals reminder (which depend on
  Codex's session id), and the journal's locking on a project inside WSL;
- `bin/doctor`'s hooks check, which reads the session id;
- a traceback counted as a failed research run;
- the upgrade's Codex steps (committing from inside the sandbox, trusting the hooks again).

### Known limitations

- **Reviewers on Codex are not read-only**: see the notice at the top.
- **Some reviewer changes are drafted, not shipped.** The claim-auditor, proof-referee and
  severity-check prompts were held fixed after the measured changes above, while those are
  compared on real projects. Changes that would touch them, such as a sharper claim-auditor
  brief for literature records, wait for that comparison and a bench run.
- **The severity check can clear a real flaw** when the referee failed a proof for small
  points and missed the real one: on one bench item the new referee with the severity check
  caught the flaw in 1 of 3 runs, against 3 of 3 before; everything else measured tied or
  improved. The claim-auditor at `medium` caught slightly fewer major flaws (20 of 27 runs,
  against 21) while passing more correct claims (45 of 60, against 37) with fewer false alarms.
- **A released paper's later edits are not reviewed again** while its status stays
  `release`; set it back to `draft` and release again to have the readers rerun.
- On Codex, a follow-up to a reused reviewer counts as a new dispatch, so the commit gate
  cannot tell a fresh re-review from a follow-up there.
- On Codex the web search tool reads a cached index; a page newer than the index is
  reachable only by a command (`curl`).

## 0.2.0 (2026-11-04)

The first public release: <https://github.com/nkohen/init-math/releases/tag/v0.2.0>
(archived as <https://doi.org/10.5281/zenodo.23973380>).
