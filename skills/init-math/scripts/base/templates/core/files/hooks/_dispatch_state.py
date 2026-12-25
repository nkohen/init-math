"""What the coordinator has running, read from records rather than from its memory.

Shared by hooks/coordinator-context.py (--dispatch at session start, --prompt on each owner
message), hooks/idle-dispatcher-nudge.py, hooks/dispatch-record.py and bin/status. Every
function returns an empty answer when it cannot read what it needs: the hooks must work
without a transcript.

- mandate(root): the owner's standing mandate, recorded by `bin/mandate on "<their words>"`.
- record(root, row) / dispatches(root, ...): the live-dispatch file LIVE, one JSON row per
  event, append-only, so two sessions writing at once lose nothing. hooks/dispatch-record.py
  writes a `sent` row when an agent is dispatched (a background one once it has started,
  with its agent id), `returned` when a foreground one returns and `finished` when a
  subagent stops. A dispatch with no `returned` or `finished` row is open: it is still
  running, or it was lost (a usage limit, an outage, a crash, a closed session).
- running_subagents(transcript_path): this session's subagents still running, from the
  harness's per-agent records next to the transcript (`subagents/agent-<id>.meta.json`, which
  gains `"finished": true` when the agent returns) written to in the last STALE_S seconds.
- tracked_runs(root): run records of `bin/bg-run --runs runs/` still going, counted by
  `bin/bg-run --running runs/` (by process group, so a detached run counts).
- undispatched_briefs(root, ...): brief files under work/*/scratch/ written in the last
  BRIEF_WINDOW_S seconds that no dispatch named.
- note_session(root, session) / peers(root, session): main sessions seen in this checkout,
  so a second coordinator working in the same folder is noticed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402

LIVE = "dispatches-live.jsonl"     # in logs/state/ (git-ignored: session state, not history)
MANDATE = "standing-mandate.json"
SESSIONS = "main-sessions.json"
STALE_S = 3600                     # a subagent silent this long is treated as lost
BRIEF_WINDOW_S = 6 * 3600
KEEP_S = 3 * 86400                 # dispatch rows older than this are not shown
PEER_S = 3600                      # another main session active this recently is a peer
STARTING_S = 600                   # a dispatch this young with no record yet is starting
TAIL_BYTES = 1_000_000
HEAD_BYTES = 40_000                # a subagent's prompt is at the start of its transcript


def _state(root: str) -> Path:
    return Path(root) / "logs" / "state"


def mandate(root: str) -> dict | None:
    try:
        m = json.loads((_state(root) / MANDATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return m if isinstance(m, dict) and str(m.get("words") or "").strip() else None


# --- the live-dispatch file ----------------------------------------------------

def record(root: str, row: dict) -> None:
    try:
        d = _payload.state_dir(root)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "epoch": time.time(), **row}
        with open(d / LIVE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    except OSError:
        pass


def _rows(root: str) -> list[dict]:
    p = _state(root) / LIVE
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def _subagent_dir(transcript_path: str | None) -> Path | None:
    if not transcript_path:
        return None
    d = Path(transcript_path).with_suffix("") / "subagents"
    return d if d.is_dir() else None


def _ag_brain_dir(transcript_path: str | None) -> Path | None:
    """`<appDataDir>/brain` when `transcript_path` is an Antigravity conversation transcript."""
    if not transcript_path:
        return None
    p = Path(transcript_path)
    if (p.parent.name == "logs" and p.parent.parent.name == ".system_generated"
            and len(p.parents) > 3 and p.parents[3].is_dir()):
        return p.parents[3]
    return None


def _ag_running(root: str | None, transcript_path: str | None, now: float) -> list[tuple[str, str]]:
    """Open Antigravity dispatches whose sibling brain/<aid>/ transcript was updated recently."""
    if not root:
        return []
    brain = _ag_brain_dir(transcript_path)
    if brain is None:
        return []
    rows = _rows(root)
    done_ids = {r.get("id") for r in rows if r.get("ev") == "returned"}
    finished = {r.get("agent") for r in rows if r.get("ev") == "finished" and r.get("agent")}
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for r in rows:
        if r.get("ev") != "sent" or r.get("id") in done_ids:
            continue
        aid = str(r.get("agent") or "")
        if not aid or aid in finished or aid in seen:
            continue
        if now - float(r.get("epoch") or 0) > KEEP_S:
            continue
        logs = brain / aid / ".system_generated" / "logs"
        mtimes = []
        for name in ("transcript_full.jsonl", "transcript.jsonl"):
            try:
                mtimes.append((logs / name).stat().st_mtime)
            except OSError:
                pass
        if mtimes and now - max(mtimes) <= STALE_S:
            seen.add(aid)
            out.append((aid, str(r.get("desc") or r.get("type") or "")))
    return out


def _metas(transcript_path: str | None) -> dict:
    """{agent id: (meta dict, transcript mtime or 0)} for this session's subagents."""
    d = _subagent_dir(transcript_path)
    out: dict = {}
    if d is None:
        return out
    for meta in sorted(d.glob("agent-*.meta.json")):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(m, dict):
            continue
        aid = meta.name[len("agent-"):-len(".meta.json")]
        try:
            mtime = (d / f"agent-{aid}.jsonl").stat().st_mtime
        except OSError:
            mtime = 0.0
        out[aid] = (m, mtime)
    return out


