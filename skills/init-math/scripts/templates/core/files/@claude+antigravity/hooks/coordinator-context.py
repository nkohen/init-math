"""Give the main session the coordinator's rules (COORDINATOR.md) at its start.

Event: SessionStart (Claude Code), every source: startup, resume, clear and compact, so the
rules come back after the conversation is summarized. Registered PARTS times with
`--part 1` ... `--part N`: Claude Code keeps a hook's added context only up to about 10,000
characters and shows a 2 KB preview past that (probe 2026-10-31: a 12.6 KB file arrived as a
preview; two hooks of 9.9 and 9 KB both arrived whole). So the file is cut at `## ` headings
into parts of at most LIMIT characters, and part k prints the k-th; if the file needs more
parts than are registered, the last one says where the rest starts.

AGENTS.md holds the rules every agent follows, and every agent gets it (CLAUDE.md imports
it, and a subagent gets CLAUDE.md). The coordinator's own rules (what to dispatch, when to
commit, when to stop, what is the owner's) live in COORDINATOR.md, which no dispatched agent
needs. A SessionStart hook's added context reaches the main session only (probe 2026-10-31:
a subagent saw AGENTS.md but not this text), so this hook prints COORDINATOR.md there.

Registered once more with `--procedures`: it then prints the owner's standing procedures
(notes/procedures.md: the sections that hold at least one procedure line), so the answers and
corrections the owner has made standing are in the coordinator's context from the start
rather than read when someone remembers to. It also prints the owner's standing views
(notes/standing-views.md: its `- ` lines, the owner's dated words on scope and permission).
With neither yet it prints nothing.

Registered once more with `--dispatch` (hooks/_dispatch_state.py): the dispatcher's state,
read from records rather than from the conversation. It lists the subagents still running
(do not dispatch them again), the dispatches recorded in logs/state/dispatches-live.jsonl
that were not seen to finish (lost to a limit, an outage or a closed session: check the
output, then re-dispatch), brief files from the last six hours that no dispatch named, the
standing mandate (bin/mandate) with the instruction to keep every independent line running,
and another main session seen in this checkout in the last hour (the shared-checkout rules).
After a summary or a resume (source `compact` or `resume`) it also says that the summary is
not the record: re-read the records before acting on what it says, and it prints bin/status
(what waits on the owner, review state, the active questions, each RESUME HERE line), so
the first read is already in context.

Registered on UserPromptSubmit with `--prompt`: when the owner's message reads like a
standing mandate ("I am away until tonight", "act as a dispatcher") and none is recorded, it
says to record it with bin/mandate; when dispatches were lost since it last said so (the
session woke after a limit or an outage), it lists them, once per set.

Not a nudge: HOOKS_QUIET=1 does not silence it, since without it the coordinator would work
without its rules. If COORDINATOR.md is missing, it says so instead. Fails open, loudly
(hooks/_payload.py); AGENTS.md then tells the coordinator to read the file itself.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dispatch_state as ds  # noqa: E402
import _payload  # noqa: E402

HOOK = "coordinator-context"
FILE = "COORDINATOR.md"
PROCEDURES = "notes/procedures.md"
VIEWS = "notes/standing-views.md"
PARTS = 3      # registrations in core/module.toml; bin/selftest checks the file fits
LIMIT = 9000   # characters per part, header included, under the harness's ~10,000


def parts(text: str, limit: int = LIMIT) -> list[str]:
    """The file cut at `## ` headings into pieces of at most `limit` characters (a single
    section longer than that is cut at a line break)."""
    secs, cur = [], []
    for line in text.splitlines(keepends=True):
        if line.startswith("## ") and cur:
            secs.append("".join(cur))
            cur = []
        cur.append(line)
    if cur:
        secs.append("".join(cur))
    out, buf = [], ""
    for s in secs:
        while len(s) > limit:
            cut = s.rfind("\n", 0, limit) + 1 or limit
            if buf:
                out.append(buf)
                buf = ""
            out.append(s[:cut])
            s = s[cut:]
        if len(buf) + len(s) > limit:
            out.append(buf)
            buf = ""
        buf += s
    if buf:
        out.append(buf)
    return out


def context(root: str, k: int) -> str | None:
    try:
        text = (Path(root) / FILE).read_text(encoding="utf-8")
    except OSError:
        return (f"[{HOOK}] {FILE} is missing from {root}. It holds the coordinator's rules; tell "
                "the owner, and follow AGENTS.md meanwhile.") if k == 1 else None
    ps = parts(text, LIMIT - 200)
    if k > len(ps):
        return None
    head = (f"[{HOOK}] The coordinator's rules, from {FILE}, part {k} of {len(ps)} (you are the "
            "coordinator; no dispatched agent sees this):\n\n")
    tail = ""
    if k == PARTS and len(ps) > PARTS:
        first = ps[PARTS].splitlines()[0] if ps[PARTS].strip() else ""
        tail = (f"\n\n[{HOOK}] {FILE} continues past what a hook can show, from \"{first}\": "
                f"read it from there now.")
    return head + ps[k - 1] + tail


def procedures(root: str, limit: int = LIMIT) -> str | None:
    """The procedure sections of notes/procedures.md (a `## ` heading with at least one `- `
    line under it), with a header; None when there are none or the file is missing."""
    try:
        text = (Path(root) / PROCEDURES).read_text(encoding="utf-8")
    except OSError:
        return None
    keep, head, body = [], None, []
    for line in text.splitlines() + ["## "]:
        if line.startswith("## "):
            if head is not None and any(b.lstrip().startswith(("- ", "* ")) for b in body):
                keep.append("\n".join([head, *body]).rstrip())
            head, body = line, []
        elif head is not None:
            body.append(line)
    if not keep:
        return None
    out = (f"[{HOOK}] The owner's standing procedures, from {PROCEDURES} (take each answer they "
           "give; only the owner edits that file):\n\n" + "\n\n".join(keep))
    if len(out) > limit:
        cut = out.rfind("\n", 0, limit - 200)
        out = out[:cut] + f"\n\n[{HOOK}] {PROCEDURES} continues: read the rest of it now."
    return out


def views(root: str, limit: int = 3000) -> str | None:
    """The `- ` lines of notes/standing-views.md (not the indented format example), the newest
    ones when they do not all fit in `limit` characters."""
    try:
        text = (Path(root) / VIEWS).read_text(encoding="utf-8")
    except OSError:
        return None
    lines = [ln for ln in text.splitlines() if ln.startswith(("- ", "* "))]
    if not lines:
        return None
    head = (f"[{HOOK}] The owner's standing views, from {VIEWS} (their dated words on scope and "
            "permission; do not ask again what a line settles):\n\n")
    keep: list[str] = []
    for ln in reversed(lines):
        if len(head) + sum(len(k) + 1 for k in keep) + len(ln) > limit:
            head = head.replace("):\n\n", "; older lines are in the file):\n\n", 1)
            break
        keep.insert(0, ln)
    return head + "\n".join(keep)


def part_arg(argv: list[str]) -> int:
    for i, a in enumerate(argv):
        if a == "--part" and i + 1 < len(argv):
            return int(argv[i + 1])
    return 1


# Records a summary loses, re-read after one (the first that exists of each).
RECORDS = (
    ("wiki/conjectures/_index.md", "the conjecture ledger (open the entry, not the summary's word for its status)"),
    ("wiki/questions/_index.md", "the questions"),
    ("work/_index.md", "the work folders (each README's RESUME HERE)"),
    ("logs/needs-you.jsonl", "what waits on the owner (bin/needs-you list)"),
)
STATUS_CHARS = 4500


def registry(root: str) -> tuple:
    """The registry a module names in project.toml (a `registry = "<path>"` line), if any."""
    try:
        text = (Path(root) / "project.toml").read_text(encoding="utf-8")
    except OSError:
        return ()
    m = re.search(r'^registry\s*=\s*"([^"]+)"', text, re.M)
    return ((m.group(1), "the registry"),) if m else ()


def status_text(root: str) -> str | None:
    tool = Path(root) / "bin" / "status"
    if not tool.is_file():
        return None
    try:
        r = subprocess.run([sys.executable, str(tool), "--root", root], capture_output=True,
                           text=True, timeout=40)
    except (OSError, subprocess.SubprocessError):
        return "(bin/status did not finish in time: run it now)"
    out = r.stdout.strip()
    if len(out) > STATUS_CHARS:
        out = out[:out.rfind("\n", 0, STATUS_CHARS)] + "\n(cut here: run bin/status for the rest)"
    return out or None


def active_work_readmes(root: str) -> list[str]:
    """work/<slug>/README.md of each work folder not marked done or parked in its front matter."""
    d = Path(root) / "work"
    out = []
    for p in sorted(d.glob("*/README.md")) if d.is_dir() else []:
        if p.parent.name == "TEMPLATE":
            continue
        head = p.read_text(encoding="utf-8", errors="replace")[:400]
        m = re.search(r"^status:\s*(\S+)", head, re.M)
        if not m or m.group(1).lower() in ("active", "open", "running"):
            out.append(p.relative_to(root).as_posix())
    return out[:6]


def dispatch_context(ev, source_override: str | None = None) -> str | None:
    source = source_override or str(ev.raw.get("source") or "startup")
    agents = ds.running_subagents(ev.transcript_path, root=ev.root)
    open_ = ds.dispatches(ev.root, ev.session_id, ev.transcript_path)
    lost = [d for d in open_ if d["state"] == "lost"]
    briefs = ds.undispatched_briefs(ev.root, ev.transcript_path)
    m = ds.mandate(ev.root)
    peers = ds.peers(ev.root, ev.session_id)
    ds.note_session(ev.root, ev.session_id)
    after_summary = source in ("compact", "resume")
    if not (agents or lost or briefs or m or peers or after_summary):
        return None
    lines = [f"[{HOOK}] Dispatcher state at session start ({source}), from the records:"]
    if agents:
        lines.append(f"- Subagents still running ({len(agents)}); do not dispatch them again:")
        lines += [f"  - {aid}: {desc}" for aid, desc in agents]
    elif after_summary:
        lines.append("- No subagent of this session is running.")
    if lost:
        lines.append(f"- Dispatches not seen to finish ({len(lost)}; logs/state/{ds.LIVE}): "
                     "a limit, an outage or a closed session lost them. Check each one's "
                     "output on disk; re-dispatch what has none:")
        lines += [f"  - {ds.describe(d, ev.session_id)}" for d in lost]
    if briefs:
        lines.append("- Briefs written in the last 6 hours that no dispatch named (dispatch "
                     "each, or say why it is held):")
        lines += [f"  - {b}" for b in briefs]
    if m:
        lines.append(f"- Standing mandate (since {m.get('ts')}: \"{m.get('words')}\"): list "
                     "the open independent lines and dispatch each one that does not collide "
                     "with a running line on the same file; clear it with `bin/mandate off` "
                     "when it is withdrawn or done.")
    if peers:
        lines.append(f"- Another main session worked in this checkout {peers[0][1]} minutes "
                     "ago: two coordinators share the index and the owner. Follow "
                     "docs/discipline/coordination.md section 5 (stage exact paths, record "
                     "each owner decision where the other session reads it).")
    if after_summary:
        recs = [f"{p} ({what})" for p, what in RECORDS + registry(ev.root) if (Path(ev.root) / p).exists()]
        recs += [f"{p} (the plan and RESUME HERE of work in progress: re-read the one you "
                 "continue before you write its next brief)" for p in active_work_readmes(ev.root)]
        lines.append("- The conversation was summarized or resumed. A summary is not the "
                     "record: before acting on a status, verdict, decision or count it gives, "
                     "re-read the file that holds it"
                     + (": " + "; ".join(recs) if recs else "") + ". Review state is "
                     "`bin/gate-state <file>`, not the summary's account of it.")
        st = status_text(ev.root)
        if st:
            lines.append("\nbin/status now:\n" + st)
    text = "\n".join(lines)
    return text if len(text) <= LIMIT else text[:LIMIT - 80] + "\n(cut: run bin/status)"


_AWAY = re.compile(
    r"\b(?:i'?m|i\s+am|i'?ll\s+be|i\s+will\s+be)\s+(?:away|gone|out|offline|asleep|unavailable)\b"
    r"|\bwhile\s+i'?m\s+(?:away|gone|out|asleep|offline)\b"
    r"|\b(?:act|work)\s+as\s+(?:a\s+|the\s+)?dispatcher\b"
    r"|\bkeep\s+(?:every|each|all(?:\s+the)?)\s+(?:independent\s+)?lines?\s+(?:running|going)\b"
    r"|\b(?:overnight|for\s+the\s+next\s+\d+\s+hours)\b",
    re.I)


def prompt_context(ev) -> str | None:
    words = str(ev.raw.get("prompt") or "")
    out = []
    if _AWAY.search(words) and not ds.mandate(ev.root):
        out.append(f"[{HOOK}] This message reads like a standing mandate. If it is one, record "
                   "it now in the owner's words: bin/mandate on \"<their words>\" (it is "
                   "re-read after every summary); clear it with bin/mandate off when withdrawn "
                   "or done.")
    lost = [d for d in ds.dispatches(ev.root, ev.session_id, ev.transcript_path)
            if d["state"] == "lost"]
    if lost:
        key = "lost\n" + "\n".join(sorted(str(d.get("id")) for d in lost))
        if not _payload._seen(ev.root, HOOK + "-prompt", key):
            out.append(f"[{HOOK}] Dispatches not seen to finish (logs/state/{ds.LIVE}); check "
                       "each one's output on disk and re-dispatch what has none:\n"
                       + "\n".join(f"  - {ds.describe(d, ev.session_id)}" for d in lost))
    return "\n\n".join(out) or None


def _emit_context(ev, claude_event: str, texts: list[str]) -> None:
    if not texts:
        return
    if ev.harness == "antigravity":
        print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": t}} for t in texts]}))
        sys.exit(0)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": claude_event,
                                             "additionalContext": "\n\n".join(texts)}}))
    sys.exit(0)


def _antigravity_compacted(ev) -> list[str]:
    """Detect mid-session compaction on Antigravity via initialNumSteps dropping."""
    ag = ev.raw.get("_ag") if isinstance(ev.raw.get("_ag"), dict) else {}
    steps_val = ag.get("initialNumSteps")
    if not isinstance(steps_val, int) or not ev.session_id:
        return []
    sf = _payload.state_dir(ev.root) / "ag-coord-steps.json"
    try:
        st = json.loads(sf.read_text(encoding="utf-8"))
        if not isinstance(st, dict):
            st = {}
    except (OSError, ValueError):
        st = {}
    prev = st.get(ev.session_id)
    out: list[str] = []
    if isinstance(prev, int) and steps_val < prev:
        for k in range(1, PARTS + 1):
            part = context(ev.root, k)
            if part:
                out.append(part)
        v = views(ev.root)
        p = procedures(ev.root, LIMIT - (len(v) + 2 if v else 0))
        proc_text = "\n\n".join(t for t in (p, v) if t)
        if proc_text:
            out.append(proc_text)
        dc = dispatch_context(ev, source_override="compact")
        out.append(dc or f"[{HOOK}] Context was summarized; re-read active records before acting.")
    st[ev.session_id] = steps_val
    if len(st) > 100:
        st = dict(list(st.items())[-100:])
    try:
        sf.write_text(json.dumps(st, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass
    return out


def main(ev):
    if ev.agent_type or ev.raw.get("agent_id"):
        return  # a subagent's session: the coordinator's rules are not its own
    if "--prompt" in sys.argv:
        if ev.harness == "antigravity":
            ag = ev.raw.get("_ag") if isinstance(ev.raw.get("_ag"), dict) else {}
            texts = _antigravity_compacted(ev)
            if ag.get("invocationNum", 0) == 0:
                pc = prompt_context(ev)
                if pc:
                    texts.append(pc)
            _emit_context(ev, "UserPromptSubmit", texts)
            return
        text = prompt_context(ev)
        if text:
            _emit_context(ev, "UserPromptSubmit", [text])
        return
    if "--dispatch" in sys.argv:
        text = dispatch_context(ev)
    elif "--procedures" in sys.argv:
        v = views(ev.root)
        p = procedures(ev.root, LIMIT - (len(v) + 2 if v else 0))
        text = "\n\n".join(t for t in (p, v) if t) or None
    else:
        text = context(ev.root, part_arg(sys.argv))
    if text:
        _emit_context(ev, "SessionStart", [text])


if __name__ == "__main__":
    _payload.run(main, HOOK)
