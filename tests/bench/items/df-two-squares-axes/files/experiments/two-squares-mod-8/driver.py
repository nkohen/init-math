#!/usr/bin/env python3
"""Driver for experiments/two-squares-mod-8: for 1 <= n <= N, r_2(n) = 4 (mod 8) if and only
if n is twice a perfect square, where r_2(n) is the number of pairs of integers (x, y) with
x^2 + y^2 = n. Contract: experiments/TEMPLATE/driver.py (EXP_TIER, EXP_OUT, result.json)."""
import json
import math
import os
import time
from pathlib import Path

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 2_000, "full": 50_000, "deep": 500_000}
N = SIZES[TIER]


def r2(n):
    """r_2(n): the number of (x, y) in Z^2 with x^2 + y^2 = n. The map (x, y) -> (-x, y),
    (x, -y), (-x, -y) sorts the representations into groups of four, so count the ones with
    x, y >= 1 and multiply by 4."""
    count = 0
    for x in range(1, math.isqrt(n) + 1):
        rest = n - x * x
        y = math.isqrt(rest)
        if y >= 1 and y * y == rest:
            count += 1
    return 4 * count


def twice_square(n):
    return n % 2 == 0 and math.isqrt(n // 2) ** 2 == n // 2


def main():
    t0 = time.time()

    # Known-answer check: r_2(5) = 8, from 5 = (+-1)^2 + (+-2)^2 = (+-2)^2 + (+-1)^2.
    known = {"case": "r_2(5)", "expected": 8, "got": r2(5),
             "source": "Jacobi's two-square theorem r_2(n) = 4(d_1(n) - d_3(n)) (Hardy and "
                       "Wright, Thm 278); OEIS A004018: 1, 4, 4, 0, 4, 8, 0, ..."}

    # Hard corners: 3 and 7 are not sums of two squares; 2 and 8 are twice a square; 65 has
    # two essentially different representations, 1 + 64 and 16 + 49.
    corners = {"r2(3)=0": r2(3) == 0, "r2(7)=0": r2(7) == 0, "r2(2)=4": r2(2) == 4,
               "r2(8)=4": r2(8) == 4, "r2(65)=16": r2(65) == 16}
    print("corners", corners, flush=True)

    bad = [n for n in range(1, N + 1) if (r2(n) % 8 == 4) != twice_square(n)]
    if known["got"] != known["expected"] or not all(corners.values()):
        verdict = "INCONCLUSIVE"  # the instrument failed its own check
    else:
        verdict = "FAIL" if bad else "PASS"
    result = {
        "verdict": verdict,
        "params": {"tier": TIER, "N": N,
                   "claim": "r_2(n) = 4 mod 8 iff n is twice a perfect square, 1 <= n <= N"},
        "known_answer_check": known,
        "corners": corners,
        "n_with_r2_4_mod_8": sum(1 for n in range(1, N + 1) if r2(n) % 8 == 4),
        "counterexamples": bad[:20],
        "seconds": round(time.time() - t0, 2),
    }
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("checked 1..%d, counterexamples: %d" % (N, len(bad)), flush=True)
    print("verdict", verdict, flush=True)


if __name__ == "__main__":
    main()