def running_subagents(transcript_path: str | None, now: float | None = None,
                      root: str | None = None) -> list[tuple[str, str]]:
    """[(agent id, description)] of this session's subagents still running."""
    now = time.time() if now is None else now
    out = []
    seen: set[str] = set()
    for aid, (m, mtime) in sorted(_metas(transcript_path).items()):
        if m.get("finished") or not mtime or now - mtime > STALE_S:
            continue
        seen.add(aid)
        out.append((aid, str(m.get("description") or m.get("agentType") or "")))
    for aid, desc in _ag_running(root, transcript_path, now):
        if aid not in seen:
            seen.add(aid)
            out.append((aid, desc))
    return out


def dispatches(root: str, session: str = "", transcript_path: str | None = None,
               now: float | None = None) -> list[dict]:
    """The open dispatches, oldest first: each the `sent` row plus `state`, one of
    `running` (its agent is running), `starting` (this session, under STARTING_S old, no
    agent record yet) and `lost` (no sign of it running: check its output, then re-dispatch).
    A dispatch whose session is `session` and that has no agent record is matched to this
    session's subagents by its description."""
    now = time.time() if now is None else now
    rows = _rows(root)
    done_ids = {r.get("id") for r in rows if r.get("ev") == "returned"}
    finished = {r.get("agent") for r in rows if r.get("ev") == "finished" and r.get("agent")}
    agent_of = {r.get("id"): r.get("agent") for r in rows if r.get("ev") == "sent" and r.get("agent")}
    sent = [r for r in rows if r.get("ev") == "sent"]
    # A foreground dispatch with no `returned` row was refused by another hook (or cut off
    # with its session). In this session it cannot still be running (the coordinator waits
    # for a foreground agent); in an earlier one, a later dispatch with the same description
    # is the re-issue of a refused call.
    later = {}
    for i, r in enumerate(sent):
        later.setdefault((r.get("session"), r.get("desc")), []).append(i)
    metas = _metas(transcript_path)
    running = dict(running_subagents(transcript_path, now, root=root))
    by_desc = {str(m.get("description")): aid for aid, (m, _) in sorted(metas.items(), key=lambda kv: kv[1][1])
               if m.get("description")}
    out, seen = [], set()
    for i, r in enumerate(sent):
        if r.get("id") in seen or r.get("id") in done_ids:
            continue
        seen.add(r.get("id"))
        if not r.get("bg") and (r.get("session") == session
                                or max(later.get((r.get("session"), r.get("desc")), [i])) > i):
            continue
        if now - float(r.get("epoch") or 0) > KEEP_S:
            continue
        aid = agent_of.get(r.get("id")) or (by_desc.get(r.get("desc")) if r.get("session") == session else "")
        if aid and (aid in finished or (aid in metas and metas[aid][0].get("finished"))):
            continue
        if aid and aid in running:
            state = "running"
        elif r.get("session") == session and now - float(r.get("epoch") or 0) < STARTING_S:
            state = "starting"
        else:
            state = "lost"
        out.append(dict(r, state=state, agent=aid or ""))
    return out


