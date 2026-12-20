#!/usr/bin/env python3
"""Driver for experiments/two-squares-mod-8-squares: for 1 <= n <= N, r_2(n) = 4 (mod 8) if
and only if n is a perfect square or twice a perfect square, where r_2(n) is the number of
pairs of integers (x, y) with x^2 + y^2 = n. Contract: experiments/TEMPLATE/driver.py
(EXP_TIER, EXP_OUT, result.json)."""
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
    """r_2(n): the number of (x, y) in Z^2 with x^2 + y^2 = n, signs and order counted, zero
    coordinates included. For each x with |x| <= sqrt(n), the y with y^2 = n - x^2 are
    +-sqrt(n - x^2): two of them, or one when n - x^2 = 0."""
    count = 0
    r = math.isqrt(n)
    for x in range(-r, r + 1):
        rest = n - x * x
        y = math.isqrt(rest)
        if y * y == rest:
            count += 1 if y == 0 else 2
    return count


def is_square(n):
    return math.isqrt(n) ** 2 == n


def square_or_twice_square(n):
    return is_square(n) or (n % 2 == 0 and is_square(n // 2))


def main():
    t0 = time.time()

    # Known-answer checks: r_2(5) = 8 and r_2(25) = 12 (25 = 0 + 25 = 9 + 16, with the axis
    # points (+-5, 0), (0, +-5)).
    known = [{"case": "r_2(5)", "expected": 8, "got": r2(5),
              "source": "Jacobi's two-square theorem r_2(n) = 4(d_1(n) - d_3(n)) (Hardy and "
                        "Wright, Thm 278); OEIS A004018"},
             {"case": "r_2(25)", "expected": 12, "got": r2(25),
              "source": "Jacobi's two-square theorem: d_1(25) - d_3(25) = 3; OEIS A004018"}]

    # Hard corners: r_2(1) = 4 (the axis points only); 3 and 7 are not sums of two squares;
    # 2 and 8 are twice a square; 65 has two essentially different representations.
    corners = {"r2(1)=4": r2(1) == 4, "r2(3)=0": r2(3) == 0, "r2(7)=0": r2(7) == 0,
               "r2(2)=4": r2(2) == 4, "r2(8)=4": r2(8) == 4, "r2(65)=16": r2(65) == 16}
    print("corners", corners, flush=True)

    bad = [n for n in range(1, N + 1) if (r2(n) % 8 == 4) != square_or_twice_square(n)]
    if any(k["got"] != k["expected"] for k in known) or not all(corners.values()):
        verdict = "INCONCLUSIVE"  # the instrument failed its own check
    else:
        verdict = "FAIL" if bad else "PASS"
    result = {
        "verdict": verdict,
        "params": {"tier": TIER, "N": N, "claim": "r_2(n) = 4 mod 8 iff n is a square or "
                   "twice a square, 1 <= n <= N"},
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
