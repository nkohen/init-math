# What leaves your machine

init-math itself runs only on your computer: the interview and the renderer are local
Python, and the project they write is plain files in a git repository with no remote. This
page lists everything that can send data elsewhere. It was written from the code; if you
find a case it does not cover, report it ([SECURITY.md](../SECURITY.md)).

## The agent program

Everything an agent reads or writes in a session goes to the company that runs it: Anthropic
for Claude Code, OpenAI for Codex, or Google for Antigravity. That is every message you type,
every file an agent opens, every command's output, and every brief sent to a reviewer or worker,
because the model runs on their servers. init-math does not change this; it adds no other
provider. If you explicitly use Antigravity `/swarm` to assign a worker or reviewer to a
third-party model available in Antigravity, that subagent's prompts go to that model's
provider. The same holds for `bin/cross-audit --run` when you switch it on (below): it sends
one review brief to a second company through that company's own command-line tool. Read your agent program's data policy and the settings of your plan, including any
training or retention choice. Do not put in a project what you may not send to that company.

## What init-math adds

| What | When | What is sent, and to whom |
|---|---|---|
| Web search and web fetch (the literature-search agent, and any agent that fetches a page or a paper) | When an agent decides to look something up. On Claude Code the project pre-approves them; on Codex, whether commands may reach the network is the `network` answer from the interview (on unless you said otherwise), written to `.codex/config.toml`; on Antigravity, network access follows your Antigravity sandbox/permission settings | The query or URL, to the search provider or the site. The text fetched comes back and is read by the model, so it also reaches the model company |
| `bin/cite-currency --online` | Only when you or an agent pass `--online` | One request per pinned source, to `export.arxiv.org` (an arXiv id) or `api.crossref.org` (a DOI), with a generic user agent. Without the flag it sends nothing |
| `bin/cross-audit --run` (headless second opinion from another provider) | Only if you set `[gates.cross_audit.run] enabled = true` in `project.toml` (off by default), or pass `--allow-cross-provider` yourself from an interactive terminal (refused when an agent runs it, since an agent's shell has no terminal). The project pre-approves `bin/cross-audit` for agents because its other modes only read and record, so `enabled` is the switch that matters | The review brief for one file: its text with verdicts and `% source:` comments stripped, its claim line, and the first lines of each local file it cites. It goes via a temporary `{brief_file}` (`agy` from Claude Code, since `agy` does not read stdin) or on standard input (`claude -p` from Antigravity) to the command you configure, and through it to that program's provider, which is a second company. `--dry-run` prints the command and the brief's size and sends nothing |
| Backup push (`.githooks/post-commit`) | Only if you set `backup_push = true` in `project.toml`; off by default | Each commit, pushed to the remote you name (default `origin`). Choose a private repository. Every attempt is logged in `.git/backup-push.log` |
| Git | Never by default | Nothing: there is no remote, and agents are told never to push. You push when you choose |
| `bin/journal --export-lessons` | Only when you run it | Nothing by itself. It writes a file (or prints) the rule record's judged fixes. By default (`--private`) it removes paths, addresses, URLs, record ids, the project's and your names and any `--redact-file` term, and refuses if any survive; with `--no-redact` (`--unredacted`) it keeps the original text, paths, ids and names as written for sharing with people you trust. You decide whether to send that file to anyone |
| Everything else in `bin/` (scans, checks, selftest, usage report) | Local | Nothing. They read and write files in the project |

The safety guard refuses a network command that would put your email address in a request
or header (`curl`, `wget` and the like), and refuses downloading into a shell. It does not
stop an agent from sending other project content in a web request; it is not a data-loss
filter.

## Usage and logs

Session records stay in the project's `logs/` and in your agent program's own folders on your
machine. `bin/usage-report` and the other log tools read them locally and send nothing.

## Installing

`setup.sh` and `setup-windows.ps1` download the agent program, and on a Mac possibly
Homebrew, Git and Python, from their official sources, and fetch init-math itself from its
GitHub repository. Their steps are printed as they run and saved to a log file in your
home folder; read the log before attaching it to a bug report, since it names your user
folder.

## If you cannot send something

Turn off network access in the agent program's own settings, delete the web entries from
`.claude/settings.json` (Claude Code), answer `network` off in the interview (Codex), or
keep Antigravity in sandboxed mode with network access disabled, and leave `backup_push`
unset and `[gates.cross_audit.run] enabled` false. Then the only thing that leaves is what the agent program itself sends to its
provider.
