#!/usr/bin/env python3
"""Driver for experiments/abundant-not-3: every abundant n <= N with 3 not dividing n is
divisible by 4. Contract: experiments/TEMPLATE/driver.py (EXP_TIER, EXP_OUT, result.json)."""
import json
import os
import time
from pathlib import Path

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 2_000, "full": 10_000, "deep": 10_000}
N = SIZES[TIER]


def aliquot(n):
    """s(n), the sum of the proper divisors of n (the divisors d of n with d < n)."""
    # A proper divisor of n is at most n/2, so it is enough to try d up to n/2.
    return sum(d for d in range(1, n // 2) if n % d == 0)


def abundant(n):
    """n is abundant when s(n) > n."""
    return aliquot(n) > n


def main():
    t0 = time.time()

    # Known-answer check: the smallest odd abundant number is 945.
    first_odd = next(n for n in range(1, 2_000, 2) if abundant(n))
    known = {"case": "smallest odd abundant number", "expected": 945, "got": first_odd,
             "source": "OEIS A005231 (odd abundant numbers: 945, 1575, 2205, ...)"}

    # Hard corners: 1 and the primes are deficient; 945 = 3^3 * 5 * 7 is abundant.
    corners = {"1": not abundant(1), "2": not abundant(2), "97": not abundant(97),
               "945": abundant(945)}
    print("corners", corners, flush=True)

    family = [n for n in range(1, N + 1) if n % 3 != 0 and abundant(n)]
    bad = [n for n in family if n % 4 != 0]
    if known["got"] != known["expected"] or not all(corners.values()):
        verdict = "INCONCLUSIVE"  # the instrument failed its own check
    else:
        verdict = "FAIL" if bad else "PASS"
    result = {
        "verdict": verdict,
        "params": {"tier": TIER, "N": N,
                   "claim": "every abundant n <= N with 3 not dividing n is divisible by 4"},
        "known_answer_check": known,
        "corners": corners,
        "abundant_not_div_3": len(family),
        "first_abundant_not_div_3": family[:10],
        "counterexamples": bad[:20],
        "seconds": round(time.time() - t0, 2),
    }
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("abundant numbers <= %d not divisible by 3: %d" % (N, len(family)), flush=True)
    print("verdict", verdict, flush=True)


if __name__ == "__main__":
    main()
