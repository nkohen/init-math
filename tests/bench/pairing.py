#!/usr/bin/env python3
"""Offline analyses of saved bench rows (0.4.0 R3 and the R2 correlation). Stdlib; no model calls.

  python3 tests/bench/pairing.py width2 --config NAME DIR [DIR ...] [--config-dedupe NAME DIR ...]
  python3 tests/bench/pairing.py correlation --referee DIR [DIR ...] --check NAME DIR [DIR ...]
                                             [--check NAME DIR ...] [--shipped DIR [DIR ...]]
  python3 tests/bench/pairing.py power

`width2` estimates what a width-2 referee would have scored, by pairing independent runs of one
configuration on the same item. Two runs of one item are independent draws (separate invocations),
so each unordered pair of an item's runs is a sample of a width-2 referee on that item. The mean
over all pairs of an item is the unbiased estimate of the width-2 rate (the U-statistic for p^2
and 1-(1-p)^2); pairs of one item overlap, so the information is in the items, not the pair count.
  OR  (fail if either fails):   flawed item caught if either run is `keyed`; control passes only if
                                both runs pass; false alarm if either run is a false alarm.
  AND (fail only if both fail): flawed item caught if both runs fail the proof and one is `keyed`;
                                control passes if either run passes; false alarm only if both are.
Intervals are item-cluster bootstrap percentiles (seeded).

`correlation` reads the referee's runs and a severity-check's rulings on the same replies (the
`readjudicate` runs name their source in `source`). `power` simulates how many items and repeated
runs an intraclass-correlation estimate needs.

Item ids already in tests/bench/arxiv-items.toml are printed; any other id (a private --local item)
is aggregated under `private` and never named.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import random
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PASS_WORDS = {"CLEAN", "CLEAN-MINOR", "NO-MAJOR", "SOUND", "SOUND-MINOR", "SURVIVED"}
FALSE_ALARM = {"wrong", "gap", "alarm"}
BOOT = 2000


def manifest() -> dict[str, dict]:
    m = tomllib.loads((HERE / "arxiv-items.toml").read_text(encoding="utf-8"))
    return {i["id"]: i for i in m["item"]}


def load(dirs: list[str], dedupe: bool = False) -> list[dict]:
    """Rows of the given result directories, with errors and ungradable rows dropped. With
    `dedupe`, a (item, run) already read from an earlier directory is skipped: a rerun that
    repeats a finished run (the tier pilot's F1 rerun of `poset-flow`) is one sample, not two."""
    out, seen = [], set()
    for d in dirs:
        p = Path(d) / "results.jsonl"
        for l in p.read_text(encoding="utf-8").splitlines():
            if not l:
                continue
            r = json.loads(l)
            if r.get("error") or r["class"] in ("error", "no-verdict", "ungraded"):
                continue
            if dedupe and (r["item"], r["run"]) in seen:
                continue
            seen.add((r["item"], r["run"]))
            out.append(r)
    return out


def passed(r: dict) -> bool:
    return r["verdict"] in PASS_WORDS


def by_item(rows: list[dict]) -> dict[str, list[dict]]:
    d: dict[str, list[dict]] = {}
    for r in rows:
        d.setdefault(r["item"], []).append(r)
    return d


# ----- width-2 ---------------------------------------------------------------------------------

def pair_stats(runs: list[dict], kind: str, major: bool) -> dict[str, tuple[float, int]] | None:
    """Per-item single-run and pair rates, each with the number of pairs (runs for single)."""
    if len(runs) < 2:
        return None
    pairs = list(itertools.combinations(runs, 2))
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    if kind == "flawed":
        k = [r["class"] == "keyed" for r in runs]
        f = [not passed(r) for r in runs]
        return {"single": (mean(k), len(runs)),
                "or": (mean([a["class"] == "keyed" or b["class"] == "keyed" for a, b in pairs]), len(pairs)),
                "and": (mean([(not passed(a)) and (not passed(b)) and
                              (a["class"] == "keyed" or b["class"] == "keyed") for a, b in pairs]), len(pairs)),
                "fail_single": (mean(f), len(runs))}
    fa = [r["class"] in FALSE_ALARM for r in runs]
    ps = [passed(r) for r in runs]
    return {"pass_single": (mean(ps), len(runs)),
            "pass_or": (mean([passed(a) and passed(b) for a, b in pairs]), len(pairs)),
            "pass_and": (mean([passed(a) or passed(b) for a, b in pairs]), len(pairs)),
            "fa_single": (mean(fa), len(runs)),
            "fa_or": (mean([(a["class"] in FALSE_ALARM) or (b["class"] in FALSE_ALARM) for a, b in pairs]), len(pairs)),
            "fa_and": (mean([(a["class"] in FALSE_ALARM) and (b["class"] in FALSE_ALARM) for a, b in pairs]), len(pairs))}


def boot_ci(vals: list[float], seed: int = 1) -> tuple[float, float]:
    if len(vals) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    ms = sorted(sum(rng.choice(vals) for _ in vals) / len(vals) for _ in range(BOOT))
    return ms[int(0.025 * BOOT)], ms[int(0.975 * BOOT) - 1]


def width2(name: str, dirs: list[str], man: dict[str, dict], dedupe: bool = False) -> None:
    rows = by_item(load(dirs, dedupe))
    print(f"\n## {name}\n(dirs: {', '.join(Path(d).name for d in dirs)}; "
          f"{sum(len(v) for v in rows.values())} usable runs, {len(rows)} items)")
    groups = {"major-flaw items (fix needs review)": [], "minor-flaw items": [], "controls": []}
    private = 0
    for item, runs in sorted(rows.items()):
        kind = runs[0]["kind"]
        if item in man:
            major = bool(man[item].get("fix_needs_review"))
        else:
            private += 1
            major = True  # private items are aggregated by kind only
        s = pair_stats(runs, kind, major)
        if not s:
            continue
        g = "controls" if kind == "control" else ("major-flaw items (fix needs review)" if major
                                                   else "minor-flaw items")
        groups[g].append((item if item in man else "private", len(runs), s))
    if private:
        print(f"({private} private items are aggregated, not named)")
    for g, items in groups.items():
        if not items:
            continue
        print(f"\n### {g}: {len(items)} items, {sum(n for _, n, _ in items)} runs")
        keys = (("single", "or", "and") if g != "controls" else
                ("pass_single", "pass_or", "pass_and", "fa_single", "fa_or", "fa_and"))
        if g == "minor-flaw items":
            print("(minor-flaw catch needs `keyed` or `noted`; this table uses `keyed` only, a lower bound)")
        for k in keys:
            vals = [s[k][0] for _, _, s in items]
            pairs = sum(s[k][1] for _, _, s in items)
            lo, hi = boot_ci(vals)
            print(f"  {k:<12} {sum(vals) / len(vals):.3f}  [{lo:.2f}, {hi:.2f}]  "
                  f"({len(vals)} items, {pairs} {'runs' if 'single' in k else 'pairs'})")
        if g != "controls":
            disc = [(i, s) for i, _, s in items if 0 < s["single"][0] < 1]
            print(f"  items whose runs disagreed (the only ones OR and AND can change): {len(disc)} of {len(items)}")
            for i, s in disc:
                print(f"    {i}: single {s['single'][0]:.2f}, or {s['or'][0]:.2f}, and {s['and'][0]:.2f}")
        else:
            disc = [(i, s) for i, _, s in items if 0 < s["pass_single"][0] < 1 or 0 < s["fa_single"][0] < 1]
            print(f"  items whose runs disagreed: {len(disc)} of {len(items)}")
            for i, s in disc:
                print(f"    {i}: pass single {s['pass_single'][0]:.2f}, or {s['pass_or'][0]:.2f}, "
                      f"and {s['pass_and'][0]:.2f}; false alarm single {s['fa_single'][0]:.2f}, "
                      f"or {s['fa_or'][0]:.2f}, and {s['fa_and'][0]:.2f}")


# ----- correlation -----------------------------------------------------------------------------

def icc(counts: list[tuple[int, int]]) -> float:
    """One-way ANOVA intraclass correlation of a binary outcome; counts are (successes, runs)
    per item. 1.0 means each item is all-or-nothing; 0 means runs of an item are as different
    as runs of different items."""
    counts = [(x, n) for x, n in counts if n >= 2]
    m = len(counts)
    N = sum(n for _, n in counts)
    if m < 2 or N <= m:
        return float("nan")
    grand = sum(x for x, _ in counts) / N
    ssb = sum(n * (x / n - grand) ** 2 for x, n in counts)
    ssw = sum(x * (1 - x / n) for x, n in counts)  # sum of within-item variance, binary
    msb, msw = ssb / (m - 1), ssw / (N - m)
    n0 = (N - sum(n * n for _, n in counts) / N) / (m - 1)
    d = msb + (n0 - 1) * msw
    return (msb - msw) / d if d > 0 else float("nan")


def pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3:
        return float("nan")
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) if sx and sy else float("nan")


