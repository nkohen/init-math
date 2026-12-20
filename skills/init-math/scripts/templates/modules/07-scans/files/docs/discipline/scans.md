# Mechanical scans

Ten small scripts in `bin/`, each catching one kind of defect a reviewer or a reader would
otherwise spend effort on. They cost seconds and use no model. Every one has `--help` and a
`--selftest`. None of them replaces a reviewer: they remove the noise so the reviewer can
spend its attention on substance.

Run them through `bin/check-changed`: once before the first reviewer and once before committing,
not file by file before each stamp. It is described below the table.

| Script | Run it | It catches | Exit |
|---|---|---|---|
| `check-changed` | once, before the first reviewer and before committing | runs the scans below that fit each changed file, once each, and prints one report grouped by file | 1 on a problem |
| `hedge-scan` | on a draft, before the claim-auditor | strength words ("proved", "always", "for all"), headlines and summary lines first | 0 |
| `hedge-scan --diff` | on staged changes, before committing | a hedge ("heuristically", an argued label) that the change removes; a plain `hedge-scan` cannot see what was removed | 0 |
| `hedge-scan --tex` | on a `.tex` file after a polishing pass, before committing | each theorem, lemma, proposition, corollary or claim whose body differs from HEAD, or is new or gone; matched by `\label`, else by position | 0 |
| `hedge-scan --paper` | on a manuscript (`.tex`/`.md`), before a reviewer or the owner reads it, and after repairs | phrases that concede more about the paper's novelty or contribution than the facts support ("merely recovers", "is already contained in", "a minor variant of", "we claim no originality"), citations or author-year names inside the abstract, a symbol table, what only the project knows (question, conjecture or attempt ids, `work/` or `wiki/` paths, "our internal notes"), and sentences that report a review ("passed review", a verdict word) | 0 |
| `term-scan` | on a manuscript or a long reply, before it goes to the owner; in a whole-document pass | terms in none of the owner's own words, `GLOSSARY.md` or the common-word list (`bin/term-scan-words.txt`), with counts and first places | 0 (`--strict`: 1) |
| `notation-register` | on a manuscript (main text first, then appendices), once per substantial revision | a table of the symbols defined, first definition, use counts; a symbol defined twice, or differently in an appendix, or never used | 0 (`--strict`: 1) |
| `define-check` | on a document, before a reviewer or reader | invented codes (`F12`, `SB2`), made-up multi-letter names with subscripts (like `n_max` or `dim_K`), and acronyms, when neither the document nor GLOSSARY.md defines them | 0 (`--strict`: 1) |
| `math-hygiene-scan` | on a proof-bearing document, before the proof-referee | setting hygiene, notation clashes, double end-of-proof marks, uncited "classical" claims, this field's rules | 0 (`--strict`: 1) |
| `stale-status-scan` | after a fix that changed a claim, before re-dispatching a reviewer (an edit made with the file-editing tool runs it on the edited file by itself; see Hooks) | the old wording surviving elsewhere. Run `bin/stale-status-scan --phrase "<old>" <files>`; add one `--phrase` per changed wording and list the document plus every file that may repeat the claim | 0 |
| `scope-estimate-scan` | on a handoff, plan or write-up, before committing | difficulty and absence estimates ("multi-week", "from scratch", "out of scope") | 0 |
| `link-check` | before committing a document with references | relative links and conjecture or question wikilinks that point nowhere | 1 on a problem |
| `orphan-check` | before committing a new artifact | artifacts no index names | 1 on a problem |
| `backlink-check` | before committing a known result | known results whose conjecture never links back | 1 on a problem |

## Why each one exists

