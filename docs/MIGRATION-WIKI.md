# Migrating `04-literature` to `init-project`'s 3-Layer Wiki

Existing `init-math` projects created before Phase 4 keep using `04-literature` (`wiki/concepts/`, `wiki/references/`) unchanged. Nothing breaks on upgrade.

If a math project opts to adopt `init-project`'s domain-agnostic `wiki/` module (`raw/`, `sources/`, `authors/`, `topics/`, `positions/`), map entries explicitly rather than renaming in place:

| Legacy `04-literature` | `init-project` `wiki/` | Notes |
|---|---|---|
| `wiki/raw/` | `wiki/raw/` | Same immutability rule; catalogue `wiki/raw/_index.md` is append-only. |
| `wiki/references/<key>.md` | `wiki/sources/<slug>.md` | Record edition/locator/extraction method and link back to `wiki/raw/`. |
| `wiki/concepts/<slug>.md` | `wiki/topics/<slug>.md` | Keep `## Contradictions / Disputed Claims` for competing results or conventions. |
| Author notes inside references | `wiki/authors/<slug>.md` | Optional per-author index linking all ingested papers. |
| Owner disagreements / commentary | `wiki/positions/<slug>.md` | Set `disagrees-with`, `target-source`, `characterized-by`, and `basis`. |

## Switching a Project

1. Do **not** delete `wiki/concepts/` or `wiki/references/` until every citation and internal link has been migrated and `bin/link-check` passes.
2. Copy (or symlink) new literature deposits under `wiki/raw/`, and append rows to `wiki/raw/_index.md`.
3. Update `overlay.toml` suppression only on a dedicated branch after verifying `bin/wiki-check` and `bin/quote-check`.
4. Leave historical `wiki/log.md` entries intact so provenance remains auditable.
