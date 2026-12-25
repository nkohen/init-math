"""idle-dispatcher-nudge: under a standing mandate, ask once when fewer than two lines run.

Event: Stop (the main session is about to end its turn).

An owner who leaves for hours with "keep everything running" comes back to find one line
done and the rest never started: the coordinator ran the work serially, or ended its turn
with nothing in flight. While a standing mandate is recorded (bin/mandate), a turn that ends
with fewer than MIN_LINES lines running is asked to name the open independent lines and
dispatch each, or to say in one line why none can run. Lines running: the background tasks
the harness reports in the Stop payload (`background_tasks`), or, when it reports none, this
session's subagents still running (hooks/_dispatch_state.py); plus the tracked runs under
runs/ that `bin/bg-run --running runs/` counts (a detached run counts by its process group).
Once per mandate per hour, so a long mandate gets a check each hour and never a loop.

Main session only. Owner switches: HOOKS_QUIET=1, IDLE_DISPATCHER_NUDGE_OFF=1.
See docs/discipline/coordination.md.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dispatch_state as ds  # noqa: E402
import _payload  # noqa: E402

HOOK = "idle-dispatcher-nudge"
MIN_LINES = 2

MESSAGE = (
    "A standing mandate is recorded (\"{words}\") and fewer than {n} lines are running "
    "({running}). Name the open independent lines and dispatch each one that does not collide "
    "with a running line on the same file, or say in one line why none can run (each waits "
    "on the owner, or on a result still running). Clear the mandate with `bin/mandate off` if "
    "it is done. Fires once per mandate per hour. See docs/discipline/coordination.md."
)


def lines_running(ev) -> tuple[int, str]:
    tasks = ev.raw.get("background_tasks")
    if isinstance(tasks, list) and tasks:
        agents, what = len(tasks), "background task(s)"
    else:
        active = {aid for aid, _ in ds.running_subagents(ev.transcript_path, root=ev.root)}
        if ev.harness == "antigravity" or ds._ag_brain_dir(ev.transcript_path) is not None:
            for d in ds.dispatches(ev.root, ev.session_id, ev.transcript_path):
                if d.get("state") in ("running", "starting") and d.get("session") == ev.session_id:
                    active.add(str(d.get("agent") or d.get("id") or ""))
        agents, what = len(active), "subagent(s)"
    runs = ds.tracked_runs(ev.root)
    return agents + runs, f"{agents} {what}, {runs} tracked run(s)"


def main(ev: _payload.Event) -> None:
    if os.environ.get("IDLE_DISPATCHER_NUDGE_OFF") == "1":
        return
    if ev.agent_type or ev.raw.get("agent_id") or ev.raw.get("stop_hook_active"):
        return
    ds.note_session(ev.root, ev.session_id)
    m = ds.mandate(ev.root)
    if not m:
        return
    n, running = lines_running(ev)
    if n >= MIN_LINES:
        return
    # At most once an hour per mandate: the time of the last nudge is kept per mandate (a key
    # on the clock hour would fire twice across an hour boundary).
    stamp = _payload.state_dir(ev.root) / "idle-dispatcher-last.json"
    mkey = f"{m.get('ts')}\n{m.get('words')}"
    try:
        last = json.loads(stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    now = time.time()
    if last.get("mandate") == mkey and now - float(last.get("at", 0)) < 3600:
        return
    stamp.write_text(json.dumps({"mandate": mkey, "at": now}), encoding="utf-8")
    _payload.stop_continue(ev, HOOK, f"{mkey}\n{int(now)}", MESSAGE.format(
        words=str(m.get("words"))[:200], n=MIN_LINES, running=running))


if __name__ == "__main__":
    _payload.run(main, HOOK)
