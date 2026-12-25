# Positions Index

Every position note carries frontmatter with:
- `disagrees-with: source-author | characterization | both | none`
- `basis:` — for `characterization`/`both`, one of `misquote | misreading | omission | scope | inference`; for `source-author`/`none`, also allows `argument | evidence | primary-text | counterexample`
- `target-source:` — repo-relative path to the source under discussion (e.g. `wiki/raw/<file>`)
- `characterized-by:` — required when `disagrees-with` is `characterization` or `both`: `agent` or a source slug in `wiki/sources/`
- `superseded_by: none | <slug>` (must resolve to an existing file in `wiki/positions/` when not `none`)
