#!/usr/bin/env python3
"""Driver for experiments/divisor-count-bound: d(n) < sqrt(3n) for every 1 <= n <= N, where
d(n) is the number of positive divisors of n. Contract: experiments/TEMPLATE/driver.py
(EXP_TIER, EXP_OUT, result.json)."""
import json
import os
import time
from pathlib import Path

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 10_000, "full": 100_000, "deep": 1_000_000}
N = SIZES[TIER]


def divisor_counts(n_max):
    """d[n] = number of positive divisors of n, for 0 <= n <= n_max (d[0] unused)."""
    d = [0] * (n_max + 1)
    for a in range(1, n_max + 1):
        for m in range(a, n_max + 1, a):
            d[m] += 1
    return d


def within_bound(n, dn):
    """The bound d(n) < sqrt(3n), in integers: compare d(n)^2 with 3n (no rounding)."""
    return dn * dn <= 3 * n


def main():
    t0 = time.time()
    d = divisor_counts(N)

    # Known-answer check: d(5040) = 60 (5040 = 2^4 * 3^2 * 5 * 7, (4+1)(2+1)(1+1)(1+1) = 60).
    known = {"case": "d(5040)", "expected": 60, "got": d[5040],
             "source": "OEIS A000005 (number of divisors); 5040 is in A002182 with 60 divisors"}

    # Hard corners: n = 1, a prime, a prime square, and the highly composite 2520 and 5040.
    corners = {n: within_bound(n, d[n]) for n in (1, 2, 49, 2520, 5040)}
    print("corners", corners, flush=True)

    bad = [n for n in range(1, N + 1) if not within_bound(n, d[n])]
    tight = max(range(1, N + 1), key=lambda n: (d[n] * d[n] / (3 * n), -n))
    if known["got"] != known["expected"] or not all(corners.values()):
        verdict = "INCONCLUSIVE"  # the instrument failed its own check
    else:
        verdict = "FAIL" if bad else "PASS"
    result = {
        "verdict": verdict,
        "params": {"tier": TIER, "N": N, "claim": "d(n) < sqrt(3n) for every 1 <= n <= N"},
        "known_answer_check": known,
        "corners": {str(k): v for k, v in corners.items()},
        "counterexamples": bad[:20],
        "tightest": {"n": tight, "d": d[tight], "d^2/(3n)": round(d[tight] ** 2 / (3 * tight), 6)},
        "seconds": round(time.time() - t0, 2),
    }
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("checked 1..%d, counterexamples: %d" % (N, len(bad)), flush=True)
    print("verdict", verdict, flush=True)


if __name__ == "__main__":
    main()