def correlation(referee: list[str], checks: dict[str, list[str]], shipped: list[str], man: dict[str, dict]) -> None:
    ref = {(r["item"], r["run"]): r for r in load(referee)}
    chk = {n: {(r["item"], r["run"]): r for r in load(ds)} for n, ds in checks.items()}
    major = {i for i, m in man.items() if m["kind"] == "flawed" and m.get("fix_needs_review")}
    keys = sorted(k for k in ref if k[0] in major and ref[k]["kind"] == "flawed")
    items = sorted({k[0] for k in keys})
    print(f"\n## Referee and severity-check on the same replies\n"
          f"{len(keys)} referee runs on {len(items)} major-flaw items (the referee's own replies; "
          f"rulings by each check on those replies)")
    catches = [(ref[k]["class"] == "keyed") for k in keys]
    print(f"referee catch (keyed): {sum(catches)}/{len(keys)} runs")
    per = {i: [ref[k]["class"] == "keyed" for k in keys if k[0] == i] for i in items}
    print(f"referee item-level miss rate a_i; ICC of the referee's catch across runs: "
          f"{icc([(sum(v), len(v)) for v in per.values()]):.2f} "
          f"(items all-or-nothing: {sum(1 for v in per.values() if sum(v) in (0, len(v)))} of {len(items)})")
    for name, c in chk.items():
        caught = [k for k in keys if ref[k]["class"] == "keyed" and k in c]
        kept = [c[k]["class"] == "keyed" for k in caught]
        print(f"\n### check {name}")
        print(f"  on the {len(caught)} runs the referee caught, the check kept the catch in "
              f"{sum(kept)} and cleared it in {len(kept) - sum(kept)}")
        ai, ci = [], []
        for i in items:
            ks = [k for k in caught if k[0] == i]
            if ks:
                ai.append(1 - sum(per[i]) / len(per[i]))
                ci.append(sum(c[k]["class"] != "keyed" for k in ks) / len(ks))
        print(f"  items with a caught run: {len(ai)}; items where the check cleared a catch: "
              f"{sum(1 for x in ci if x > 0)}")
        print(f"  Pearson r across items, referee miss rate vs check clear rate: {pearson(ai, ci):.2f} "
              f"(n = {len(ai)} items; a sign, not an estimate)")
        print(f"  ICC of the check's clearing across runs of one item: "
              f"{icc([(sum(c[k]['class'] != 'keyed' for k in caught if k[0] == i), sum(1 for k in caught if k[0] == i)) for i in items]):.2f}")
        for i in items:
            ks = [k for k in caught if k[0] == i]
            if ks and any(c[k]["class"] != "keyed" for k in ks):
                print(f"    {i}: referee caught {sum(per[i])}/{len(per[i])}, check cleared "
                      f"{sum(c[k]['class'] != 'keyed' for k in ks)}/{len(ks)} of those")
    if len(chk) == 2:
        (n1, c1), (n2, c2) = chk.items()
        both = [k for k in keys if ref[k]["class"] == "keyed" and k in c1 and k in c2]
        t = [[0, 0], [0, 0]]
        for k in both:
            t[int(c1[k]["class"] != "keyed")][int(c2[k]["class"] != "keyed")] += 1
        n = len(both)
        po = (t[0][0] + t[1][1]) / n if n else float("nan")
        pe = (((t[0][0] + t[0][1]) * (t[0][0] + t[1][0]) + (t[1][0] + t[1][1]) * (t[0][1] + t[1][1])) / n / n
              if n else float("nan"))
        kappa = (po - pe) / (1 - pe) if n and pe < 1 else float("nan")
        print(f"\n### the two checks on the same {n} caught replies: both kept {t[0][0]}, both cleared "
              f"{t[1][1]}, {n1} only cleared {t[1][0]}, {n2} only cleared {t[0][1]}; kappa {kappa:.2f}")
    if shipped:
        rows = by_item(load(shipped))
        print("\n## Shipped configuration (referee, then severity-check), final outcomes on major-flaw items")
        fails_ref = cleared = 0
        pi = []
        for i in sorted(rows):
            if i not in major:
                continue
            rs = [r for r in rows[i] if r["kind"] == "flawed"]
            adj = [r for r in rs if r.get("verdict_before") in ("NEEDS-WORK",)]
            fails_ref += len(adj)
            cl = [r for r in adj if passed(r)]
            cleared += len(cl)
            if adj:
                pi.append((len(cl), len(adj)))
        print(f"  referee failed the proof in {fails_ref} runs; the check passed it after in {cleared} "
              f"({len(pi)} items); ICC of the clearing across an item's runs: {icc(pi):.2f}")
        print("  (a cleared run may have cleared a different hit from the keyed one; the final class "
              "does not say)")


