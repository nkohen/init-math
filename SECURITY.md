# Security

## What is in scope

init-math writes a project in which AI agents read files, search the web, fetch papers and
run commands on your computer. The risks that matter most come from that, so they are in
scope for reports:

- **Prompt injection through fetched content.** A paper, web page, PDF, search result or
  dataset an agent reads may contain text written to steer it (to run a command, to
  disclose a file, to record a false result, to skip a check). A way for such text to make a
  generated project do something its rules or hooks are meant to prevent is in scope, as is
  a way for the project's own scripts to treat fetched text as instructions.
- **The project's checks and hooks.** A way around the safety guard or another hook that
  its documentation says it stops, a script that runs fetched content, or a path that writes
  outside the project folder.
- **Disclosure.** Anything init-math sends off your machine that
  [WHAT-LEAVES-YOUR-MACHINE](docs/WHAT-LEAVES-YOUR-MACHINE.md) does not say.
- **Setup scripts.** `setup.sh`, `setup-windows.ps1` and the install procedure, which run
  commands on your computer.

Out of scope: weaknesses of Claude Code, Codex or the models themselves (report those to
their vendors), and a bypass by someone who already controls your account or machine.

## Known limits

The guard matches command text; it does not understand intent, and a determined bypass
(a variable holding a command name, generated code) gets past it. An agent that has read a
hostile source can still mislead you in what it writes. The reviewers do not defend against
injection. Treat a source that urges an agent to act as a source to read yourself. Run
untrusted code in a sandbox or a virtual machine, not through the agents.

## How to report

Open a private security advisory on the repository (the Security tab, "Report a
vulnerability"), or, if that is not available to you, an issue that says only that you have
a security report and how to reach you, with no details. Say which version made your project
(its first commit records it), what you did and what happened. Do not include real paper
text, credentials or files from your research. You will get an answer, not a promised time.
