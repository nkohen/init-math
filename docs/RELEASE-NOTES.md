# Release notes

What changed in each version of init-math, for people who use it. A project made with an
earlier version keeps working as it is; to bring it up to date, see
[Upgrading a project made with an older init-math](../SETUP-GUIDE.md#upgrading-a-project-made-with-an-older-init-math).
What a generated project contains is in [MODULES.md](MODULES.md).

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
