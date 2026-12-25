# init-math documentation

Start with the page for what you want to do.

**Using init-math**

- [README](../README.md): what init-math is, how to install it, and how to set up a
  project.
- [MODULES.md](MODULES.md): what a generated project contains, module by module, and when
  each part is on.
- Inside a generated project, `docs/OWNER.md` is the owner's manual: the decisions only
  you make, models and cost, and how to switch a part off or on.
- [WHAT-INIT-MATH-IS-NOT.md](WHAT-INIT-MATH-IS-NOT.md), [WHAT-LEAVES-YOUR-MACHINE.md](WHAT-LEAVES-YOUR-MACHINE.md)
  and [SECURITY.md](../SECURITY.md): what to expect and not expect, what data goes where, and
  how to report a security problem. [sample-project/](sample-project/) shows 4 representative
  files from a generated project (links inside them to other project files are illustrative).
- [RELEASE-NOTES.md](RELEASE-NOTES.md): what changed in each version, what is not yet
  measured on Codex, and known limitations.

**Installing on someone else's computer**

- [SETUP-GUIDE.md](../SETUP-GUIDE.md): the procedure an agent follows to walk a person
  through installation, and to upgrade a project made with an older init-math. It is
  written for the agent, but a person can read it too.

**Changing init-math**

- [ARCHITECTURE.md](ARCHITECTURE.md): how the interview, the answers file, the `init-project`
  base + math overlay (`git subtree`), the renderer facade, and the harness adapters fit
  together, and the rules that hold for everything generated.
- [AUTHORING-MODULES.md](AUTHORING-MODULES.md): the format of a module, the template
  language, and the checks a module must pass.
- [MIGRATION-WIKI.md](MIGRATION-WIKI.md): migrating `04-literature` (`concepts/`, `references/`)
  onto `init-project`'s 3-layer `wiki/` if a project opts to adopt it.
- [TESTING.md](TESTING.md): the test suite, the behavioral scenarios, the reviewer
  bench, which measures whether a reviewer catches real errors, and the telemetry kit for a
  user's Codex session export.
- [AGENTS.md](../AGENTS.md): the rules for working in this repository (for people and for
  agents).
