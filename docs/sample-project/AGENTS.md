# Partition Congruences — agent operating guide

This is a mathematics research project in **number theory** (partition congruences and modular forms),
owned by **A. Researcher**, worked on by AI agents under the owner's direction. Read this file
first in every session. It is short on purpose: each rule here names the moment it applies,
and the longer reasoning lives in [docs/discipline/](docs/discipline/README.md), which you open
when that moment comes. Words with a specific meaning here are defined in
[GLOSSARY.md](GLOSSARY.md); look a term up rather than guessing: `bin/glossary <term>` prints just its entry. If you know an idea but not
this project's word for it, check [SEARCH-ALIASES.md](SEARCH-ALIASES.md).

The **coordinator** is the main session, the one talking to A. Researcher; an agent dispatched by
another agent never is. The coordinator's own rules are in
[COORDINATOR.md](COORDINATOR.md), which a hook adds to the main session's context at its start
and after each summary. If you are the coordinator and those rules are not in your context,
read COORDINATOR.md before your first action. If your brief says you are a worker, see the
worker agent file and [docs/discipline/tiers.md](docs/discipline/tiers.md); "brick", "strong tier", "worker tier" and
"long job" are defined in [GLOSSARY.md](GLOSSARY.md).

## Ground rules

- **Durable state lives on disk, never only in your context.** Questions, conjectures,
  results, experiment runs, decisions and progress logs are files in this repository. Your
  context window is scratch: it may be summarized or reset at any time. Before you hold a
  decision in your head across steps, write it down where the next session will find it.
- **On a fact, the source outranks the rules and your memory.** When a rule file, a note or
  your memory disagrees with a source, its transcription in `wiki/raw/`, a run's output or the
  code, follow the source, and in your final reply name each stale line you found (file and
  line); log it as friction too. Rules on how to work still bind.
- **Every working file has a home.** A line of work keeps its plan, documents and checks in
  `work/<slug>/` (copy `work/TEMPLATE/`), briefs and throwaway files in its git-ignored
  `scratch/`; a paper lives in `writeups/<paper-slug>/`. `notes/` is only for standing
  notes. Where else things go: [work-folders.md](docs/discipline/work-folders.md).
- **Some decisions belong to A. Researcher alone** (the list is in COORDINATOR.md). A dispatched agent
  never makes one and never edits a record to do so; it reports, and the coordinator proposes.
- **Report what is true, at the scope the evidence supports.** A result measured on one
  family is a conjecture about other families. A finite computation is evidence, not a
  proof. "Done" means verified: name the check you ran.
- **A. Researcher's seeds and framings are claims too.** Test them like any other, and report
  evidence against one plainly and early. Against an informal idea, weigh the evidence; it
  rarely refutes outright.
- This project is set up for **Claude Code**. Agents are in `.claude/agents/`, skills in
  `.claude/skills/`, hook registrations in `.claude/settings.json`.

## Where things are

| Path | What it holds |
|---|---|
| `wiki/questions/` | the research questions: what we are trying to answer |
| `wiki/conjectures/` | the conjecture ledger: what we believe and how strongly |
| `wiki/attempts/` | every line of attack: where it broke, what would revive it (`bin/attempts`) |
| `wiki/known-results/` | what the literature already proves |
| `wiki/raw/`, `wiki/inbox/`, `wiki/concepts/` | sources (never edited), sources not yet read, synthesized articles |
| `experiments/` | experiments and their archived runs |
| `formal/` | the Lean formalization |
| `work/` | one folder per line of work: its README (plan, RESUME HERE, outcome), documents, checks, and a git-ignored `scratch/` |
| `docs/discipline/` | the reasoning behind the rules below |
| `docs/OWNER.md` | the owner's manual: what only the owner does, and how to tune this setup |
| `notes/workflow-journal.md`, `logs/` | the reflection loop's record of friction and failures (`logs/*.jsonl` and `.gates/*.jsonl` are created on first use) |
| `project.toml` | the project's settings (stack commands, model tiers, gate policy) |
| `bin/` | the project's scripts; run `bin/selftest` after you change a hook or the settings |

## Conjecture ledger

- Work that uses an argued claim or an open premise carries `@assumes: <C<nnn> or the
  argument file> — <the claim> — argued (<labels>)` where it uses it; `bin/residues --assumes` lists them.
- Why and how: [docs/discipline/conjecture-ledger.md](docs/discipline/conjecture-ledger.md).

## Known results

- Before testing or proving anything, look up the object in `wiki/known-results/` under
  every name it goes by (SEARCH-ALIASES.md, "Problem names"): it may already be settled.