# ----- power -----------------------------------------------------------------------------------

def sim_icc(m: int, R: int, mean: float, rho: float, rng: random.Random) -> float:
    a = mean * (1 / rho - 1)
    b = (1 - mean) * (1 / rho - 1)
    cs = []
    for _ in range(m):
        p = rng.betavariate(a, b)
        cs.append((sum(rng.random() < p for _ in range(R)), R))
    return icc(cs)


def power() -> None:
    rng = random.Random(7)
    print("SD of the intraclass-correlation estimate (200 simulated studies per cell; "
          "latent per-item miss rates Beta with mean 0.3)")
    print("rho  items  " + "  ".join(f"R={R}" for R in (2, 3, 5, 8)))
    for rho in (0.3, 0.6):
        for m in (12, 24, 50, 100):
            cells = []
            for R in (2, 3, 5, 8):
                v = [x for x in (sim_icc(m, R, 0.3, rho, rng) for _ in range(200)) if x == x]
                mu = sum(v) / len(v)
                cells.append(f"{math.sqrt(sum((x - mu) ** 2 for x in v) / (len(v) - 1)):.2f}")
            print(f"{rho:<4} {m:<6} " + "   ".join(cells))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    w = sub.add_parser("width2")
    w.add_argument("--config", nargs="+", action="append", metavar=("NAME", "DIR"), default=[],
                   help="a configuration: every row of its directories is a separate run")
    w.add_argument("--config-dedupe", nargs="+", action="append", metavar=("NAME", "DIR"), default=[],
                   help="as --config, but a (item, run) already read from an earlier directory is skipped")
    c = sub.add_parser("correlation")
    c.add_argument("--referee", nargs="+", required=True)
    c.add_argument("--check", nargs="+", action="append", metavar=("NAME", "DIR"), required=True)
    c.add_argument("--shipped", nargs="+", default=[])
    sub.add_parser("power")
    a = ap.parse_args()
    man = manifest()
    if a.mode == "width2":
        for name, *dirs in a.config:
            width2(name, dirs, man)
        for name, *dirs in a.config_dedupe:
            width2(name, dirs, man, dedupe=True)
    elif a.mode == "correlation":
        correlation(a.referee, {n: ds for n, *ds in a.check}, a.shipped, man)
    else:
        power()
    return 0


if __name__ == "__main__":
    sys.exit(main())
