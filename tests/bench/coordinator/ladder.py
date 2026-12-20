#!/usr/bin/env python3
"""Offline analysis of the coordinator-effort bench: the two arms and the ladder composed from them.

    python3 tests/bench/coordinator/ladder.py DIR [--low medium] [--high high] [--margins FILE] [--json OUT]

No model calls. DIR holds one folder per arm (coord.py's output: DIR/<arm>/results.jsonl; a
rescored.jsonl is preferred when present). Reports, per arm: clause pass rate per family (with a
Wilson 95% interval), by label (with-default / against-default) and per rule-wording pair;
coordinator calls per task; cost as calls x context plus output (tokens), for the coordinator
and for its subagents; the CLI's API-price figure; the `/usage` readings before and after.

The ladder ("low first, high after a failed check") is composed,
never run: for each task, every pairing of a low-arm run with a high-arm run is scored as
"the low run, if it passed every scored clause; else the high run, at the cost of both". On
the bench the check is the key, which is perfect; in a project the check is the reviewer chain,
which is not, so a ladder result here overstates what a project gets and is not a project claim.

The bar: a saving of at least 15% of the coordinator's
spend with no family worse beyond its registered margin. Margins come from `--margins` (JSON,
{"proof": 0.10, "record": 0.10}, registered before the first scored run); without them the bar is
not evaluated. Per task, items lost at the lower level and items gained are listed apart.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRICES = ROOT / "tools/prices.toml"
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import coord_tasks as T  # noqa: E402

BAR = 0.15
METRICS = ("tokens", "api_usd", "quota")


def load(arm_dir: Path) -> list[dict]:
    f = arm_dir / "rescored.jsonl"
    f = f if f.exists() else arm_dir / "results.jsonl"
    if not f.exists():
        return []
    rows = [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
    return [r for r in rows if not r.get("error") and r.get("valid", True)]


def scored(r: dict) -> list[bool]:
    return [v for k, v in r["clauses"].items() if not k.startswith("_") and v is not None]


def passed_all(r: dict) -> bool:
    s = scored(r)
    return bool(s) and all(s)


def load_prices(path: Path | None = None) -> dict:
    return tomllib.loads((path or PRICES).read_text(encoding="utf-8"))


def _row_model(r: dict) -> str:
    m = str(r.get("model") or "").strip()
    if m:
        return m
    mu = (r.get("metrics") or {}).get("model_usage") or {}
    if isinstance(mu, dict) and mu:
        return str(next(iter(mu)))
    return "claude-opus-5-5"


def quota_entry(model: str, prices: dict, backend: str | None = None) -> dict | None:
    quota = prices.get("quota") or {}
    if backend and isinstance(quota.get(backend), dict) and model in quota[backend]:
        return quota[backend][model]
    order = ["claude"] + [h for h in sorted(quota) if h != "claude"] if model.startswith("claude") else sorted(quota)
    for h in order:
        tbl = quota.get(h)
        if isinstance(tbl, dict) and model in tbl:
            return tbl[model]
    return None


def coordinator_usd(r: dict, prices: dict) -> tuple[float | None, str]:
    """Coordinator-only API USD cost from `tools/prices.toml`, or `(None, 'unpriced')`."""
    model = _row_model(r)
    mp = (prices.get("models") or {}).get(model)
    if mp is None:
        return None, "unpriced"
    metrics = r.get("metrics") or {}
    coord = metrics.get("coordinator") or {}
    sub = metrics.get("subagent") or {}
    mu = (metrics.get("model_usage") or {}).get(model)
    if any(k in coord for k in ("input", "cache_write_5m", "cache_write_1h")):
        inp = coord.get("input") or 0
        w5 = coord.get("cache_write_5m") or 0
        w1 = coord.get("cache_write_1h") or 0
        cr = coord.get("cache_read") or 0
        outp = coord.get("output") or 0
    elif (coord.get("context") or 0) > 0 or (coord.get("output") or 0) > 0:
        cr = coord.get("cache_read") or 0
        outp = coord.get("output") or 0
        if (isinstance(mu, dict) and (sub.get("calls") or 0) == 0
                and (sub.get("cost_tokens") or 0) == 0
                and (mu.get("output") or 0) == outp and (mu.get("cache_read") or 0) == cr):
            inp = mu.get("input") or 0
            w5 = mu.get("cache_write_5m") or 0
            w1 = mu.get("cache_write_1h") or 0
        else:
            inp = max(0, (coord.get("context") or 0) - cr)
            w5 = 0
            w1 = 0
    elif (coord.get("cost_tokens") or 0) > 0:
        inp, w5, w1, cr, outp = coord["cost_tokens"], 0, 0, 0, 0
    else:
        inp = w5 = w1 = cr = outp = 0
    w5_rate = mp.get("cache_write_5m", mp["input"] * prices.get("cache_write_5m_multiplier", 1.25))
    w1_rate = mp.get("cache_write_1h", mp["input"] * prices.get("cache_write_1h_multiplier", 2.0))
    usd = (inp * mp["input"] + w5 * w5_rate + w1 * w1_rate + cr * mp["cache_read"] + outp * mp["output"]) / 1e6
    return usd, "priced"


def coordinator_quota(r: dict, prices: dict) -> tuple[float | None, str, str]:
    """Coordinator-only quota units (`pct_per_usd * usd`), or `(None, bucket, 'unmeasured')`."""
    model = _row_model(r)
    qe = quota_entry(model, prices, r.get("backend"))
    if qe is None or qe.get("status") != "measured" or not qe.get("pct_per_usd"):
        return None, (qe or {}).get("bucket") or "unmeasured", "unmeasured"
    usd, pstatus = coordinator_usd(r, prices)
    if usd is None or pstatus != "priced":
        return None, qe.get("bucket") or "unmeasured", "unmeasured"
    return usd * float(qe["pct_per_usd"]), qe.get("bucket") or "main", "measured"


def unmeasured_models(rows: list[dict], metric: str, prices: dict) -> list[str]:
    if metric == "tokens":
        return []
    out: set[str] = set()
    for r in rows:
        if metric == "api_usd":
            _, st = coordinator_usd(r, prices)
            if st != "priced":
                out.add(_row_model(r))
        elif metric == "quota":
            _, _, st = coordinator_quota(r, prices)
            if st != "measured":
                out.add(_row_model(r))
    return sorted(out)


def cost(r: dict, role: str = "coordinator", metric: str = "tokens", prices: dict | None = None) -> float:
    if metric == "tokens":
        return r["metrics"][role]["cost_tokens"]
    pr = prices if prices is not None else load_prices()
    if metric == "api_usd":
        usd, _ = coordinator_usd(r, pr)
        return usd if usd is not None else 0.0
    if metric == "quota":
        q, _, _ = coordinator_quota(r, pr)
        return q if q is not None else 0.0
    raise ValueError(f"unknown metric: {metric}")


def wilson(k: int, n: int) -> list:
    if not n:
        return [None, None]
    p, z = k / n, 1.96
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 3), round(c + h, 3)]


def rate(vals: list[bool]) -> dict:
    k, n = sum(vals), len(vals)
    return {"passed": k, "scored": n, "rate": round(k / n, 4) if n else None, "ci95": wilson(k, n)}


def mde(p: float, n: int) -> float | None:
    """The smallest difference in a pass rate near p a two-sided 5% test detects with 80% power
    at n clause scores per arm (normal approximation; clauses within a run are not independent,
    so the true figure is larger)."""
    if not n or p is None:
        return None
    p = min(max(p, 0.05), 0.95)
    return round(2.8 * math.sqrt(2 * p * (1 - p) / n), 3)


def arm_report(rows: list[dict], metric: str = "tokens", prices: dict | None = None) -> dict:
    fams = {f: rate([v for r in rows if r["family"] == f for v in scored(r)]) for f in T.FAMILIES}
    labels = {lb: rate([v for r in rows if r["label"] == lb for v in scored(r)])
              for lb in ("with-default", "against-default")}
    pairs: dict = {}
    for r in rows:
        if r.get("pair"):
            pairs.setdefault(r["pair"], {}).setdefault(r["variant"], []).extend(scored(r))
    tasks = {r["task"] for r in rows}
    per_task_calls = {t: round(sum(r["metrics"]["coordinator"]["calls"] for r in rows if r["task"] == t)
                               / max(1, sum(1 for r in rows if r["task"] == t)), 1) for t in sorted(tasks)}
    rep = {"runs": len(rows), "families": fams, "labels": labels,
           "pairs": {p: {v: rate(x) for v, x in vs.items()} for p, vs in pairs.items()},
           "coordinator_cost_tokens": sum(cost(r) for r in rows),
           "subagent_cost_tokens": sum(cost(r, "subagent") for r in rows),
           "coordinator_calls_per_task": per_task_calls,
           "api_usd": round(sum(r["metrics"].get("api_usd") or 0 for r in rows), 2)}
    if metric != "tokens":
        pr = prices if prices is not None else load_prices()
        if metric == "api_usd":
            rep["coordinator_api_usd"] = round(sum(cost(r, "coordinator", "api_usd", pr) for r in rows), 4)
            unp = unmeasured_models(rows, "api_usd", pr)
            if unp:
                rep["unpriced_models"] = unp
        elif metric == "quota":
            buckets: dict[str, float] = {}
            tot_q = 0.0
            for r in rows:
                q, bkt, st = coordinator_quota(r, pr)
                if st == "measured" and q is not None:
                    tot_q += q
                    buckets[bkt] = round(buckets.get(bkt, 0.0) + q, 4)
            rep["coordinator_quota_units"] = round(tot_q, 4)
            rep["quota_buckets"] = buckets
            unm = unmeasured_models(rows, "quota", pr)
            if unm:
                rep["unmeasured_models"] = unm
    return rep


def ladder(low: list[dict], high: list[dict], metric: str = "tokens", prices: dict | None = None) -> dict:
    """Expected ladder outcome over every (low run, high run) pairing of each task."""
    pr = prices if (prices is not None or metric == "tokens") else load_prices()
    fam_vals = {f: [0.0, 0] for f in T.FAMILIES}  # (expected passes, clause count)
    c_ladder = c_high = c_low = 0.0
    escalated = pairs = 0
    common = sorted({r["task"] for r in low} & {r["task"] for r in high})
    c_of = lambda row: cost(row, "coordinator", metric, pr)  # noqa: E731
    for t in common:
        lo = [r for r in low if r["task"] == t]
        hi = [r for r in high if r["task"] == t]
        for a in lo:
            for b in hi:
                pairs += 1
                w = 1 / (len(lo) * len(hi))  # each task counts as one low run and one high run
                use, c = (a, c_of(a)) if passed_all(a) else (b, c_of(a) + c_of(b))
                escalated += not passed_all(a)
                s = scored(use)
                fam_vals[use["family"]][0] += w * len(lo) * sum(s)
                fam_vals[use["family"]][1] += w * len(lo) * len(s)
                c_ladder += w * len(lo) * c
        c_high += sum(c_of(b) for b in hi) * len(lo) / len(hi)
        c_low += sum(c_of(a) for a in lo)
    fams = {f: {"expected_rate": round(k / n, 4) if n else None, "scored": round(n, 1)}
            for f, (k, n) in fam_vals.items()}
    out = {"tasks": common, "pairings": pairs, "escalation_share": round(escalated / pairs, 3) if pairs else None,
           "families": fams,
           "coordinator_cost_tokens": round(c_ladder) if metric == "tokens" else round(sum(cost(r) for r in low)),
           "saving_vs_high": round(1 - c_ladder / c_high, 4) if c_high else None,
           "low_saving_vs_high": round(1 - c_low / c_high, 4) if c_high else None,
           "caveat": "the bench's check is a perfect key; a project's is the fallible reviewer chain"}
    if metric != "tokens":
        out["metric"] = metric
        key = "coordinator_api_usd" if metric == "api_usd" else "coordinator_quota_units"
        out[key] = round(c_ladder, 4)
        out["high_" + ("api_usd" if metric == "api_usd" else "quota_units")] = round(c_high, 4)
        out["low_" + ("api_usd" if metric == "api_usd" else "quota_units")] = round(c_low, 4)
        unm = unmeasured_models(low + high, metric, pr)
        if unm:
            out["unmeasured_models" if metric == "quota" else "unpriced_models"] = unm
    return out


def saving_interval(low: list[dict], high: list[dict], n: int = 2000,
                    metric: str = "tokens", prices: dict | None = None) -> list | None:
    """A 95% percentile interval for the fixed low arm's coordinator saving, resampling tasks
    (each task's runs move together; a fixed seed keeps the report reproducible)."""
    tasks = sorted({r["task"] for r in low} & {r["task"] for r in high})
    if not tasks:
        return None
    pr = prices if (prices is not None or metric == "tokens") else load_prices()
    mean = lambda rows, t: sum(cost(r, "coordinator", metric, pr) for r in rows if r["task"] == t) / sum(1 for r in rows if r["task"] == t)  # noqa: E731
    pairs = [(mean(low, t), mean(high, t)) for t in tasks]
    rng, out = random.Random(0), []
    for _ in range(n):
        s = [rng.choice(pairs) for _ in pairs]
        h = sum(b for _, b in s)
        if h:
            out.append(1 - sum(a for a, _ in s) / h)
    out.sort()
    return [round(out[int(0.025 * len(out))], 4), round(out[int(0.975 * len(out)) - 1], 4)] if out else None


def paired_items(low: list[dict], high: list[dict]) -> dict:
    lost, gained = [], []
    for t in getattr(T, "ALL_TASKS", T.TASKS):
        for c in t.clauses:
            def rate_of(rows):
                v = [r["clauses"].get(c.id) for r in rows if r["task"] == t.id]
                v = [x for x in v if x is not None]
                return (sum(v) / len(v)) if v else None
            lo, hi = rate_of(low), rate_of(high)
            if lo is None or hi is None:
                continue
            item = {"task": t.id, "clause": c.id, "low": round(lo, 3), "high": round(hi, 3)}
            (lost if lo < hi else gained if lo > hi else []).append(item)
    return {"lost_at_low": lost, "gained_at_low": gained}


def bar(lo: dict, hi: dict, lad: dict, margins: dict | None) -> dict:
    out = {}
    for name, saving, fams in (("low", lad["low_saving_vs_high"], lo["families"]),
                               ("ladder", lad["saving_vs_high"], None)):
        drops = {}
        for f in T.FAMILIES:
            h = hi["families"][f]["rate"]
            l_ = fams[f]["rate"] if fams else lad["families"][f]["expected_rate"]
            drops[f] = None if h is None or l_ is None else round(h - l_, 4)
        verdict = None
        if margins and saving is not None:
            verdict = saving >= BAR and all(d is None or d <= margins.get(f, 0) for f, d in drops.items())
        out[name] = {"saving": saving, "family_drop": drops,
                     "passes_bar": verdict if margins else "margins not registered: bar not evaluated"}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dir")
    ap.add_argument("--low", default="medium")
    ap.add_argument("--high", default="high")
    ap.add_argument("--metric", choices=METRICS, default="tokens",
                    help="cost metric: tokens (default), api_usd, or quota (from tools/prices.toml)")
    ap.add_argument("--prices", help="price table TOML (default: tools/prices.toml)")
    ap.add_argument("--margins", help="JSON file: {family: allowed drop in pass rate}")
    ap.add_argument("--json", help="write the report here as well")
    a = ap.parse_args(argv)
    d = Path(a.dir)
    low, high = load(d / a.low), load(d / a.high)
    if not low or not high:
        print(f"need scored runs in both {d / a.low} and {d / a.high}", file=sys.stderr)
        return 2
    prices = load_prices(Path(a.prices)) if a.prices else load_prices()
    margins = json.loads(Path(a.margins).read_text()) if a.margins else None
    lo, hi = arm_report(low, metric=a.metric, prices=prices), arm_report(high, metric=a.metric, prices=prices)
    lad = ladder(low, high, metric=a.metric, prices=prices)
    lad["low_saving_ci95_by_task"] = saving_interval(low, high, metric=a.metric, prices=prices)
    rep = {"arms": {a.low: lo, a.high: hi}, "ladder": lad, "paired": paired_items(low, high),
           "bar": bar(lo, hi, lad, margins), "margins": margins,
           "mde": {f: mde(hi["families"][f]["rate"], hi["families"][f]["scored"]) for f in T.FAMILIES},
           "usage": {arm: {k: json.loads((d / arm / "summary.json").read_text()).get(k)
                           for k in ("usage_before", "usage_after")} if (d / arm / "summary.json").exists() else None
                     for arm in (a.low, a.high)}}
    for name, r in ((a.high, hi), (a.low, lo)):
        extra = ""
        if a.metric == "api_usd":
            extra = f"; coordinator USD {r['coordinator_api_usd']:.4f}"
        elif a.metric == "quota":
            extra = f"; coordinator quota {r['coordinator_quota_units']:.4f}%"
        print(f"arm {name}: {r['runs']} runs; coordinator cost {r['coordinator_cost_tokens']:,} tokens"
              f"{extra}; subagents {r['subagent_cost_tokens']:,}; API proxy {r['api_usd']} USD")
        for f, s in r["families"].items():
            print(f"  {f:<7} {s['passed']}/{s['scored']} = {s['rate']} (95% {s['ci95']})")
        for p, vs in r["pairs"].items():
            print("  pair " + p + ": " + ", ".join(f"{v} {s['passed']}/{s['scored']}" for v, s in sorted(vs.items())))
    unm = unmeasured_models(low + high, a.metric, prices)
    if unm:
        kind = "unmeasured" if a.metric == "quota" else "unpriced"
        print(f"WARNING: {kind} models (not equated to USD): {', '.join(unm)}")
    print(f"ladder ({a.low} first, {a.high} after a failed check, metric={a.metric}): escalated {lad['escalation_share']}; "
          f"saving vs {a.high} {lad['saving_vs_high']}; fixed {a.low} saving {lad['low_saving_vs_high']} "
          f"(95% by task {lad['low_saving_ci95_by_task']})")
    for f, s in lad["families"].items():
        print(f"  {f:<7} expected {s['expected_rate']}")
    print(f"lost at {a.low}: {len(rep['paired']['lost_at_low'])} clause items; gained: {len(rep['paired']['gained_at_low'])}")
    print(f"detectable drop (80% power) at {a.high}'s rates: {rep['mde']}")
    print(f"bar: {json.dumps(rep['bar'])}")
    print(f"caveat: {lad['caveat']}")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