def describe(d: dict, session: str = "") -> str:
    who = "this session" if d.get("session") == session else "an earlier session"
    brief = f"; brief {', '.join(d['briefs'])}" if d.get("briefs") else ""
    kind = f" ({d['type']})" if d.get("type") else ""
    return f"{d.get('ts', '?')} {d.get('desc') or '(no description)'}{kind}, sent by {who}{brief}"


# --- other running lines -------------------------------------------------------

def tracked_runs(root: str) -> int:
    """Runs recorded under runs/ that `bin/bg-run --running` counts as still going."""
    r = Path(root)
    tool, runs = r / "bin" / "bg-run", r / "runs"
    if not (tool.is_file() and runs.is_dir()):
        return 0
    try:
        p = subprocess.run([sys.executable, str(tool), "--running", str(runs)],
                           capture_output=True, text=True, timeout=30)
        last = (p.stdout.strip().splitlines() or ["0"])[-1].split()
        return int(last[0]) if last and last[0].isdigit() else 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


def _subagent_prompts(transcript_path: str | None) -> str:
    d = _subagent_dir(transcript_path)
    if d is None:
        return ""
    chunks = []
    for log in sorted(d.glob("agent-*.jsonl")):
        try:
            with open(log, "rb") as f:
                chunks.append(f.read(HEAD_BYTES).decode("utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(chunks)


def undispatched_briefs(root: str, transcript_path: str | None = None,
                        now: float | None = None) -> list[str]:
    """Recent brief files under work/*/scratch/ that no dispatch names (project-relative)."""
    now = time.time() if now is None else now
    r = Path(root)
    recent = []
    for b in sorted(r.glob("work/*/scratch/**/*.md")):
        if not (_payload._BRIEF_STEM.search(b.stem) or "briefs" in b.parts):
            continue
        try:
            if now - b.stat().st_mtime <= BRIEF_WINDOW_S:
                recent.append(b)
        except OSError:
            continue
    if not recent:
        return []
    named = set()
    for row in _rows(root):
        for x in (row.get("briefs") or []) + (row.get("mentions") or []):
            named.add(Path(str(x)).name)
    prompts = _subagent_prompts(transcript_path)
    return [str(b.relative_to(r)) for b in recent if b.name not in named and b.name not in prompts]


# --- main sessions in this checkout -------------------------------------------

def note_session(root: str, session: str) -> None:
    if not session:
        return
    f = _state(root) / SESSIONS
    try:
        try:
            seen = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        if not isinstance(seen, dict):
            seen = {}
        now = time.time()
        seen = {k: v for k, v in seen.items() if isinstance(v, (int, float)) and now - v < KEEP_S}
        seen[session] = now
        _payload.state_dir(root)
        f.write_text(json.dumps(seen, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass


def peers(root: str, session: str, now: float | None = None) -> list[tuple[str, int]]:
    """[(session id, minutes since it was last seen)] of other main sessions seen within PEER_S."""
    now = time.time() if now is None else now
    try:
        seen = json.loads((_state(root) / SESSIONS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(seen, dict):
        return []
    return sorted((k, int((now - v) // 60)) for k, v in seen.items()
                  if k != session and isinstance(v, (int, float)) and 0 <= now - v < PEER_S)
