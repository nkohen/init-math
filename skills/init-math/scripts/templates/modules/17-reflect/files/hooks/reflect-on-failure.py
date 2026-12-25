"""Notice failed research commands and suggest a reflection pass when one keeps failing.

Registered after every shell command (PostToolUse; on Claude Code also PostToolUseFailure,
which is how Claude Code reports a non-zero exit: its PostToolUse payload has no exit code). It
acts only on RESEARCH commands: those whose program is listed in project.toml
`[stack] research_commands`. With that list empty the hook does nothing at all.

A research command counts as failed when it exits non-zero (Claude Code: a
PostToolUseFailure event; deliberate interrupts such as Ctrl-C are ignored) or when its output
matches one of `[[stack.failure_signatures]]` even though it exited 0.

Codex has no failure event, and its PostToolUse payload for a shell command is the output
text alone (tests/payloads/codex/post-bash-in-subagent.json: `"tool_response": "---\n"`), with no
exit code. So on Codex a failure is recognised from what the payload does carry: an
`Exit code: N` line or an `exit_code` field where a payload has one, a configured failure
signature, or, for any research command, the Python traceback that a crashed Python script
prints (built-in signature `python-traceback`). A command that fails with some other plain
error text and matches no signature is invisible there: add a `[[stack.failure_signatures]]`
entry for it. Each failure is appended to logs/failures.jsonl as
{signature, command, excerpt}. The first failure of a signature is silent; the 2nd, 4th,
8th, ..., 1024th unreviewed failure of the same signature, and then every 1000th (2024th,
3024th, ...), nudges the agent to run a reflection pass at its next stopping point. "Unreviewed" = not yet marked by `bin/journal
--mark-reviewed`, so the count starts again after each pass.

The command line is parsed as a shell would split it (quotes, heredoc bodies, `;` and
newlines, `&&` / `||` chains, pipelines), so a research program named inside a quoted string
or a heredoc body does not make the line a research command. A non-zero exit is put down to
the command whose status the shell returned: the last `;` item, within it the last `&&` /
`||` member that is not a trailing `echo` / `true`, and within that the last pipeline stage
(`solver x && echo ok` is solver's failure; `solver x | grep y` is grep's). `grep -c` with a
zero count exits 1: that is an answer, not a failure, and is not logged.

Two kinds of output are not matched against the signatures:
  - a command that exited 0 and runs a text reader (grep, rg, cat, head, tail, sed, awk, jq,
    ...): the phrase in its output is probably text it read, not a crash. Known cost: an
    exit-0 research run piped into a reader can hide a signature (launch-preflight says not
    to end a run with `| tail`). Non-zero exits are unaffected.
  - expected lines: a line matching one of `[stack] expected_lines` (regexes; by default
    PARI/GP's stack-growth warnings, and a line that marks itself "(expected ...)" or
    "[expected]", as a driver does for a per-instance outcome it handled: "stack overflow
    (expected: undecided)"). A non-zero exit is still logged, under the program's name.

Bypass: HOOKS_QUIET=1. Failure policy: fails open, loudly (hooks/_payload.py).
See docs/discipline/reflection-loop.md.
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402
import tomllib  # noqa: E402  (after _payload, which re-runs an old python3)

HOOK = "reflect-on-failure"
# Interrupts the agent or the owner caused on purpose: SIGINT, SIGTERM, SIGHUP, SIGQUIT.
DELIBERATE_EXITS = {129, 130, 131, 143}
WRAPPERS = {"bash", "sh", "zsh", "nohup", "time", "timeout", "gtimeout", "time-limit", "env",
            "nice", "stdbuf", "xargs", "exec", "command"}
TRIVIAL = {"echo", "printf", "true", ":", "exit"}  # a trailing one is not the command that failed
HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][\w-]*)\1")
GREP_NAMES = {"grep", "ugrep", "egrep", "fgrep", "ug"}
# Programs that print text they read: a signature in their exit-0 output proves nothing.
TEXT_READERS = {"grep", "ugrep", "rg", "egrep", "fgrep", "cat", "head", "tail", "sed", "awk",
                "less", "more", "diff", "jq", "bat"}
# Output lines that are not failures (project.toml [stack] expected_lines replaces this list):
# PARI/GP growing its stack on a long run, and a line that marks its own outcome as expected.
EXPECTED_LINES = [r"\*\*\*\s+Warning: (?:increasing stack size|new stack size)",
                  r"(?i)[(\[]expected\b[^)\]]*[)\]]"]
# Codex gives a failed shell command no exit code (see the docstring), so a crashed Python
# research command is recognised by its traceback. Used on Codex only, and only when the
# payload has no exit code and no configured signature matched.
CODEX_SIGNATURES = [("python-traceback", re.compile(r"^Traceback \(most recent call last\):", re.M))]


def load_stack(root: str) -> tuple[list[str], list[tuple[str, re.Pattern]], list[re.Pattern]]:
    p = Path(root) / "project.toml"
    if not p.exists():
        return [], [], []
    with open(p, "rb") as f:
        stack = tomllib.load(f).get("stack", {})
    cmds = [str(c) for c in stack.get("research_commands", []) if str(c).strip()]
    sigs = [(str(s.get("label", "signature")), re.compile(s["regex"]))
            for s in stack.get("failure_signatures", []) if s.get("regex")]
    expected = stack.get("expected_lines", EXPECTED_LINES)
    return cmds, sigs, [re.compile(str(x)) for x in expected if str(x)]


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies (the lines after `<<'EOF'` up to the terminator), keeping the
    command lines themselves: a body is data for its command, not further commands."""
    out, pending = [], []
    for line in command.split("\n"):
        if pending:
            if line.strip() == pending[0]:
                pending.pop(0)
            continue
        out.append(line)
        pending = [m.group(2) for m in HEREDOC.finditer(line)]
    return "\n".join(out)