- **hedge-scan.** The body of a finding is usually honest; the headline over-reads it,
  because headlines are written last and read alone. A reviewer then fails the document on
  the header. Match each headline to the most hedged body claim it summarizes before the
  review. Anti-scope: a strength word in the body that its evidence supports is fine. A
  known-results entry header is not flagged (it states the source's result). A line that
  quantifies over a named list ("all six hosts") is listed under `[LIST]`: check the claim
  against each item. Words the project uses in another sense (the crypto "classical") go in
  `project.toml [scans] allow_words`, which `math-hygiene-scan` reads too.
- **hedge-scan --diff, drift.** Drift in mathematics is usually a dropped hypothesis, not a
  stronger verb. The scan also reports a removed scope qualifier ("assuming GRH", "for n
  sufficiently large", "in characteristic 0", "almost all") that no added line carries, and a
  citing line whose theorem number or arXiv version changed with no change to the known-results
  record that holds it. Restore the qualifier, or say in the commit why the scope no longer
  needs it; re-read the source before moving a citation. Anti-scope: a qualifier moved or
  reworded elsewhere in the commit is not reported.
- **hedge-scan --tex.** A polishing pass edits statements as well as prose. Run it on the
  `.tex` file after the pass and read each listed statement against its old wording; a
  changed hypothesis or bound is a change to the result, which goes through the reviewers.
  Anti-scope: a reflowed or re-commented statement is not listed.
- **hedge-scan --paper.** A reader has public sources only, and a paper's review status lives in
  the project's checkpoints, never in the paper: the scan flags project ids, project paths and
  references to internal notes, and sentences that report a review. Fix one by citing the
  published source or stating the fact, and by deleting the status sentence.
  An agent drafting a paper also tends to be deferential about prior work
  (the result "merely recovers" one, "is already contained in" another) until the paper reads as
  trivial, and to put references and symbol tables where a journal paper has none. The scan is
  literal: each phrase needs the paper's own result as its subject (our, this, the present), so
  "this extends the method of [3]" and "Theorem 2 of [3] treats the case" never match. Fix a hit
  by stating the exact relation (the problem the cited result concerns, the class of data it
  holds on, what it leaves open), not by deleting the sentence; "to our knowledge" belongs on a
  novelty claim only when a literature search backs it. Anti-scope: an honest statement that the
  result is, in fact, a minor variant of a known one stays; the point is that the text says it
  once, exactly.
- **term-scan.** A name the agent coined is obvious to it and opaque to the owner. The scan
  lists every term outside three sources: the owner's own words (verbatim feedback lines in
  `logs/feedback.jsonl`, the question and conjecture files, a paper README's Goals and Motivation),
  `GLOSSARY.md`, and the common-word list. The fix order: replace the term with the owner's word or
  plain words; otherwise gloss it in a clause at first use; only a recurring term with no plain
  equivalent gets a glossary entry. Add a known term to `project.toml` `[scans] term_ok`, or a
  word to `bin/term-scan-words.txt`. It over-reports on proper names; with no owner words recorded
  yet it says so. It is not run every turn: before a long reply or manuscript goes to the owner,
  and in a whole-document pass (the large-document dispatch message names it).
- **notation-register.** Notation drifts: a symbol redefined in an appendix, two symbols for one
  thing, a letter defined and never used. The register lists each definition with its file and
  line so the author can reduce, rename or localize. It is a working file for the notation pass
  (`--out notes/...`), never part of the paper: a paper carries no notation table. A local
  variable introduced in each proof shows as "defined twice"; that is information, not an error.
- **define-check.** A term you coined is obvious to you and opaque to everyone else, and
  that is the most common complaint a reader has about agent-written text. The script only
  sees codes and notation; invented plain words ("the lo branch", "the core") need a cold
  read by a fresh-context reader. A citation key (BR93, NRS21) is not flagged once the project
  cites it as one somewhere: `[BR93, Thm 3]`, a LaTeX cite or bibitem, or a `.bib` entry.
- **math-hygiene-scan.** The cheapest proof defects are mechanical, and a referee who
  spends its effort on them misses the load-bearing step. Field rules live in
  `project.toml` `[hygiene] rules`: a plain sentence is shown as a checklist item, and an
  entry `re:<regex> :: <message>` is applied to every line. Add a rule when the same
  field-specific slip recurs.
- **stale-status-scan.** A corrected claim usually also lives in a summary, an index row,
  a docstring. Spot edits leave contradictions, and each costs a review round. It matches
  the literal phrase only, so it misses a reworded restatement. It prints two lists: the
  hits with no correction marker nearby (places you forgot to update), and the `~~` bucket,
  the hits that sit next to a correction marker (a ~~strikethrough~~, REFUTED, SUPERSEDED
  and the like). Read the `~~` bucket too: a stale claim can survive inside the correction
  that supersedes it. It ignores case and spacing, accepts a directory (its `.md`, `.tex` and
  `.txt` files), tags each hit with the phrase that matched when you give several `--phrase`
  flags, and skips the wording you name with `--keep "<new wording>"` (the fix that widened
  the phrase). After each edit made with the file-editing tool a hook runs it for you on the edited
  file (see Hooks); run it by hand for edits made by a shell command or a script, and for the
  other files that may repeat the claim.
- **scope-estimate-scan.** "This needs weeks" or "this is not in the library" can stop
  work that would have taken an hour. Before writing such an estimate, run one search or
  one reduction attempt; if the estimate is inherited, say where it came from. The scan
  over-reports by design; dismiss a hit that is backed.
- **link-check, orphan-check, backlink-check.** The project's records are only as useful as
  they are findable. A broken link, an artifact no index names, and a one-way link from the
  literature to a conjecture all make work invisible to the next agent. Register the index
  row in the same commit as the artifact (a paper's row goes in `writeups/_index.md`).
  Text cut from a paper (`writeups/<paper-slug>/cut/`) is kept as it was: `link-check` skips
  it unless named, and `hedge-scan --diff` neither scans it nor counts a passage moved there
  as a removed hedge.

## check-changed

`bin/check-changed` takes the staged files (with nothing staged, the files modified or new in the
working tree; `--files a b` names them; `--since <rev>` takes everything changed from that
revision on). It chooses the scans by file type, runs each scan once with all its files, and prints
the findings grouped by file, then the files that came out clean and the files it did not scan. `--plan` prints
the choice and runs nothing. Of the advisories it prints the ones that matter first (headlines,
summaries and bold leads; invented codes; every hygiene and scope flag), at most 5 per scan and
file, and counts the rest by kind; `--all` prints every one. Strength words in body text and
acronyms add up to hundreds on a busy commit; read them when a reviewer or the owner asks.

- `link-check` on every `.md`; `define-check` and `hedge-scan` on `.md` and `.tex` documents
  (an `_index.md` gets only `define-check --codes-only`); `math-hygiene-scan` on `.tex` and on a
  `.md` that states a theorem or holds a proof; `scope-estimate-scan` on plans, handoffs, summaries,
  checkpoints, briefs and anything under `work/` or `writeups/`; `backlink-check` on known results;
  `orphan-check` once when a changed file sits in a store, reporting only the orphans among the
  changed files.
- Exit 1 only for a problem, the kind the scan itself fails on: a broken link, an unindexed artifact,
  a one-way known result, or a scan that crashed. `define-check`, `hedge-scan`, `math-hygiene-scan` and
  `scope-estimate-scan` print a worklist for you to judge, so they are advisory (exit 0), as in the
  table; `--strict` counts them too.
- Not in it, because each has its own moment: `term-scan` and `notation-register` (a long reply or a
  manuscript pass), `hedge-scan --paper`, `stale-status-scan` (needs the old phrase) and
  `hedge-scan --diff` (the commit gate prints it).
- It reads the working-tree text, so run it after the last edit. Run a single scan by hand only to
  look closer at one file's report.

## Hooks

Three nudges fire at `git commit` (define-check on the shared index files, orphan-check,
backlink-check). The shared index files are the `_index.md` files at the top of the wiki and of each
store (questions, conjectures, known results, experiments; whichever this project has). Every agent reads them, so an undefined
code there costs the most. A definition goes in `GLOSSARY.md`, which the scan reads for
headwords. The nudge is not the script: the script `bin/define-check` only advises (exit 0),
but the commit hook refuses once per distinct set of problems, then lets an identical
retry through. A fourth nudge fires when a reviewer is re-dispatched on a file that changed
since its last review with no stale-status-scan since the change. Each of the four refuses
once per distinct set of problems and lets an identical retry through. Bypasses: `DEFINE_CHECK_OK=1`,
`ORPHAN_CHECK_OK=1`, `BACKLINK_CHECK_OK=1`, `STALE_SCAN_OK=1`, or `HOOKS_QUIET=1` for all.

**The automatic stale scan.** After every edit made with the file-editing tool (an edit, a rewrite or a patch), a
fifth hook, `stale-scan-after-edit`, runs `stale-status-scan` on the edited `.md`, `.tex` or
`.txt` file, with no model call. Its phrases are the wording the edit removed: each removed
span of three words or more, and a shorter one (a changed number or quantifier) widened with
the unchanged words beside it to three ("supported for all n" to "supported for n < 100"
scans "for all n"); at most forty per edit. The new wording is passed as `--keep`. If an old
phrase still appears with no correction marker nearby, it lists the file, the phrase and the
line numbers: update them or confirm they are meant to stay. Otherwise it says nothing. Either
way it records the scan, so the re-dispatch nudge stays quiet for that edit. It records nothing
for an edit it could not cover in full (only common words changed, such as "a" for "the", or
more than forty phrases), and then no later automatic scan records that file until you run the
scan by hand. Not covered: edits made by a shell command or a script, and the other files that
may repeat the claim (an index row, a summary): for those run the scan by hand, as above.
Bypass: `STALE_AUTO_SCAN_OK=1` or `HOOKS_QUIET=1`.
