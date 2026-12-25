# init-math — development guide

If you are helping someone install init-math, follow `SETUP-GUIDE.md` instead; this file is
for changing init-math itself.

This repository builds `init-math`, a skill + renderer that interviews a mathematician and
writes an AI-agent research project. Read this before changing anything.

## Layout

| Path | What |
|---|---|
| `skills/init-math/SKILL.md` | the interview procedure (the harness loads this) |
| `skills/init-math/scripts/base/` | vendored `init-project` base engine + shared templates (`git subtree` from `init-project`'s `subtree/base`; **do not edit directly**) |
| `skills/init-math/scripts/overlay.toml` | math overlay metadata (`name`, `version`, `commit_tag`, `version_trailer`, `suppress`) |
| `skills/init-math/scripts/schema.py` | math overlay hooks for `base/renderer/` (`validate_overlay`, `warnings_overlay`, `stored_overlay`, `DEFAULT_REVIEW_LIMIT`, `DEFAULT_MODULES`, `context_overlay`, `report_overlay`) |
| `skills/init-math/scripts/renderer/` | thin facade over `scripts/base/renderer/` binding `init-math`'s overlay by default |
| `skills/init-math/scripts/templates/core/` | math overlay core overrides (byte-identical shared files live in `scripts/base/templates/core/`) |
| `skills/init-math/scripts/templates/modules/NN-<id>/` | math modules and overlay overrides; format in [docs/AUTHORING-MODULES.md](docs/AUTHORING-MODULES.md) |
| `tests/` | unit, golden, leave-one-out and payload tests; `tests/behavior/` the behaviour scenarios, `tests/bench/` the reviewer bench, `tests/probe/` the live harness probe |
| `docs/` | human-readable documentation; [docs/README.md](docs/README.md) is the index |

## Rules

- **Generated projects must be independent of their origin.** Nothing emitted may name the
  practice the templates were distilled from, its tools, its people or any local path. The
  independence test enforces the obvious cases; judgment covers the rest.
- **Deterministic output.** Same answers + templates → byte-identical project. No clock
  reads, no randomness, sorted walks.
- **One-way `git subtree` rule.** Never edit `skills/init-math/scripts/base/` directly or mix base and overlay changes in one commit. Route domain-agnostic fixes and universal `tools/harvest-lessons.py` lessons upstream to `init-project`, re-split `subtree/base`, and pull with `git subtree pull --prefix=skills/init-math/scripts/base <init-project-repo> subtree/base --squash`; see [docs/ARCHITECTURE.md#upstreaming-developments-to-init-project](docs/ARCHITECTURE.md#upstreaming-developments-to-init-project).
- **Stdlib Python ≥ 3.11** for the renderer and for everything emitted.
- Run `bin/test` before every commit; keep it green.
- **Generated Claude projects run with the advisor off** (`CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1`
  in `.claude/settings.json`). Any test or probe of coordination runs that way; one that wants
  the advisor turns it back on explicitly and says so. See [docs/TESTING.md](docs/TESTING.md).
- **A reviewer change is measured.** A change to a reviewer's prompt, report form or brief
  ships with a reviewer-bench run (`tests/bench/`) before and after, reported with its minimum
  detectable effect; what the bench does not cover ships through behaviour scenarios.
- Commit locally with an explicit path list. Do not create a remote or push without the
  owner's go-ahead.