def split_shell(command: str) -> list[list[list[str]]]:
    """The command as a list of `;`/newline items, each a list of `&&`/`||` chain members,
    each a list of pipeline stages (strings). Quotes and backslashes protect operators."""
    items = [[[""]]]
    s, i, quote = strip_heredocs(command), 0, ""
    while i < len(s):
        c = s[i]
        if quote:
            items[-1][-1][-1] += c
            if c == "\\" and quote == '"' and i + 1 < len(s):
                i += 1
                items[-1][-1][-1] += s[i]
            elif c == quote:
                quote = ""
        elif c == "\\" and i + 1 < len(s):
            items[-1][-1][-1] += c + s[i + 1]
            i += 1
        elif c in "'\"":
            quote = c
            items[-1][-1][-1] += c
        elif s.startswith("&&", i) or s.startswith("||", i):
            items[-1].append([""])
            i += 1
        elif c == "|":
            items[-1][-1].append("")
        elif c in ";\n" or (c == "&" and not s.startswith(">", i + 1)
                            and not (i and s[i - 1] in "<>")):
            items.append([[""]])
        else:
            items[-1][-1][-1] += c
        i += 1
    return items


def program_of(seg: str) -> str:
    """The real program of one command, looking through env assignments and wrapper
    prefixes (nohup, timeout 60, env, ...); "" for `cd` or an empty segment."""
    toks = seg.strip().lstrip("({!").split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if re.match(r"^\w+=", t):
            i += 1
        elif t == "cd":
            return ""
        elif os.path.basename(t) in WRAPPERS:
            i += 1
            while i < len(toks) and (toks[i].startswith("-") or re.match(r"^\d+[smhd]?$", toks[i])):
                i += 1
        else:
            return t.strip("'\"")
    return ""


def programs(command: str) -> list[str]:
    """The real program of every command in the line (heredoc bodies excluded)."""
    out = []
    for item in split_shell(command):
        for chain in item:
            for stage in chain:
                p = program_of(stage)
                if p:
                    out.append(p)
    return out


def last_command(command: str) -> tuple[str, str]:
    """(program, its text) of the command whose exit status the shell returned: the last
    `;` item; within its `&&`/`||` chain the last member that is not a trailing echo/true
    (so `solver x && echo ok` is the solver); within a pipeline its last stage."""
    for item in reversed(split_shell(command)):
        chain = [m for m in item if any(program_of(st) for st in m)]
        while len(chain) > 1 and os.path.basename(program_of(chain[-1][-1])) in TRIVIAL:
            chain.pop()
        for member in reversed(chain):
            prog = program_of(member[-1])
            if prog:
                return prog, member[-1]
    return "", ""


def is_grep_count(prog: str, text: str) -> bool:
    if os.path.basename(prog) not in GREP_NAMES:
        return False
    return any(re.match(r"^-[A-Za-z]*c[A-Za-z]*$", t) or t == "--count" for t in text.split())


def is_research(command: str, research: list[str]) -> str:
    for prog in programs(command):
        for r in research:
            if prog == r or os.path.basename(prog) == os.path.basename(r):
                return os.path.basename(r)
    return ""


def output_and_exit(raw: dict) -> tuple[str, int | None]:
    """Pull the command's output text and exit code out of either harness's payload."""
    texts: list[str] = []
    code = None
    resp = raw.get("tool_response", raw.get("tool_output", raw.get("output")))
    if isinstance(resp, str) and resp.lstrip().startswith("{"):
        try:
            resp = json.loads(resp)
        except ValueError:
            pass
    for src in (resp, raw):
        if not isinstance(src, dict):
            continue
        for k in ("stdout", "stderr", "output", "text", "content", "aggregated_output",
                  "formatted_output", "error"):
            v = src.get(k)
            if isinstance(v, str) and v:
                texts.append(v)
        for k in ("exit_code", "exitCode", "returncode", "status"):
            v = src.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and code is None:
                code = v
    if isinstance(resp, str):
        texts.append(resp)
    text = "\n".join(texts)
    if code is None:
        m = re.search(r"^(?:Exit code:? (\d+)|Command exited with code (\d+)\.)", text, re.M)
        if m:
            code = int(m.group(1) or m.group(2))
    return text, code