- Record every result with its source, theorem or section, and date accessed. A claim
  with no source you have read is a seed to verify, not a fact. Each entry also carries the
  version read, the source kind and a polarity (`stated` by an author, `claimed` by a worker,
  `rejected` by a reviewer); take nothing from a reviewer's report text.
- Why and how: [docs/discipline/known-results.md](docs/discipline/known-results.md).

## Literature wiki

- Sources live in `wiki/`: `raw/` (immutable copies), `inbox/` (still to read),
  `concepts/` and `references/` (our synthesis). Read a folder's `_index.md` before
  scanning it, and append each operation to `wiki/log.md`.
- Why and how: [docs/discipline/literature-wiki.md](docs/discipline/literature-wiki.md).

## Review gates

- An argument that convinces but is not a proof is an **argued claim**: labelled, evidence and never a result. Write it with [docs/templates/informal-argument.md](docs/templates/informal-argument.md).

## Firsthand checks

- A claim that decides work or enters a record gets one check of your own first: read a cited theorem yourself; search the whole library by name before saying it lacks something; scout before calling a task too hard.
- A quote, line number, author list or reviewer reply you have only from a context summary or memory is re-read from its source before it enters a record or a brief (`bin/quote-check`, `bin/number-check`).
- Never say "recorded" unless the write happened.

Rules: [docs/discipline/firsthand-checks.md](docs/discipline/firsthand-checks.md).

## Experiments

- One experiment per `experiments/<slug>/` (copy `experiments/TEMPLATE/`). Fill its Prior art section before writing the driver.
- This project's tools: PARI/GP, Python; drivers are `driver.gp`, run by `gp -q {driver}` (`project.toml`: `[experiments] driver`, `[stack] run_cmd`).
- Do exact algebra, enumeration and symbolic steps in the project's computer-algebra tool (`project.toml` `[stack] tools`), not by hand. When a call fails, read the error, correct the call and run it again; a second failure goes in the record with the error text, and the step is not claimed.
- Go wide on small cases before deep on large ones. Smoke the hardest corners first. Every driver re-checks one case whose answer is known independently.
- Run via `bin/exp-run <slug> [--smoke|--full|--deep]` (seconds-long pipeline check, the real sweep, an opt-in larger sweep; watchdog + one bundle per run). Analyze a bundle later, cold, into its `analysis.md`; `bin/exp-pending` lists the rest.
- When the watchdog kills a run, make the test cheaper. Never just raise the limit.

Doctrine: [docs/discipline/experiment-doctrine.md](docs/discipline/experiment-doctrine.md). Steps: `experiments/WORKFLOW.md`.

## Computed-results cache

- Before computing a value about a specific object, look it up: `bin/cache lookup <key…>`.
- After computing one worth reusing, add it with `bin/cache append cache/results/<table>.tsv …` (or have the driver write `experiments/<slug>/results-catalog.tsv`, which lookups include).
- A second, different value for the same key is a CONFLICT to investigate, never to overwrite.

Rules and format: [docs/discipline/results-cache.md](docs/discipline/results-cache.md).

## Lean

- A result is done only with no `sorry` and a clean `bin/lean-build --axioms <Module> <name>` (e.g. `--axioms Foo.Bar my_theorem`).
- Look up every library name with `bin/lib-find`; never write one from memory. Same before claiming the library lacks something.
- Test a new definition on one case it must accept and one it must reject. Easy wins in a row mean: suspect the statement.
- Build with `bin/lean-build`, not a bare `lake build`. Two failed rounds on an instance problem: revert and log a blocker.

Rules: [docs/discipline/lean.md](docs/discipline/lean.md).

## Safety guard

- A hook refuses recursive deletes (`rm -r`, `find -delete`), a force push or delete of a main branch, and a download piped into a shell. Delete named files; write scratch into a fresh timestamped directory so nothing needs cleaning up.
- **`sudo` / `doas` and a world-writable `chmod` (777, 666, `o+w`) are the owner's steps.** When refused, do not retry or work around it: give the owner step-by-step instructions for only the steps they must perform (what each changes, its risk, how to undo it), then continue with what does not need them.
- **Never set `GATE_OK` or pass `--no-verify`**: those bypasses are the owner's. The hook refuses and logs the attempt.
- Commit with `bin/commit -m '<msg>' -- <paths>` (it stages new files first), not `git add -A`. Edit tracked Markdown with the edit tool or `bin/replace`, never a script or `sed -i`: the hook refuses it.
- Never search A. Researcher's home folder outside the project, or put A. Researcher's email address in a network request. Details: [docs/discipline/guard.md](docs/discipline/guard.md).

## Reflection loop

- **Log friction the turn you notice it** (a failed or repeated step, a wrong assumption, a misleading doc): `bin/journal --add friction "<one line>"`. A correction from A. Researcher about how you work: `--add feedback … --kind correction`.

