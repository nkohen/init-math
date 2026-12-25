"""Make sure a proposal queued in this chat is put to the owner before the turn ends.

Registered at Stop (the end of an agent turn). Reflection passes and retrospectives queue
the changes that need the owner's yes in logs/proposals.jsonl (`bin/journal --propose`)
and put them to the owner in one numbered message (`bin/journal --shown` records that).
This hook is the backstop for a turn that queued a proposal and did not put it to them.

It fires only when THIS chat (the payload's session_id; a subagent's row counts through
its `root_session`) queued a proposal since its previous stop, and that proposal has not
been put to the owner: once per such turn, naming only those proposals. A turn that
queued nothing never gets it, so a short side chat, an answer, or the owner deciding
proposals one by one stays quiet. Proposals pending from other chats, or put to the owner
and not yet decided, are not repeated here: they surface through `bin/journal --pending`,
the `reflect` and `retro` skills and the `getting-started` skill.

Delivery: at Stop the only way to reach the agent is to ask it to continue (exit 2 on
Claude; {"decision": "block"} on Codex), which makes it write one more message after its
answer. The message therefore asks for a short addendum and says the answer above
stands, so the reminder never stands in for the answer.

Bypass: HOOKS_QUIET=1. Never on a turn that is itself the continuation of a stop reminder.
Fails open, loudly (hooks/_payload.py). See docs/discipline/reflection-loop.md.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _payload  # noqa: E402
import tomllib  # noqa: E402  (after _payload, which re-runs an old python3)

HOOK = "proposals-nudge"


def pending(root: str) -> list[dict]:
    p = Path(root) / "logs" / "proposals.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            rows.append(rec)
    decided = {r.get("of") for r in rows if r.get("kind") == "decision"}
    out, seen = [], set()
    for r in rows:
        if r.get("kind") == "proposal" and r.get("id") not in decided and r.get("id") not in seen:
            seen.add(r.get("id"))
            out.append(r)
    return out


def owner(root: str) -> str:
    p = Path(root) / "project.toml"
    if not p.exists():
        return "the owner"
    with open(p, "rb") as f:
        return str(tomllib.load(f).get("project", {}).get("owner", "")).strip() or "the owner"


def main(ev):
    if os.environ.get("HOOKS_QUIET") == "1":
        return
    sid = ev.session_id
    if not sid:
        return  # no chat to tell this turn's proposals from another chat's
    mine = [r for r in pending(ev.root) if sid in (r.get("session"), r.get("root_session"))]
    if not mine:
        return
    # This chat's proposals already passed at one of its stops: lines "<session> <id>",
    # appended in one write per stop, so concurrent chats lose nothing.
    known_f = _payload.state_dir(ev.root) / f"{HOOK}.known"
    known = set()
    if known_f.exists():
        for line in known_f.read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == sid:
                known.add(parts[1])
    sf = Path(ev.root) / "logs" / "state" / "proposals.shown"
    shown = set(sf.read_text().split()) if sf.exists() else set()
    fresh = [r for r in mine if str(r.get("id")) not in known]
    who = owner(ev.root)  # before recording: a broken project.toml must not swallow a proposal
    if fresh:
        with open(known_f, "a") as f:
            f.write("".join(f"{sid} {r.get('id')}\n" for r in fresh))
    new = [r for r in fresh if r.get("id") not in shown]
    if not new or ev.raw.get("stop_hook_active"):
        return  # a continuation turn only records what it queued
    ids = " ".join(str(r.get("id")) for r in new)
    listing = "; ".join(f"{r.get('id')} ({r.get('source', '?')}): {r.get('text', '')}" for r in new)
    _payload.stop_continue(
        ev, HOOK, f"{sid}:{ids}",
        f"This turn queued {len(new)} workflow proposal(s) for {who}'s decision that your reply "
        f"did not put to them: {listing}. Your reply above stands as the answer: do not repeat, "
        "summarize or replace it. Add only a short follow-up with these proposals as a numbered "
        "list in plain words (what would change, what it costs, your recommendation) and ask "
        f"which to apply; then run `bin/journal --shown {ids}`. A 'continue' from {who} decides "
        "nothing; on a yes or no, run `bin/journal --decide <id> yes|no`.")


if __name__ == "__main__":
    _payload.run(main, HOOK)