def unreviewed_count(root: str, signature: str) -> int:
    """How many unreviewed rows of logs/failures.jsonl carry `signature`.
    Reviewed rows are listed by bin/journal in logs/state/journal-failures.reviewed,
    identified by sha256(stripped line)[:16]."""
    logf = Path(root) / "logs" / "failures.jsonl"
    if not logf.exists():
        return 0
    rev = Path(root) / "logs" / "state" / "journal-failures.reviewed"
    reviewed = set(rev.read_text().split()) if rev.exists() else set()
    n = 0
    for line in logf.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        # No de-duplication: a merge duplicate may count twice, which only advances the nudge.
        if hashlib.sha256(line.strip().encode("utf-8")).hexdigest()[:16] in reviewed:
            continue
        try:
            if json.loads(line).get("signature") == signature:
                n += 1
        except (ValueError, AttributeError):
            continue
    return n


DOUBLING_CAP = 1024  # nudge at 2, 4, 8, ..., 1024; after that every STEP_AFTER_CAP failures
STEP_AFTER_CAP = 1000


def nudge_due(n: int) -> bool:
    """True at the 2nd, 4th, 8th, ..., 1024th unreviewed failure, then the 2024th, 3024th, ..."""
    if n <= DOUBLING_CAP:
        return n >= 2 and n & (n - 1) == 0
    return (n - DOUBLING_CAP) % STEP_AFTER_CAP == 0

def main(ev):
    if os.environ.get("HOOKS_QUIET") == "1" or ev.action != "shell":
        return
    research, sigs, expected = load_stack(ev.root)
    if not research:
        return  # inert: no research commands configured
    prog = is_research(ev.command, research)
    if not prog:
        return
    text, code = output_and_exit(ev.raw)
    resp = ev.raw.get("tool_response")
    if (code in DELIBERATE_EXITS or ev.raw.get("is_interrupt") is True
            or (isinstance(resp, dict) and resp.get("interrupted") is True)):
        return
    if ev.event == "PostToolUseFailure":
        failed_exit = True
    elif ev.harness == "claude":
        # Claude Code's PostToolUse carries no exit code (a non-zero exit arrives as a separate
        # PostToolUseFailure), so here only an output signature counts; an "Exit code" string
        # in ordinary output must not be read as one.
        failed_exit = False
    else:
        failed_exit = code is not None and code != 0
    last, last_text = last_command(ev.command)
    if failed_exit and code in (1, None) and is_grep_count(last, last_text):
        return  # `grep -c` found nothing: it printed 0 and exited 1; an answer, not a failure
    # Lines that are expected outcomes (PARI's stack growth, a driver's "expected" line) are
    # never a signature's evidence.
    text = "\n".join(l for l in text.splitlines() if not any(p.search(l) for p in expected))
    reads_text = any(os.path.basename(p) in TEXT_READERS for p in programs(ev.command))
    if reads_text and not failed_exit:
        match = None  # exit 0, and the phrase may be text the command read
    else:
        match = next(((label, pat) for label, pat in sigs if pat.search(text)), None)
    if not match and not failed_exit and ev.harness == "codex" and code is None and not reads_text:
        match = next(((label, pat) for label, pat in CODEX_SIGNATURES if pat.search(text)), None)
    if not match and not failed_exit:
        return
    if match:
        signature = match[0]
        excerpt = next((l.strip() for l in text.splitlines() if match[1].search(l)), "")
        if match[1] in (p for _, p in CODEX_SIGNATURES):  # the exception line ends a traceback
            excerpt = next((l.strip() for l in reversed(text.splitlines()) if l.strip()), excerpt)
    else:
        signature = f"{os.path.basename(last) or prog}-exit-nonzero"
        excerpt = next((l.strip() for l in reversed(text.splitlines()) if l.strip()), "")
    first_line = ev.command.strip().splitlines()[0] if ev.command.strip() else ""
    # Scrub obvious inline secrets from command line before persisting.
    first_line = re.sub(r"(?i)(Bearer\s+)\S+", r"\1<redacted>", first_line)
    first_line = re.sub(
        r"(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD))=(\"[^\"]*\"|'[^']*'|[^\s;|&]+)",
        r"\1=<redacted>",
        first_line,
    )
    # `id` keeps identical failures in the same second distinct (rows are reviewed by content).
    _payload.log(ev.root, "failures", {
        "signature": signature,
        "command": first_line[:200],
        "excerpt": excerpt[:200],
        "exit_code": code,
        "source": "tool-output",
        "id": os.urandom(4).hex(),
    })
    n = unreviewed_count(ev.root, signature)
    if nudge_due(n):
        _payload.log(ev.root, "nudges", {"hook": HOOK, "key": signature})
        _payload.post_nudge(
            ev, HOOK,
            f"[{HOOK}] '{signature}' has failed {n} times since the last reflection pass "
            f"(logs/failures.jsonl). A repeated failure usually has a cause worth fixing once. "
            f"Finish the step you are on; at the next natural stopping point run the reflect "
            f"skill (or log what you already know with the friction skill). "
            f"See docs/discipline/reflection-loop.md. This is information, not a refusal: "
            f"the command already ran.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
