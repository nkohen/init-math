#!/usr/bin/env python3
"""Spend ledger: what each agent role spends, in tokens, priced only when asked.

    python3 tools/spend.py extract DIR [DIR ...] --label NAME --out LEDGER.jsonl
    python3 tools/spend.py report LEDGER [LEDGER ...] [--by agent,model] [--prices FILE]
                                  [--set MODEL.FIELD=VALUE ...] [--since YYYY-MM-DD]
                                  [--unit usd|quota|both]
    python3 tools/spend.py whatif LEDGER [LEDGER ...] --move AGENT=MODEL [...] [--prices FILE]
                                  [--set ...] [--ratio-sweep] [--unit usd|quota|both]
    python3 tools/spend.py bench RESULTS.jsonl [...] --base REVIEWER:ARM [--prices FILE] [--set ...]

`extract` reads Claude Code session logs (a `~/.claude/projects/<dir>` folder: the main
sessions' `*.jsonl` and each `<session>/subagents/agent-*.jsonl` with its `.meta.json`) and
writes one row per billed model call. A row holds token counts by class and never a price:
prices change, the counts do not, so any price question is answered later by `report` or
`whatif` with a price table (`tools/prices.toml`, or `--set` to try a hypothetical one).

Row fields: source, session, agent_id, agent ("main", the subagent's agentType, or
"subagent?" when no meta file names it), depth, model, kind ("message", or "advisor" for an
advisor call billed inside the caller's request), caller_model, speed, input, cache_write_5m,
cache_write_1h, cache_read, output, web_search, web_fetch, ts, request, version, low_output
(a subagent row from a version in LOW_OUTPUT: its output count is too low; reports say how
much spend such rows carry).

A streamed reply is logged as several lines with the same request id; the last one is kept.
An advisor call's tokens are not in the caller's top-level usage, only in
`usage.iterations`, so it becomes its own row.

`bench RESULTS.jsonl ... --base REVIEWER:ARM` reads the bench's per-run token counts
(tests/bench/bench.py) and prints each arm's cost per run and, per model, the price scale at
which the arm stops (or starts) beating the base arm: the answer to "if prices changed, when
would this pay?" for any one model's prices moving; `--set` answers any other scenario.

`whatif --move AGENT=MODEL` reprices that agent's calls at another model's prices with the
token counts unchanged. That is the "same tokens" assumption: a cheaper model that needs more
turns or longer replies costs more than it says. The bench measures the real counts;
`--ratio-sweep` prints the price ratio at which a move stops paying.
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRICES = ROOT / "tools/prices.toml"
CLASSES = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")
# Claude Code versions whose subagent logs keep the usage of the stream's first event, so
# their output counts run about 5x low (found 2026-11-07 against cost-state and reply length).
# Main-session rows of the same versions are sound.
LOW_OUTPUT = {"2.1.286", "2.1.292"}


def _meta(jsonl: Path) -> dict:
    m = jsonl.with_suffix(".meta.json")
    try:
        return json.loads(m.read_text(encoding="utf-8")) if m.exists() else {}
    except json.JSONDecodeError:
        return {}


def _tokens(u: dict) -> dict:
    cc = u.get("cache_creation") or {}
    w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    total_w = u.get("cache_creation_input_tokens") or 0
    # Writes the TTL split leaves out (older logs have no split at all) count as 5-minute
    # writes, as the harness's own cost-state records count them.
    w5 = (w5 or 0) + max(0, total_w - (w5 or 0) - (w1 or 0))
    return {"input": u.get("input_tokens") or 0, "cache_write_5m": w5 or 0,
            "cache_write_1h": w1 or 0, "cache_read": u.get("cache_read_input_tokens") or 0,
            "output": u.get("output_tokens") or 0}


def rows_from_file(f: Path, source: str) -> list[dict]:
    sub = f.parent.name == "subagents"
    meta = _meta(f) if sub else {}
    session = f.parent.parent.name if sub else f.stem
    last: dict[str, dict] = {}
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        if o.get("type") != "assistant":
            continue
        m = o.get("message") or {}
        if not m.get("usage") or m.get("model") in (None, "<synthetic>"):
            continue
        rid = o.get("requestId") or m.get("id") or f"{f.name}:{len(last)}"
        last[rid] = o
    out = []
    for rid, o in last.items():
        m, u = o["message"], o["message"]["usage"]
        if sub:
            agent = meta.get("agentType") or "subagent?"
        else:
            agent = "sidechain?" if o.get("isSidechain") else "main"
        base = {"source": source, "session": session, "agent_id": o.get("agentId") or "",
                "agent": agent, "depth": meta.get("spawnDepth", 1 if sub else 0),
                "caller_model": m["model"], "speed": u.get("speed") or "standard",
                "ts": (o.get("timestamp") or "")[:19], "request": rid, "version": o.get("version") or "",
                "low_output": sub and o.get("version") in LOW_OUTPUT,
                "web_search": (u.get("server_tool_use") or {}).get("web_search_requests") or 0,
                "web_fetch": (u.get("server_tool_use") or {}).get("web_fetch_requests") or 0}
        out.append(base | {"model": m["model"], "kind": "message"} | _tokens(u))
        for it in u.get("iterations") or []:
            if it.get("type") == "advisor_message":
                out.append(base | {"model": it.get("model") or "advisor?", "kind": "advisor",
                                   "web_search": 0, "web_fetch": 0} | _tokens(it))
    return out


def extract(dirs: list[Path], source: str) -> list[dict]:
    # A folder reached twice (one config root symlinked to another) is read once, and a request
    # logged in two session files (a resumed session copies earlier turns) counts once: both
    # doubled every row of the 2026-11-12 coordinator scout before this check.
    rows, folders, seen = [], set(), set()
    for d in dirs:
        if d.resolve() in folders:
            continue
        folders.add(d.resolve())
        for f in sorted(d.glob("*.jsonl")) + sorted(d.glob("*/subagents/*.jsonl")):
            for r in rows_from_file(f, source):
                key = (r["request"], r["kind"], r["model"])
                if key not in seen:
                    seen.add(key)
                    rows.append(r)
    rows.sort(key=lambda r: (r["ts"], r["request"], r["kind"]))
    return rows


def load_prices(path: Path, sets: list[str]) -> dict:
    p = tomllib.loads(path.read_text(encoding="utf-8"))
    for s in sets:
        key, val = s.split("=", 1)
        if key.startswith("quota."):
            _, harness, rest = key.split(".", 2)
            model, field = rest.rsplit(".", 1)
            entry = p.setdefault("quota", {}).setdefault(harness, {}).setdefault(model, {})
            entry[field] = float(val) if field == "pct_per_usd" else val
        else:
            model, field = key.rsplit(".", 1)
            p["models"].setdefault(model, {})[field] = float(val)
    return p


def quota_entry(model: str, prices: dict, harness: str | None = None) -> dict | None:
    """Look up `[quota.<harness>.<model>]` in `prices`, or None if absent."""
    quota = prices.get("quota") or {}
    if harness and isinstance(quota.get(harness), dict) and model in quota[harness]:
        return quota[harness][model]
    order = ["claude"] + [h for h in sorted(quota) if h != "claude"] if model.startswith("claude") else sorted(quota)
    for h in order:
        tbl = quota.get(h)
        if isinstance(tbl, dict) and model in tbl:
            return tbl[model]
    return None


def quota_of(row: dict, prices: dict, model: str | None = None) -> tuple[float | None, str, str]:
    """Return `(quota_pct, bucket, status)` for one row; unmeasured models yield `(None, bucket, 'unmeasured')`."""
    m = model or row["model"]
    qe = quota_entry(m, prices, row.get("harness"))
    if qe is None or qe.get("status") != "measured" or not qe.get("pct_per_usd"):
        bucket = (qe or {}).get("bucket") or "unmeasured"
        return None, bucket, "unmeasured"
    usd = sum(price_of(row, prices, m).values())
    return usd * float(qe["pct_per_usd"]), qe.get("bucket") or "main", "measured"


def price_of(row: dict, prices: dict, model: str | None = None) -> dict:
    """USD by token class for one row, at `model`'s prices (default: the row's own)."""
    model = model or row["model"]
    mp = prices["models"].get(model)
    if mp is None:
        raise KeyError(f"no price for {model}; add it to the price table or --set it")
    fast = row["speed"] == "fast" and "fast_multiplier" in mp
    k = mp.get("fast_multiplier", 1.0) if fast else 1.0
    w5 = mp.get("cache_write_5m", mp["input"] * prices["cache_write_5m_multiplier"])
    w1 = mp.get("cache_write_1h", mp["input"] * prices["cache_write_1h_multiplier"])
    rate = {"input": mp["input"] * k, "cache_write_5m": w5 * k, "cache_write_1h": w1 * k,
            "cache_read": mp["cache_read"] * k, "output": mp["output"] * k}
    return {c: row[c] * rate[c] / 1e6 for c in CLASSES}


def read_ledgers(paths: list[Path], since: str | None) -> list[dict]:
    rows = [json.loads(l) for p in paths for l in p.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if not since or r["ts"] >= since]


def table(head: list[str], body: list[list]) -> str:
    cells = [head] + [[f"{c:,.2f}" if isinstance(c, float) else f"{c:,}" if isinstance(c, int) else str(c)
                       for c in r] for r in body]
    w = [max(len(r[i]) for r in cells) for i in range(len(head))]
    fmt = lambda r: "  ".join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(r))
    return "\n".join([fmt(cells[0]), fmt(["-" * x for x in w])] + [fmt(r) for r in cells[1:]])


def report(rows: list[dict], by: list[str], prices: dict, unit: str = "usd") -> str:
    if unit == "usd":
        agg: dict[tuple, dict] = defaultdict(lambda: defaultdict(float))
        for r in rows:
            key = tuple(r[b] for b in by)
            a = agg[key]
            a["calls"] += 1
            for c, usd in price_of(r, prices).items():
                a[c] += r[c]
                a["usd_" + c] += usd
        total = sum(sum(a["usd_" + c] for c in CLASSES) for a in agg.values()) or 1.0
        body = []
        for key, a in sorted(agg.items(), key=lambda kv: -sum(kv[1]["usd_" + c] for c in CLASSES)):
            usd = sum(a["usd_" + c] for c in CLASSES)
            body.append([" / ".join(map(str, key)), int(a["calls"]), usd, f"{100 * usd / total:.1f}%",
                         f"{100 * a['usd_cache_read'] / (usd or 1):.0f}%",
                         f"{100 * a['usd_output'] / (usd or 1):.0f}%",
                         round(a["cache_read"] / 1e6, 1), round(a["output"] / 1e6, 2)])
        head = [" / ".join(by), "calls", "usd", "share", "usd:read", "usd:out", "Mtok read", "Mtok out"]
        low = sum(sum(price_of(r, prices).values()) for r in rows if r.get("low_output"))
        note = (f"\n{low:,.2f} USD of it from subagent rows whose output is undercounted (LOW_OUTPUT): "
                "those agents cost more than shown" if low else "")
        return (table(head, body) + f"\n\ntotal {total:,.2f} USD at {prices.get('as_of', '?')} prices"
                + " (calls = API requests)" + note)

    agg_q: dict[tuple, dict] = {}
    buckets: dict[str, float] = defaultdict(float)
    unmeasured: set[str] = set()
    unpriced: set[str] = set()
    low = 0.0
    for r in rows:
        key = tuple(r[b] for b in by)
        a = agg_q.setdefault(key, {"calls": 0, "usd": 0.0, "quota": 0.0, "measured": 0,
                                   "buckets": set(), "cache_read": 0.0, "output": 0.0})
        a["calls"] += 1
        a["cache_read"] += r["cache_read"]
        a["output"] += r["output"]
        if unit == "both":
            if r["model"] in prices.get("models", {}):
                u = sum(price_of(r, prices).values())
                a["usd"] += u
                if r.get("low_output"):
                    low += u
            else:
                unpriced.add(r["model"])
        q_pct, bucket, status = quota_of(r, prices)
        if status == "measured" and q_pct is not None:
            a["quota"] += q_pct
            a["measured"] += 1
            a["buckets"].add(bucket)
            buckets[bucket] += q_pct
        else:
            unmeasured.add(r["model"])
    total_usd = sum(a["usd"] for a in agg_q.values()) or 1.0
    total_q = sum(buckets.values())
    q_denom = total_q or 1.0
    sort_key = (lambda kv: (-kv[1]["usd"], -kv[1]["quota"], kv[0])) if unit == "both" else (lambda kv: (-kv[1]["quota"], kv[0]))
    body = []
    for key, a in sorted(agg_q.items(), key=sort_key):
        b_label = ",".join(sorted(a["buckets"])) if a["buckets"] else "unmeasured"
        q_cell: float | str = a["quota"] if a["measured"] else "unmeasured"
        if unit == "quota":
            q_share = f"{100 * a['quota'] / q_denom:.1f}%" if a["measured"] else "-"
            body.append([" / ".join(map(str, key)), int(a["calls"]), q_cell, q_share, b_label])
        else:
            body.append([" / ".join(map(str, key)), int(a["calls"]), a["usd"],
                         f"{100 * a['usd'] / total_usd:.1f}%", q_cell, b_label,
                         round(a["cache_read"] / 1e6, 1), round(a["output"] / 1e6, 2)])
    if unit == "quota":
        head = [" / ".join(by), "calls", "quota%", "share", "bucket"]
        foot = [f"\ntotal {total_q:,.2f} quota% (calls = API requests)"]
    else:
        head = [" / ".join(by), "calls", "usd", "share", "quota%", "bucket", "Mtok read", "Mtok out"]
        foot = [f"\ntotal {sum(a['usd'] for a in agg_q.values()):,.2f} USD at {prices.get('as_of', '?')} prices "
                f"(calls = API requests); total quota {total_q:,.2f}%"]
    if buckets:
        foot.append("buckets: " + ", ".join(f"{b} {v:,.2f}%" for b, v in sorted(buckets.items())))
    if unmeasured:
        foot.append("unmeasured models (not equated to USD): " + ", ".join(sorted(unmeasured)))
    if unpriced:
        foot.append("unpriced models (excluded from USD): " + ", ".join(sorted(unpriced)))
    if low:
        foot.append(f"{low:,.2f} USD of it from subagent rows whose output is undercounted (LOW_OUTPUT): "
                    "those agents cost more than shown")
    return table(head, body) + "\n" + "\n".join(foot)


def whatif(rows: list[dict], moves: dict[str, str], prices: dict, sweep: bool, unit: str = "usd") -> str:
    if unit == "usd":
        before = after = 0.0
        moved = defaultdict(lambda: [0.0, 0.0, defaultdict(float)])
        for r in rows:
            b = sum(price_of(r, prices).values())
            before += b
            tgt = moves.get(r["agent"]) if r["kind"] == "message" else None
            if tgt:
                a = sum(price_of(r, prices, tgt).values())
                m = moved[r["agent"]]
                m[0] += b
                m[1] += a
                for c in CLASSES:
                    m[2][c] += r[c]
            else:
                a = b
            after += a
        lines = [f"all calls: {before:,.2f} -> {after:,.2f} USD ({100 * (after - before) / (before or 1):+.1f}%)",
                 "same tokens assumed for moved calls (see the module docstring)"]
        for agent, (b, a, tok) in sorted(moved.items()):
            lines.append(f"  {agent} -> {moves[agent]}: {b:,.2f} -> {a:,.2f} USD")
            if sweep:
                # The move pays iff the token-weighted price of the target stays under the current
                # spend. Scale the target's whole price vector by s; break-even s* = b / a.
                lines.append(f"    pays while the target's prices are under {b / (a or 1):.2f}x the table's "
                             f"(all classes scaled together); token mix: "
                             + ", ".join(f"{c} {tok[c] / 1e6:.1f}M" for c in CLASSES))
        return "\n".join(lines)

    lines: list[str] = []
    if unit == "both":
        lines.append(whatif(rows, moves, prices, sweep, unit="usd"))
    before_q = after_q = 0.0
    before_buckets: dict[str, float] = defaultdict(float)
    after_buckets: dict[str, float] = defaultdict(float)
    moved_q: dict[str, dict] = {}
    unmeasured: set[str] = set()
    for r in rows:
        bq, b_bucket, b_status = quota_of(r, prices)
        if b_status != "measured" or bq is None:
            unmeasured.add(r["model"])
        tgt = moves.get(r["agent"]) if r["kind"] == "message" else None
        if tgt:
            aq, a_bucket, a_status = quota_of(r, prices, tgt)
            if a_status != "measured" or aq is None:
                unmeasured.add(tgt)
            m = moved_q.setdefault(r["agent"], {"before": 0.0, "after": 0.0, "unmeasured": False,
                                                 "b_buckets": set(), "a_buckets": set(),
                                                 "tok": defaultdict(float)})
            if b_status == "measured" and bq is not None and a_status == "measured" and aq is not None:
                m["before"] += bq
                m["after"] += aq
                m["b_buckets"].add(b_bucket)
                m["a_buckets"].add(a_bucket)
            else:
                m["unmeasured"] = True
            for c in CLASSES:
                m["tok"][c] += r[c]
        else:
            aq, a_bucket, a_status = bq, b_bucket, b_status
        if b_status == "measured" and bq is not None:
            before_q += bq
            before_buckets[b_bucket] += bq
        if a_status == "measured" and aq is not None:
            after_q += aq
            after_buckets[a_bucket] += aq
    lines.append(f"all measured calls (quota): {before_q:,.2f} -> {after_q:,.2f} quota% "
                 f"({100 * (after_q - before_q) / (before_q or 1):+.1f}%)")
    if unit == "quota":
        lines.append("same tokens assumed for moved calls (see the module docstring)")
    all_b = sorted(set(before_buckets) | set(after_buckets))
    if all_b:
        lines.append("buckets: " + ", ".join(
            f"{b} {before_buckets.get(b, 0.0):,.2f}% -> {after_buckets.get(b, 0.0):,.2f}%" for b in all_b))
    for agent, m in sorted(moved_q.items()):
        if m["unmeasured"]:
            lines.append(f"  {agent} -> {moves[agent]}: unmeasured (not equated to USD)")
        else:
            bb = ",".join(sorted(m["b_buckets"]))
            ab = ",".join(sorted(m["a_buckets"]))
            lines.append(f"  {agent} -> {moves[agent]}: {m['before']:,.2f} -> {m['after']:,.2f} quota% ({bb} -> {ab})")
            if sweep:
                lines.append(f"    pays in quota while {moves[agent]}'s quota weight stays under "
                             f"{m['before'] / (m['after'] or 1):.2f}x the table's")
    if unmeasured:
        lines.append("unmeasured models (not equated to USD): " + ", ".join(sorted(unmeasured)))
    return "\n".join(lines)


def bench_rows(paths: list[Path]) -> list[dict]:
    """Ledger rows from bench results (tests/bench/bench.py `usage` and `pre_usage`)."""
    out = []
    for p in paths:
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("error") or not r.get("usage"):
                continue
            for part in ("usage", "pre_usage"):
                for model, u in (r.get(part) or {}).items():
                    out.append({"source": p.parent.name, "agent": f"{r['reviewer']}:{r['arm']}",
                                "request": f"{r['item']}:{r['run']}", "model": model, "kind": part,
                                "speed": "standard"} | {c: u.get(c, 0) for c in CLASSES})
    return out


def bench(rows: list[dict], base: str, prices: dict) -> str:
    """Cost per run of each arm, and the price changes under which an arm beats `base`."""
    runs: dict[str, set] = defaultdict(set)
    usd: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        runs[r["agent"]].add(r["request"])
        usd[r["agent"]][r["model"]] += sum(price_of(r, prices).values())
    per = {a: {m: v / len(runs[a]) for m, v in ms.items()} for a, ms in usd.items()}
    if base not in per:
        raise SystemExit(f"no rows for the base arm {base}; arms: {', '.join(sorted(per))}")
    models = sorted({m for ms in per.values() for m in ms})
    body = [[a, len(runs[a]), sum(ms.values())] + [ms.get(m, 0.0) for m in models]
            for a, ms in sorted(per.items())]
    lines = [table(["arm", "runs", "usd/run"] + models, body), ""]
    b = per[base]
    for a, ms in sorted(per.items()):
        if a == base:
            continue
        lines.append(f"{a} against {base}: {sum(ms.values()):.3f} vs {sum(b.values()):.3f} USD/run")
        for m in models:
            # Scale model m's whole price vector by s, others fixed: arm = A + s*a, base = B + s*b.
            da, db = ms.get(m, 0.0), b.get(m, 0.0)
            rest = (sum(b.values()) - db) - (sum(ms.values()) - da)
            if abs(da - db) < 1e-12:
                continue
            s = rest / (da - db)
            if s <= 0:
                verdict = "never cheaper" if da > db else "cheaper"
                lines.append(f"  {verdict} at any price of {m} (others at the table's)")
            else:
                side = "below" if da > db else "above"
                lines.append(f"  cheaper while {m}'s prices stay {side} {s:.2f}x the table's")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    e = sp.add_parser("extract")
    e.add_argument("dirs", nargs="+", type=Path)
    e.add_argument("--label", required=True)
    e.add_argument("--out", required=True, type=Path)
    for name in ("report", "whatif"):
        p = sp.add_parser(name)
        p.add_argument("ledgers", nargs="+", type=Path)
        p.add_argument("--prices", type=Path, default=PRICES)
        p.add_argument("--set", action="append", default=[])
        p.add_argument("--since")
        p.add_argument("--unit", choices=("usd", "quota", "both"), default="usd")
        if name == "report":
            p.add_argument("--by", default="agent")
        else:
            p.add_argument("--move", action="append", required=True)
            p.add_argument("--ratio-sweep", action="store_true")
    b = sp.add_parser("bench")
    b.add_argument("results", nargs="+", type=Path)
    b.add_argument("--base", required=True, help="the arm to compare against, as reviewer:arm")
    b.add_argument("--prices", type=Path, default=PRICES)
    b.add_argument("--set", action="append", default=[])
    a = ap.parse_args()
    if a.cmd == "bench":
        print(bench(bench_rows(a.results), a.base, load_prices(a.prices, a.set)))
        return 0
    if a.cmd == "extract":
        rows = extract(a.dirs, a.label)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
        print(f"{len(rows)} rows -> {a.out}")
        return 0
    rows = read_ledgers(a.ledgers, a.since)
    prices = load_prices(a.prices, a.set)
    if a.cmd == "report":
        print(report(rows, a.by.split(","), prices, unit=a.unit))
    else:
        print(whatif(rows, dict(m.split("=", 1) for m in a.move), prices, a.ratio_sweep, unit=a.unit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
