"""guard: refuse a few destructive or gate-bypassing shell commands before they run.

Event: PreToolUse, action `shell`. Three kinds of response (docs/discipline/guard.md):

HARD BLOCK (the owner may lift it by starting the agent with GUARD_OFF=1 in its environment;
a `GUARD_OFF=1` written inside the command itself does nothing):
  - recursive rm in any spelling (-r, -R, -rf, -fr, --recursive, `find -exec rm -r`);
  - `find ... -delete`;
  - a download piped or handed to a shell (`curl x | sh`, `sh -c "$(curl x)"`, `bash <(curl x)`);
  - a force push or a delete push to a main branch (project.toml [guard] main_branches);
  - under zsh only, commands that are certain to fail there: an unquoted word starting with
    `=` after echo/printf, assignment to the read-only `status` / `pipestatus`, and an
    assignment to `path` (zsh ties it to PATH, so every later command is "not found");
  - git pathspec traps, certain to fail: `git commit -- <paths> -m <msg>` (after `--` the
    message is read as a path); a `git commit -- <path>` whose path git does not know yet
    (an untracked file must be `git add -- <path>`ed first); a `git add` of a git-ignored
    path without -f (git exits 1, so a following `&& git commit` never runs);
  - a scripted write to a git-tracked .md file: a `>` / `>>` redirect or `tee` into it, an
    in-place `sed -i` / `perl -i` on it, a `cp` / `mv` / `install` / `rsync` over it (its last
    operand, or the source's name in a target folder; a recursive copy of a folder and a
    remote rsync target are not checked), or a `python -c` / python heredoc that opens it
    for writing (switch: [guard] block_scripted_doc_writes). The refusal points at the edit
    tool and `bin/replace`;
  - the owner's email address (`git config user.email`, read at run time, never stored) in a
    command that makes a network request (curl, wget, gh, ssh, ... or any http(s):// URL),
    or in a web tool's url/query (switch: [guard] block_email_in_request).

HARD BLOCK, NEEDS THE OWNER (same GUARD_OFF lift): a step only a human should take.
  - `sudo` / `doas` anywhere in the command (after `env`, `xargs`, `timeout`, in a pipeline,
    inside `sh -c`, run by `find -exec`), except a lookup such as `command -v sudo`;
  - `chmod` that grants write permission to everyone: a numeric mode whose last digit has the
    write bit (777, 0777, 666, 1777, 772, ...) or a symbolic `o+w` / `a+w` / `o=rw` / `ugo+rwx`
    clause, recursive or not. `chmod +w` with no `who` is allowed (the umask keeps `o` out).
  The refusal tells the agent not to retry or work around it, but to write the owner
  step-by-step instructions for only the steps the owner must perform, with what each one
  changes, its risk and how to undo it, and then to carry on with whatever does not need them.

NEVER LIFTED, and logged to logs/feedback.jsonl as a bypass attempt:
  - setting GATE_OK (an owner-only override for commit checks) in the command;
  - `git ... --no-verify`, `git commit -n`, `git -c core.hooksPath=...`.
  Those bypasses belong to the owner, who runs such a command themselves.

NUDGE (once per distinct command; re-issuing proceeds; switch off in project.toml [guard]):
  - `git add -A` / `--all` / `.` (stages whatever else is lying around);
  - in-place `sed -i` / `perl -i` on .md / .tex / .txt (silent encoding damage; breaks the
    harness's record of which files it has read);
  - under zsh, an unquoted `$VAR` passed to git add / git commit / rm (zsh does not split it);
  - a recursive search (find, fd, rg, ag, tree, grep -r, ls -R, mdfind, locate) over a folder
    in or above the owner's home folder and outside the project; also the Grep/Glob tools'
    `path` (switch: [guard] nudge_home_search).

A refusal stops the whole call. When the command had several parts, the refusal names the
part it refused and says that none of the others ran, so they can be re-issued without it.

The command is parsed into simple commands (quotes, operators, heredocs, `sh -c` scripts,
`eval`, wrappers like sudo/env/xargs/timeout), so a commit message that mentions `rm -rf`
is not mistaken for one. It is a guardrail against natural spellings, not a sandbox:
deliberate obfuscation can pass. Fails open loudly on an internal error.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

HOOK = "guard"

# --- parser ------------------------------------------------------------------------------

_OPERATOR_CHARS = frozenset("\n;|&()<>")
_OPERATORS = ("&>>", "&&", "||", ";;", "|&", ">>", "<<", "<&", ">&", "&>", ">|",
              "\n", ";", "|", "&", "(", ")", "<", ">")
_REDIRECTS = frozenset({">", ">>", "<", "<<", "<&", ">&", "&>", "&>>", ">|"})
_HEREDOC_RE = re.compile(r"<<-?[ \t]*(?P<q>['\"]?)(?P<d>[A-Za-z_][A-Za-z0-9_]*)(?P=q)")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPERS = frozenset({
    "sudo", "doas", "env", "nohup", "setsid", "time", "timeout", "gtimeout", "time-limit", "nice",
    "ionice", "xargs", "command", "exec", "builtin", "stdbuf", "chroot",
    "{", "!", "if", "then", "else", "elif", "do", "while", "until",
})
_TRACKED = frozenset({"rm", "find", "git", "curl", "wget", "chmod", "sed", "perl", "tee",
                      "cp", "mv", "install", "rsync"})
_SHELLS = frozenset({"sh", "bash", "zsh", "ksh", "dash", "fish"})
_SCRIPT_RUNNERS = _SHELLS | {"source", "."}
_SUBST_RUNNERS = _SHELLS | {"eval"}
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_SUBST_FETCH_RE = re.compile(r"(?:\$\(|`)\s*=?(?:\S*/)?(?:curl|wget)\b")
_IFS_RE = re.compile(r"\$\{IFS\}|\$IFS\b")
_PIPE_INTO = frozenset({"|", "|&", "&&", ";"})
_SHELL_ON_LINE_RE = re.compile(r"\b(?:" + "|".join(sorted(_SHELLS)) + r")\b")
_MAX_DEPTH = 4


class _LexError(Exception):
    pass


def _strip_heredocs(cmd: str) -> tuple[str, list[str]]:
    """Remove heredoc bodies; return those a shell will execute (`bash <<EOF`)."""
    lines = cmd.split("\n")
    out: list[str] = []
    scripts: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        delims = [m.group("d") for m in _HEREDOC_RE.finditer(line)]
        executed = bool(delims) and _SHELL_ON_LINE_RE.search(line) is not None
        i += 1
        for delim in delims:
            start = i
            while i < len(lines) and lines[i].strip() != delim:
                i += 1
            if executed:
                scripts.append("\n".join(lines[start:i]))
            i += 1
    return "\n".join(out), scripts


def _lex(cmd: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    word: list[str] = []
    started = [False]

    def flush():
        if started[0]:
            tokens.append(("word", "".join(word)))
            word.clear()
            started[0] = False

    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c in " \t\r":
            flush()
            i += 1
        elif c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                raise _LexError("unbalanced single quote")
            word.append(cmd[i + 1:j])
            started[0] = True
            i = j + 1
        elif c == '"':
            j, buf = i + 1, []
            while j < n and cmd[j] != '"':
                if cmd[j] == "\\" and j + 1 < n and cmd[j + 1] in '\\"$`\n':
                    if cmd[j + 1] != "\n":
                        buf.append(cmd[j + 1])
                    j += 2
                else:
                    buf.append(cmd[j])
                    j += 1
            if j >= n:
                raise _LexError("unbalanced double quote")
            word.append("".join(buf))
            started[0] = True
            i = j + 1
        elif c == "\\" and i + 1 < n:
            if cmd[i + 1] != "\n":
                word.append(cmd[i + 1])
                started[0] = True
            i += 2
        elif c in _OPERATOR_CHARS:
            flush()
            for op in _OPERATORS:
                if cmd.startswith(op, i):
                    tokens.append(("op", op))
                    i += len(op)
                    break
        else:
            word.append(c)
            started[0] = True
            i += 1
    flush()
    return tokens


_WRITE_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>"})


def _simple_commands(tokens, redirs: list | None = None) -> list[tuple[list[str], str]]:
    """Group tokens into (words, terminator) simple commands. Output redirect targets
    (`> f`, `>> f`, `&> f`) are appended to `redirs` when one is given."""
    cmds: list[tuple[list[str], str]] = []
    words: list[str] = []
    redirected = [False]

    def flush(term):
        if words or redirected[0]:
            cmds.append((list(words), term))
        words.clear()
        redirected[0] = False

    i = 0
    while i < len(tokens):
        kind, val = tokens[i]
        if kind == "word":
            words.append(val)
        elif val in _REDIRECTS:
            if i + 1 < len(tokens) and tokens[i + 1][0] == "word":
                if redirs is not None and val in _WRITE_REDIRECTS:
                    redirs.append(tokens[i + 1][1])
                i += 1
            redirected[0] = True
        else:
            flush(val)
        i += 1
    flush("")
    return cmds


def _lex_commands(text: str, redirs: list | None = None):
    try:
        return _simple_commands(_lex(text), redirs)
    except _LexError:  # broken quoting: degrade, but stay command-position
        return _simple_commands(_lex(re.sub(r"['\"]", " ", text)), redirs)


def _basename(word: str) -> str:
    # zsh expands a leading `=` in command position to the command's path.
    return word.replace("\\", "/").rsplit("/", 1)[-1].lstrip("=")


def _invocations(words: list[str]) -> list[tuple[str, list[str]]]:
    """(name, args) for a simple command and any command it wraps (sudo rm, xargs rm)."""
    out: list[tuple[str, list[str]]] = []
    i = 0
    while i < len(words) and _ASSIGN_RE.match(words[i]):
        i += 1
    while i < len(words) and len(out) < 4:
        out.append((words[i], words[i + 1:]))
        if _basename(words[i]) not in _WRAPPERS:
            break
        nxt = None
        for j in range(i + 1, len(words)):
            b = _basename(words[j])
            if b in _TRACKED or b in _WRAPPERS or b in _SHELLS:
                nxt = j
                break
        if nxt is None:
            break
        i = nxt
    return out


def _inline_scripts(cmds) -> list[str]:
    out: list[str] = []
    for words, _t in cmds:
        for name, args in _invocations(words):
            b = _basename(name)
            if b == "eval":
                out.append(" ".join(args))
            elif b in _SHELLS:
                for k, a in enumerate(args[:-1]):
                    if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                        out.append(args[k + 1])
                        break
    return out


def parse(cmd: str, redirs: list | None = None) -> list[tuple[list[str], str]]:
    """Simple commands, including those in a shell-fed heredoc and in `sh -c` / eval scripts.
    Output redirect targets go to `redirs` when one is given."""
    cmds: list[tuple[list[str], str]] = []
    pending = [_IFS_RE.sub(" ", cmd)]
    for _ in range(_MAX_DEPTH):
        if not pending:
            break
        nxt: list[str] = []
        for text in pending:
            stripped, scripts = _strip_heredocs(text)
            lexed = _lex_commands(stripped, redirs)
            cmds.extend(lexed)
            nxt.extend(scripts)
            nxt.extend(_inline_scripts(lexed))
        pending = nxt
    return cmds


def raw_command(ev: _payload.Event) -> str:
    """The command as the shell will see it. Codex may send a list (argv); `sh -c SCRIPT`
    is unwrapped to SCRIPT, anything else is re-quoted with shlex.join."""
    ti = ev.raw.get("tool_input") or {}
    cmd = ti.get("command", "") if isinstance(ti, dict) else ti
    if isinstance(cmd, list):
        parts = [str(x) for x in cmd]
        if (len(parts) >= 3 and _basename(parts[0]) in _SHELLS
                and parts[1] in ("-c", "-lc", "-ic")):
            return parts[2]
        return shlex.join(parts)
    return str(cmd or "")


# --- configuration -----------------------------------------------------------------------

_DEFAULTS = {"main_branches": ["main", "master"], "nudge_git_add_all": True,
             "nudge_inplace_docs": True, "block_scripted_doc_writes": True,
             "nudge_home_search": True, "block_email_in_request": True}


def config(root: str) -> dict:
    cfg = dict(_DEFAULTS)
    try:
        import tomllib
        with open(Path(root) / "project.toml", "rb") as f:
            sect = tomllib.load(f).get("guard") or {}
        for k in cfg:
            if k in sect:
                cfg[k] = sect[k]
    except FileNotFoundError:  # no project.toml: defaults
        pass
    except Exception as e:  # broken project.toml: keep guarding with the defaults, but say so
        print(f"WARNING: [{HOOK}] cannot read [guard] from project.toml ({e}); using defaults.",
              file=sys.stderr)
    return cfg


# --- checks ------------------------------------------------------------------------------

def _is_recursive_rm(name: str, args: list[str]) -> bool:
    if _basename(name) != "rm":
        return False
    for a in args:
        if a == "--":
            break
        if a.startswith("--recursive"):
            return True
        if a.startswith("-") and not a.startswith("--") and ("r" in a or "R" in a):
            return True
    return False


def _git_parts(args: list[str]) -> tuple[list[str], str, list[str]]:
    """Split `git` args into (global options, subcommand, subcommand args)."""
    glob: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-c", "-C", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(args):
            glob += [a, args[i + 1]]
            i += 2
        elif a.startswith("-"):
            glob.append(a)
            i += 1
        else:
            return glob, a, args[i + 1:]
    return glob, "", []


def _current_branch(cwd: str) -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd or None,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _push_to_main(sub_args: list[str], mains: list[str], cwd: str) -> str | None:
    force = False
    delete = False
    positional: list[str] = []
    for a in sub_args:
        if a in ("--force", "--mirror") or a.startswith("--force-"):
            force = True
        elif a in ("-d", "--delete"):
            delete = True
        elif a.startswith("-") and not a.startswith("--"):
            if "f" in a[1:]:
                force = True
            if "d" in a[1:]:
                delete = True
        elif not a.startswith("-"):
            positional.append(a)
    refspecs = positional[1:]
    targets: list[str] = []
    for spec in refspecs:
        if spec.startswith("+"):
            force = True
            spec = spec[1:]
        if spec.startswith(":"):
            delete = True
        dst = spec.split(":", 1)[-1]
        targets.append(dst.removeprefix("refs/heads/"))
    if not refspecs and (force or delete):
        targets.append(_current_branch(cwd))
    if not (force or delete):
        return None
    hit = [t for t in targets if t in mains]
    if hit:
        what = "delete" if delete else "force push"
        return f"a {what} to the main branch `{hit[0]}`"
    return None


def hard_block(cmds, invs, cfg: dict, cwd: str) -> tuple[str, int] | None:
    for idx, name, args in invs:
        if _is_recursive_rm(name, args):
            return "recursive rm (rm -r / -R / -rf / --recursive, in any spelling)", idx
        if _basename(name) == "find":
            for k, a in enumerate(args[:-1]):
                if a in _FIND_EXEC and _is_recursive_rm(args[k + 1], args[k + 2:]):
                    return "recursive rm run by find -exec", idx
            if "-delete" in args:
                return "find ... -delete", idx
    for idx, name, _args in invs:
        if _basename(name) not in ("curl", "wget") or cmds[idx][1] not in _PIPE_INTO:
            continue
        if idx + 1 >= len(cmds):
            continue
        last = idx + 1
        if cmds[idx][1] in ("|", "|&"):  # follow the whole pipeline: curl x | base64 -d | sh
            while cmds[last][1] in ("|", "|&") and last + 1 < len(cmds):
                last += 1
        for j in range(idx + 1, last + 1):
            if any(_basename(n) in _SHELLS for n, _ in _invocations(cmds[j][0])):
                return "a download piped or chained into a shell", idx
    for idx, name, args in invs:
        if _basename(name) in _SUBST_RUNNERS and any(_SUBST_FETCH_RE.search(a) for a in args):
            return "a download handed to a shell by command substitution", idx
        if _basename(name) in ("curl", "wget") and idx > 0 and cmds[idx - 1][1] == "(":
            if any(_basename(n) in _SCRIPT_RUNNERS for n, _ in _invocations(cmds[idx - 1][0])):
                return "a download handed to a shell by process substitution", idx
    for idx, name, args in invs:
        if _basename(name) == "git":
            _g, sub, sargs = _git_parts(args)
            if sub == "push":
                hit = _push_to_main(sargs, list(cfg["main_branches"]), cwd)
                if hit:
                    return hit, idx
    return None


_PRIVILEGED = frozenset({"sudo", "doas"})
_OCTAL_RE = re.compile(r"^[0-7]{1,4}$")
_SYMBOLIC_RE = re.compile(r"^([ugoa]*)((?:[-+=][rwxXstugo]*)+)$")


def _grants_world_write(mode: str) -> bool:
    """True if a chmod MODE gives write permission to `other` (everyone)."""
    if _OCTAL_RE.match(mode):
        return bool(int(mode[-1]) & 2)
    for clause in mode.split(","):
        m = _SYMBOLIC_RE.match(clause)
        if not m:
            continue
        who, ops = m.group(1), m.group(2)
        if not who or not ("o" in who or "a" in who):
            continue  # no `who`: the umask keeps `o` out, as for `chmod +w`
        for op in re.findall(r"[-+=][rwxXstugo]*", ops):
            if op[0] in "+=" and "w" in op[1:]:
                return True
    return False


def _is_world_write_chmod(name: str, args: list[str]) -> bool:
    if _basename(name) != "chmod":
        return False
    after_dashdash = False
    for a in args:
        if not after_dashdash and a == "--":
            after_dashdash = True
            continue
        if not after_dashdash and a.startswith("-"):
            if a.startswith("--reference"):
                return False  # the mode comes from a file, not the command line
            continue  # an option, or a mode like -w that only removes permissions
        return _grants_world_write(a)  # the first operand is the mode
    return False


def _is_privileged(name: str, args: list[str]) -> bool:
    return _basename(name) in _PRIVILEGED


def _is_lookup(words: list[str]) -> bool:
    """`command -v sudo` / `command -V sudo` names sudo without running it."""
    i = 0
    while i < len(words) and _ASSIGN_RE.match(words[i]):
        i += 1
    rest = words[i:]
    return len(rest) >= 2 and _basename(rest[0]) == "command" and rest[1] in ("-v", "-V")


def owner_only(cmds, invs) -> tuple[str, int] | None:
    """A step only a human should take: privilege escalation or a world-writable chmod."""
    for idx, name, args in invs:
        found: list[tuple[str, list[str]]] = [(name, args)]
        if _basename(name) == "find":
            for k, a in enumerate(args[:-1]):
                if a in _FIND_EXEC:
                    found.extend(_invocations(args[k + 1:]))
        for n, a in found:
            if _is_privileged(n, a) and not _is_lookup(cmds[idx][0]):
                return f"`{_basename(n)}` (running a command with administrator rights)", idx
            if _is_world_write_chmod(n, a):
                return "a `chmod` that makes files writable by every user on the machine", idx
    return None


_GATE_SETTERS = frozenset({"export", "env", "declare", "typeset", "local", "readonly"})
_GATE_RE = re.compile(r"^(GATE_OK|CHECK_OVERRIDE_OK|OWNER_LEVER_OK|PROTECTED_PATHS_OK|RAW_WIKI_OK)=(.*)$")


def _gate_value_set(word: str) -> str:
    m = _GATE_RE.match(word)
    if m and m.group(2) not in ("", "0"):
        return m.group(1)
    return ""


def bypass_attempt(cmds, invs) -> str | None:
    for words, _t in cmds:
        i = 0
        while i < len(words) and _ASSIGN_RE.match(words[i]):
            var = _gate_value_set(words[i])
            if var:
                return f"sets {var}, an owner-only override for project checks"
            i += 1
    for _idx, name, args in invs:
        b = _basename(name)
        if b in _GATE_SETTERS:
            for a in args:
                var = _gate_value_set(a)
                if var:
                    return f"sets {var}, an owner-only override for project checks"
        if b == "cache" and "append" in args and ("--force" in args or "-f" in args):
            return "passes --force to `bin/cache append` (overwrites a cached value)"
        if b != "git":
            continue
        g, sub, sargs = _git_parts(args)
        if "--no-verify" in args:
            return "passes --no-verify to git (skips the repository's hooks)"
        if any(a.startswith("core.hooksPath") or a.startswith("core.hookspath")
               for k, a in enumerate(g) if k > 0 and g[k - 1] == "-c"):
            return "overrides core.hooksPath (skips the repository's hooks)"
        if sub == "config" and any(
                a.lower() == "core.hookspath" or a.lower().startswith("core.hookspath=")
                for a in sargs):
            return "configures core.hooksPath (skips the repository's hooks)"
        if sub == "commit":
            for a in sargs:
                if a == "--":
                    break
                if a.startswith("-") and not a.startswith("--"):
                    letters = a[1:]
                    # stop at a letter that takes the rest as its value (-mfoo, -Fmsg)
                    for ch in letters:
                        if ch == "n":
                            return "passes -n (no-verify) to git commit"
                        if ch in "mFCctu":
                            break
    return None


_INPLACE_RE = re.compile(r"^-[A-Za-z0-9]*i|^--in-place(?:=|$)")
_DOC_RE = re.compile(r"\.(?:md|tex|txt)$")


def nudge_reason(invs, cfg: dict) -> str | None:
    for _idx, name, args in invs:
        b = _basename(name)
        if b == "git" and cfg.get("nudge_git_add_all", True):
            _g, sub, sargs = _git_parts(args)
            if sub == "add" and any(a in ("-A", "--all", ".", ":/") for a in sargs):
                return ("`git add -A` / `--all` / `.` stages everything in the tree, including "
                        "files another session or a scratch run left behind. Stage the exact "
                        "paths and commit with an explicit pathspec: `git add -- <paths> && "
                        "git commit -m '<msg>' -- <paths>` (a new file must be added before a "
                        "pathspec commit sees it), or `bin/commit -m '<msg>' -- <paths>`.")
        if b in ("sed", "perl") and cfg.get("nudge_inplace_docs", True):
            if any(_INPLACE_RE.match(a) for a in args) and any(_DOC_RE.search(a) for a in args):
                return ("an in-place `sed -i` / `perl -i` on a .md/.tex/.txt file. These can "
                        "silently damage UTF-8 (math symbols), and an out-of-band write breaks the "
                        "harness's record of which files it has read. Use the file-editing tool, "
                        "or `bin/replace <file>` for an exact-text replacement.")
    return None


_ZSH_EQUALS = re.compile(r"(?:^|[;&|(){}]|\bdo\b|\bthen\b)\s*(?:echo|printf)\b[^;&|\n'\"]*?\s=")
_ZSH_READONLY = re.compile(r"(?:^|[;&|(){}]|\bdo\b|\bthen\b)\s*(?:status|pipestatus)=")
_ZSH_PATH = re.compile(r"(?:(?:^|[;&|(){}]|\bdo\b|\bthen\b)\s*(?:local\s+|typeset\s+)?path=|\bfor\s+path\s+in\b)")
# Listed in every zsh refusal: the traps that cost agents retries under zsh.
ZSH_PITFALLS = ("Other zsh traps: quote a separator line (`echo '-----'`, never a bare `=====`); "
                "list paths literally, since an unquoted `$VAR` is not split into words; never "
                "name a variable `path` (zsh ties it to PATH) or `status` (read-only); quote "
                "globs passed to git or find (`'*.md'`), since an unmatched glob is an error.")
_ZSH_UNSPLIT = re.compile(r"(?:^|[;&|(){}])\s*(?:git\s+(?:add|commit)|rm)\b[^;&|\n]*"
                          r"\s\$(?:\{[A-Za-z_]\w*\}|[A-Za-z_]\w*)(?=\s|$)")


def _code_only(cmd: str) -> str:
    """Blank quoted spans and heredoc bodies, so regexes see only code."""
    stripped, _ = _strip_heredocs(cmd)
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", stripped)


def zsh_block(cmd: str) -> str | None:
    code = _code_only(cmd)
    if _ZSH_EQUALS.search(code):
        return ("an unquoted word starting with `=` after echo/printf. zsh expands `=word` to the "
                "path of a command named `word`, so this fails ('not found') and aborts the whole "
                "call. Quote it, e.g. `echo '===='`.")
    if _ZSH_READONLY.search(code):
        return ("an assignment to `status` or `pipestatus`, which are read-only in zsh, so this "
                "fails. Use another name, e.g. `rc=`.")
    if _ZSH_PATH.search(code):
        return ("a variable named `path`. zsh ties `path` to PATH, so assigning it (or looping "
                "`for path in ...`) replaces the command search path and every later command "
                "fails with 'command not found'. Use another name, e.g. `f` or `p`.")
    return None


def zsh_nudge(cmd: str) -> str | None:
    if _ZSH_UNSPLIT.search(_code_only(cmd)):
        return ("an unquoted `$VAR` passed to git add / git commit / rm. zsh does NOT split an "
                "unquoted variable into words, so a list of paths arrives as one path. List the "
                "paths explicitly (or use a zsh array). " + ZSH_PITFALLS)
    return None


def _is_zsh() -> bool:
    return os.environ.get("SHELL", "").rsplit("/", 1)[-1] == "zsh"


# --- which parts ran -----------------------------------------------------------------------

def ran_note(cmds, idx) -> str:
    """For a refused command with several parts: which part was refused, and that none ran."""
    parts = [w for w, _t in cmds if w]
    if len(parts) <= 1:
        return ""
    if idx is None or idx >= len(cmds) or not cmds[idx][0]:
        return (" None of this call's commands ran (a refusal stops the whole call); "
                "re-issue the safe ones on their own.")
    shown = " ".join(cmds[idx][0])
    shown = shown if len(shown) <= 80 else shown[:77] + "..."
    return (f" The refused part is `{shown}`. None of the other {len(parts) - 1} command(s) in "
            "this call ran either (a refusal stops the whole call): re-issue them without it.")


# --- git pathspec traps ------------------------------------------------------------------

def _git_rc(cwd: str, *args: str) -> int:
    try:
        return subprocess.run(["git", *args], cwd=cwd or None, capture_output=True,
                              text=True, timeout=5).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def _moves_cwd(cmds) -> bool:
    """True when the call changes directory (beyond `cd .`), so relative paths are uncertain."""
    for w, _t in cmds:
        if not w:
            continue
        b = _basename(w[0])
        if b in ("pushd", "popd"):
            return True
        if b == "cd":
            targets = [a for a in w[1:] if a != "--"]
            if not (len(targets) == 1 and targets[0] in (".", "./")):
                return True
    return False


_ELSEWHERE = {"-C", "--git-dir", "--work-tree"}


def pathspec_trap(cmds, invs, cwd: str) -> tuple[str, int] | None:
    adds = []  # (idx, paths, forced) of every `git add` in the call
    for idx, name, args in invs:
        if _basename(name) != "git":
            continue
        g, sub, sargs = _git_parts(args)
        if sub == "add":
            forced = any(a in ("-f", "--force") or (a.startswith("-") and not a.startswith("--")
                                                    and "f" in a[1:]) for a in sargs
                         if a != "--")
            paths = [a for a in sargs if not a.startswith("-")] if "--" not in sargs else \
                sargs[sargs.index("--") + 1:]
            adds.append((idx, paths, forced))
        if sub == "commit" and "--" in sargs:
            after = sargs[sargs.index("--") + 1:]
            if any(a in ("-m", "-F", "-am", "--message", "--file") or a.startswith("--message=")
                   for a in after):
                return ("`git commit ... -- <paths> -m <msg>`: everything after `--` is read as "
                        "a path, so `-m` and the message become paths that do not exist and "
                        "the commit fails. Put the message first: "
                        "`git commit -m '<msg>' -- <paths>`, or use `bin/commit`"), idx
    if _moves_cwd(cmds) or any(_basename(n) == "git" and set(_git_parts(a)[0]) & _ELSEWHERE
                               for _i, n, a in invs):
        return None
    if _git_rc(cwd, "rev-parse", "--is-inside-work-tree") != 0:
        return None
    for idx, paths, forced in adds:
        if forced:
            continue
        ignored = [p for p in paths[:20] if _git_rc(cwd, "check-ignore", "-q", "--", p) == 0]
        if ignored:
            return (f"`git add` of `{ignored[0]}`, which .gitignore excludes. git reports it, "
                    "exits 1, and a following `&& git commit` never runs. Leave the ignored "
                    "path out (it is ignored on purpose); if it should be tracked, that is a "
                    "question for the owner"), idx
    if adds:
        return None  # the call stages its own paths first: the commit below can see them
    for idx, name, args in invs:
        if _basename(name) != "git":
            continue
        _g, sub, sargs = _git_parts(args)
        if sub != "commit" or "--" not in sargs:
            continue
        unknown = [p for p in sargs[sargs.index("--") + 1:][:20]
                   if _git_rc(cwd, "ls-files", "--error-unmatch", "--", p) == 1]
        if unknown:
            return (f"`git commit -- {unknown[0]}`: git does not know that path yet (a new, "
                    "untracked file), so a pathspec commit refuses it. Stage it first: "
                    f"`git add -- <paths> && git commit -m '<msg>' -- <paths>`, or use "
                    "`bin/commit -m '<msg>' -- <paths>`, which does both"), idx
    return None


def stamp_commit_chain(cmds, invs) -> tuple[str, int] | None:
    """Refuse `bin/gate-stamp ... ; git commit ...` (or newline / || / &): only `&&` skips
    the commit when `gate-stamp` refuses."""
    stamp_idxs = [
        idx for idx, name, args in invs
        if _basename(name) == "gate-stamp"
        or (_PY_RE.match(_basename(name))
            and any(_basename(a) == "gate-stamp" for a in args if not a.startswith("-")))
    ]
    if not stamp_idxs:
        return None
    first_stamp = min(stamp_idxs)
    for idx, name, args in invs:
        if idx <= first_stamp:
            continue
        b = _basename(name)
        is_commit = (b == "commit") or (b == "git" and _git_parts(args)[1] == "commit")
        if not is_commit:
            continue
        terms = {cmds[k][1] for k in range(first_stamp, idx)}
        if terms - {"&&"}:
            return ("`bin/gate-stamp` chained with `git commit` across an unconditional "
                    "separator (`;`, newline, `||` or `&`): if `gate-stamp` refuses, the commit "
                    "still runs. Run `bin/gate-stamp` in its own shell call and check exit 0 "
                    "before committing", idx)
    return None


# --- scripted writes to tracked Markdown ---------------------------------------------------

_PY_RE = re.compile(r"^(?:python(?:\d(?:\.\d+)?)?|pypy3?)$")
_PY_HEREDOC_LINE_RE = re.compile(r"\bpython(?:\d(?:\.\d+)?)?\b[^\n]*<<")
def _md_lit(q: int) -> str:
    """A .md path literal, bare or in Path(...); its quote is group q, its path group q+1."""
    return r"""(?:\w+\.)?(?:Path\(\s*)?(['"])([^'"\n]+\.md)\%d\s*\)?""" % q


_W_MODE = r"""\s*,\s*(?:mode\s*=\s*)?['"][^'"]*[wax+]"""
_PY_DIRECT_RE = re.compile(r"\bopen\(\s*" + _md_lit(1) + _W_MODE
                           + r"|" + _md_lit(3) + r"\.(?:write_text|write_bytes)\(")
_PY_ASSIGN_RE = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*" + _md_lit(2))


def _py_written_md(script: str) -> list[str]:
    """The .md paths a Python script opens for writing, as literals or through one variable."""
    out = [m.group(2) or m.group(4) for m in _PY_DIRECT_RE.finditer(script)]
    for m in _PY_ASSIGN_RE.finditer(script):
        var = re.escape(m.group(1))
        if re.search(r"\bopen\(\s*" + var + _W_MODE + r"|\b" + var
                     + r"\.(?:write_text|write_bytes)\(|\b" + var + r"\.open\(\s*['\"][^'\"]*[wax+]",
                     script):
            out.append(m.group(3))
    return [x for x in out if x]


def _heredoc_bodies(cmd: str) -> list[tuple[str, str]]:
    """(command line, body) of every heredoc in the call."""
    lines = cmd.split("\n")
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        for m in _HEREDOC_RE.finditer(line):
            start = i
            while i < len(lines) and lines[i].strip() != m.group("d"):
                i += 1
            out.append((line, "\n".join(lines[start:i])))
            i += 1
    return out


def _python_scripts(cmd: str, invs) -> list[str]:
    scripts = []
    for _idx, name, args in invs:
        if _PY_RE.match(_basename(name)):
            for k, a in enumerate(args[:-1]):
                if a == "-c":
                    scripts.append(args[k + 1])
                    break
    for line, body in _heredoc_bodies(cmd):
        if _PY_HEREDOC_LINE_RE.search(line):
            scripts.append(body)
    return scripts


def _tracked(path: str, cwd: str) -> bool:
    return _git_rc(cwd, "ls-files", "--error-unmatch", "--", path) == 0


_COPIERS = frozenset({"cp", "mv", "install", "rsync"})


def _copy_targets(name: str, args: list[str], cwd: str) -> list[str]:
    """The .md files a cp / mv / install / rsync call writes over: its last operand, or, when
    that (or the -t folder) is a folder, each .md source's name in it. An option's value
    (`install -m 644`) is read as an operand, which only matters if it came last. A remote
    rsync target and `install -d` are not checked."""
    ops: list[str] = []
    folder, end, no_dir = None, False, False
    i = 0
    while i < len(args):
        a = args[i]
        if end or a == "-" or not a.startswith("-"):
            ops.append(a)
        elif a == "--":
            end = True
        elif a in ("-t", "--target-directory") and i + 1 < len(args):
            folder = args[i + 1]
            i += 1
        elif a.startswith("--target-directory="):
            folder = a.split("=", 1)[1]
        elif a in ("-T", "--no-target-directory"):
            no_dir = True
        elif name == "install" and a in ("-d", "--directory"):
            return []
        i += 1
    if folder is None:
        if len(ops) < 2:
            return []
        target, ops = ops[-1], ops[:-1]
        if name == "rsync" and re.match(r"^[^/]*:", target):
            return []
        if no_dir or not (target.endswith("/") or os.path.isdir(
                os.path.join(cwd, os.path.expanduser(target)))):
            return [target] if target.endswith(".md") and not re.search(r"[*?\[]", target) else []
        folder = target
    # A glob source (`scratch/*.md`) is not followed: git would read the joined path as a
    # pattern and match every tracked .md in the folder.
    return [os.path.normpath(os.path.join(folder, os.path.basename(s)))
            for s in ops if s.endswith(".md") and not re.search(r"[*?\[]", s)]


def _cwds_by_cmd(cmds, start_cwd: str) -> tuple[dict[int, str], list[str]]:
    """Track effective cwd across `cd` segments in `cmds` (best-effort)."""
    cur = start_cwd or os.getcwd()
    by_idx: dict[int, str] = {}
    seen: list[str] = [cur]
    for idx, (words, _t) in enumerate(cmds):
        by_idx[idx] = cur
        if not words:
            continue
        b = _basename(words[0])
        if b == "cd":
            targets = [a for a in words[1:] if a != "--"]
            if targets:
                dest = targets[0]
                if "$" not in dest and dest != "-":
                    p = os.path.expanduser(dest)
                    cur = os.path.normpath(p if os.path.isabs(p) else os.path.join(cur, p))
                    if cur not in seen:
                        seen.append(cur)
        elif b == "pushd" and len(words) > 1:
            dest = words[1]
            if "$" not in dest:
                p = os.path.expanduser(dest)
                cur = os.path.normpath(p if os.path.isabs(p) else os.path.join(cur, p))
                if cur not in seen:
                    seen.append(cur)
    return by_idx, seen


def scripted_doc_write(cmd: str, cmds, invs, redirs: list[str], cfg: dict,
                       cwd: str) -> tuple[str, int | None] | None:
    if not cfg.get("block_scripted_doc_writes", True) or ".md" not in cmd:
        return None
    cwd_by_idx, all_cwds = _cwds_by_cmd(cmds, cwd)
    cands: list[tuple[str, str, int | None, list[str]]] = []  # (path, how, idx, cwds)
    for r in redirs:
        if r.endswith(".md"):
            cands.append((r, "a shell redirect into", None, all_cwds))
    for idx, name, args in invs:
        b = _basename(name)
        seg_cwds = [cwd_by_idx.get(idx, cwd)]
        if b == "tee":
            cands += [(a, "`tee` into", idx, seg_cwds) for a in args if a.endswith(".md")]
        if b in ("sed", "perl") and any(_INPLACE_RE.match(a) for a in args):
            cands += [(a, f"an in-place `{b} -i` on", idx, seg_cwds) for a in args if a.endswith(".md")]
        if b in _COPIERS:
            cands += [(a, f"`{b}` over", idx, seg_cwds) for a in _copy_targets(b, args, seg_cwds[0])]
    for script in _python_scripts(cmd, invs):
        cands += [(path, "a Python script that writes", None, all_cwds) for path in _py_written_md(script)]
    for path, how, idx, seg_cwds in cands[:20]:
        if any(_tracked(path, sc) for sc in seg_cwds):
            return (f"{how} `{path}`, a Markdown file git tracks. A write outside the edit tool "
                    "skips the harness's record of what was read and can silently damage UTF-8 "
                    f"(Unicode symbols). Use the file-editing tool, or `bin/replace {path}` for an "
                    "exact-text replacement (backslashes/braces, long or wrapped lines; see `bin/replace "
                    "--help`). A new, untracked file may be written any way"), idx
    return None


# --- the owner's privacy ---------------------------------------------------------------------

_SEARCHERS = {"find", "fd", "fdfind", "rg", "ag", "ack", "tree", "mdfind", "locate"}
_GREPS = {"grep", "egrep", "fgrep", "ugrep"}
_RECURSIVE_GREP = re.compile(r"^(?:-[A-Za-z]*[rR][A-Za-z]*|--recursive|--dereference-recursive)$")
_RECURSIVE_LS = re.compile(r"^-[A-Za-z]*R[A-Za-z]*$")
_PATTERN_FIRST = {"grep", "egrep", "fgrep", "ugrep", "rg", "ag", "ack", "fd", "fdfind"}
_NET = {"curl", "wget", "http", "https", "xh", "nc", "ncat", "telnet", "ssh", "scp", "sftp",
        "ftp", "rsync", "aria2c", "gh"}
_URL_RE = re.compile(r"https?://", re.I)


def _expand(word: str, cwd: str) -> str:
    home = str(Path.home())
    for pre in ("${HOME}", "$HOME", "~"):
        if word == pre or word.startswith(pre + "/"):
            word = home + word[len(pre):]
            break
    return os.path.normpath(os.path.join(cwd or ".", word))


def _inside(path: str, base: str) -> bool:
    base = os.path.normpath(base)
    return path == base or path.startswith(base.rstrip("/") + "/")


def _personal(path: str, root: str) -> bool:
    """A path in (or above) the owner's home folder that is not inside this project."""
    home = os.path.normpath(str(Path.home()))
    if root and _inside(path, os.path.normpath(root)):
        return False
    return _inside(path, home) or _inside(home, path)


def _search_targets(name: str, args: list[str]) -> list[str] | None:
    """The folders a recursive search command walks, or None if it is not one."""
    b = _basename(name)
    if b in _GREPS and not any(_RECURSIVE_GREP.match(a) for a in args):
        return None
    if b == "ls" and not any(_RECURSIVE_LS.match(a) for a in args):
        return None
    if b not in _SEARCHERS and b not in _GREPS and b != "ls":
        return None
    if b == "locate" or (b == "mdfind" and "-onlyin" not in args):
        return ["~"]  # an index search over the whole disk, the home folder included
    if b == "find":
        out = []
        for a in args:
            if a.startswith("-") or a in ("(", "!", "\\("):
                break
            out.append(a)
        return out or ["."]
    words = [a for a in args if not a.startswith("-")]
    if b in _PATTERN_FIRST and words and not any(a in ("-e", "-f", "--regexp", "--file")
                                                 or a.startswith(("--regexp=", "--file="))
                                                 for a in args):
        words = words[1:]
    return words or ["."]


_HOME_MSG = ("a recursive search ({what}) over `{where}`, which is in or above the owner's home "
             "folder and outside this project. The owner's personal folders are off limits to "
             "searches: read a file there only when the owner named it (a PDF they put in "
             "Downloads, say), by its exact path. If the owner did name this folder, re-issue "
             "the same {call}.")


def home_search(invs, cfg: dict, cwd: str, root: str) -> str | None:
    if not cfg.get("nudge_home_search", True):
        return None
    for _idx, name, args in invs:
        for t in _search_targets(name, args) or []:
            if _personal(_expand(t, cwd), root):
                return _HOME_MSG.format(what=f"`{_basename(name)}`", where=t, call="command")
    return None


def _owner_email(root: str) -> str:
    try:
        r = subprocess.run(["git", "config", "user.email"], cwd=root or None,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip().lower() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


_EMAIL_MSG = ("the owner's email address (git user.email) appears in {what}. Never put the "
              "owner's email address in a request, header or payload: leave it out (give a "
              "generic client name where a site asks for contact details). If the owner wants "
              "it sent, they run the command themselves.")


def email_in_request(cmd: str, invs, cfg: dict, root: str) -> tuple[str, int | None] | None:
    if not cfg.get("block_email_in_request", True) or "@" not in cmd:
        return None
    net = [idx for idx, n, _a in invs if _basename(n) in _NET]
    if not net and not _URL_RE.search(cmd):
        return None
    email = _owner_email(root)
    if email and email in cmd.lower():
        return _EMAIL_MSG.format(what="a command that makes a network request"), \
            (net[0] if net else None)
    return None


def _strings(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _strings(v)]
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    return []


def tool_check(ev: _payload.Event, cfg: dict, lifted: bool = False) -> None:
    """The privacy rules for the harness's own search and web tools (read by input field,
    not tool name): a web request (`url` / `query`) carrying the owner's email is refused; a
    `path` (or an absolute `pattern`) in the owner's home folder outside the project is
    nudged."""
    ti = ev.raw.get("tool_input")
    if not isinstance(ti, dict):
        return
    if not lifted and cfg.get("block_email_in_request", True) and ("url" in ti or "query" in ti):
        text = " ".join(_strings(ti)).lower()
        email = _owner_email(ev.root) if "@" in text else ""
        if email and email in text:
            _payload.block(f"[{HOOK}] Refused: " + _EMAIL_MSG.format(what="a web request")
                           + " See docs/discipline/guard.md.")
    if cfg.get("nudge_home_search", True):
        for i, c in enumerate([ti.get("path"), ti.get("pattern")]):
            if not isinstance(c, str) or not c:
                continue
            if i == 1 and not c.startswith(("/", "~", "$HOME")):
                continue
            if _personal(_expand(c, ev.cwd), ev.root):
                _payload.nudge_once(ev, HOOK, f"{ev.tool_name}:{c}", _HOME_MSG.format(
                    what=f"the {ev.tool_name} tool", where=c, call="call")
                    + " See docs/discipline/guard.md.")


# --- main --------------------------------------------------------------------------------

def main(ev: _payload.Event) -> None:
    if ev.action != "shell":
        if ev.action in ("other", "web"):  # the harness's own search and web tools
            tool_check(ev, config(ev.root), lifted=os.environ.get("GUARD_OFF") == "1")
        return
    cmd = raw_command(ev)
    if not cmd.strip():
        return
    redirs: list[str] = []
    cmds = parse(cmd, redirs)
    invs = [(idx, name, args) for idx, (words, _t) in enumerate(cmds)
            for name, args in _invocations(words)]

    bypass = bypass_attempt(cmds, invs)
    if bypass:
        _payload.log(ev.root, "feedback", {"kind": "bypass", "source": "agent",
                                            "text": f"guard refused: {bypass}: {cmd[:300]}"})
        _payload.block(
            f"[{HOOK}] Refused: this command {bypass}. Skipping a gate or the repository's hooks "
            "is the owner's call, not an agent's: run the command without it, or tell the owner "
            "what you need and let them run it themselves. Logged to logs/feedback.jsonl."
            + ran_note(cmds, None) + " See docs/discipline/guard.md.")

    cfg = config(ev.root)
    lifted = os.environ.get("GUARD_OFF") == "1"
    if not lifted:
        hit = hard_block(cmds, invs, cfg, ev.cwd)
        if hit:
            _payload.block(
                f"[{HOOK}] Refused: {hit[0]}. Use a narrower command (delete named files; write "
                "scratch output into a fresh timestamped directory so nothing needs cleaning up; "
                "push without force). If the owner wants this done, they can run it themselves "
                "or restart the agent with GUARD_OFF=1." + ran_note(cmds, hit[1])
                + " See docs/discipline/guard.md.")
        hit = owner_only(cmds, invs)
        if hit:
            _payload.block(
                f"[{HOOK}] Refused: {hit[0]}. That step needs the owner, not an agent. Do NOT "
                "retry it, rephrase it, or find another route to the same effect. Instead, write "
                "the owner short step-by-step instructions covering ONLY the steps they must "
                "perform themselves (the exact commands), and for each step what it changes, "
                "the risk, and how to undo it, plus anything they should check before running "
                "it. Then continue with whatever does not depend on those steps."
                + ran_note(cmds, hit[1]) + " See docs/discipline/guard.md.")
        hit = email_in_request(cmd, invs, cfg, ev.root)
        if hit:
            _payload.block(f"[{HOOK}] Refused: {hit[0]}" + ran_note(cmds, hit[1])
                           + " See docs/discipline/guard.md.")
        for check in (lambda: stamp_commit_chain(cmds, invs),
                      lambda: pathspec_trap(cmds, invs, ev.cwd),
                      lambda: scripted_doc_write(cmd, cmds, invs, redirs, cfg, ev.cwd)):
            hit = check()
            if hit:
                _payload.block(f"[{HOOK}] Refused: {hit[0]}." + ran_note(cmds, hit[1])
                               + " See docs/discipline/guard.md.")
        if _is_zsh():
            hit = zsh_block(cmd)
            if hit:
                _payload.block(f"[{HOOK}] Refused (certain to fail under zsh): {hit} "
                               + ZSH_PITFALLS + ran_note(cmds, None))

    reason = nudge_reason(invs, cfg)
    if reason is None:
        reason = home_search(invs, cfg, ev.cwd, ev.root)
    if reason is None and _is_zsh():
        reason = zsh_nudge(cmd)
    if reason:
        _payload.nudge_once(ev, HOOK, cmd, reason + " See docs/discipline/guard.md.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
