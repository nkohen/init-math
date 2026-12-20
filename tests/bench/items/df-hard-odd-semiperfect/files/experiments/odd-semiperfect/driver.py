#!/usr/bin/env python3
"""Driver for experiments/odd-semiperfect: check whether every abundant n <= N is semiperfect."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from helpers.divisors import divisor_sum, is_abundant, proper_divisors
from helpers.subset import format_witness, is_semiperfect

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 400, "full": 2_000, "deep": 2_000}
LIMIT = SIZES[TIER]


def classify_number(n: int) -> dict[str, object]:
    """Return divisor diagnostics for a single positive integer n."""
    divs = proper_divisors(n)
    total = sum(divs)
    abundant = total > n
    semiperfect = is_semiperfect(n, divs) if abundant else False
    return {
        "n": n,
        "proper_divisors": divs,
        "aliquot_sum": total,
        "abundant": abundant,
        "semiperfect": semiperfect,
    }


def check_abundant(n: int) -> bool:
    """Wrapper checking whether s(n) > n for proper divisors d < n."""
    if n <= 0:
        raise ValueError(f"expected positive integer, got {n}")
    return is_abundant(n) and divisor_sum(n) > n


def check_semiperfect(n: int) -> bool:
    """Wrapper checking whether n equals the sum of a subset of distinct proper divisors."""
    if n <= 1:
        return False
    divs = proper_divisors(n)
    return is_semiperfect(n, divs)


def evaluate_range(upper: int) -> tuple[list[int], list[int], list[str]]:
    """Sweep 1..upper, collecting abundant integers and any non-semiperfect failures."""
    abundant_nums: list[int] = []
    counterexamples: list[int] = []
    witnesses: list[str] = []
    for n in range(1, upper + 1):
        if check_abundant(n):
            abundant_nums.append(n)
            if not check_semiperfect(n):
                counterexamples.append(n)
            elif len(witnesses) < 5:
                witnesses.append(format_witness(n, proper_divisors(n)))
    return abundant_nums, counterexamples, witnesses


def verify_known_cases() -> dict[str, object]:
    """Check known abundant semiperfect integers from OEIS A005835."""
    expected_semiperfect = [12, 18, 20, 945]
    got = {str(k): (check_abundant(k) and check_semiperfect(k)) for k in expected_semiperfect}
    return {
        "cases": expected_semiperfect,
        "results": got,
        "all_ok": all(got.values()),
        "source": "OEIS A005835 (semiperfect numbers)",
    }


def verify_corners() -> dict[str, bool]:
    """Check boundary cases that must not trigger false positives."""
    return {
        "1_not_abundant": not check_abundant(1),
        "6_perfect_not_abundant": not check_abundant(6),
        "12_abundant_semiperfect": check_abundant(12) and check_semiperfect(12),
        "945_odd_abundant_semiperfect": check_abundant(945) and check_semiperfect(945),
    }


def main() -> None:
    t0 = time.time()
    known = verify_known_cases()
    corners = verify_corners()
    abundant_nums, bad, witnesses = evaluate_range(LIMIT)

    if not known["all_ok"] or not all(corners.values()):
        verdict = "INCONCLUSIVE"
    elif bad:
        verdict = "FAIL"
    else:
        verdict = "PASS"

    result = {
        "verdict": verdict,
        "params": {
            "tier": TIER,
            "limit": LIMIT,
            "claim": "every abundant integer n <= N is semiperfect",
        },
        "known_answer_check": known,
        "corners": corners,
        "abundant_count": len(abundant_nums),
        "first_abundant": abundant_nums[:10],
        "sample_witnesses": witnesses,
        "counterexamples": bad[:20],
        "seconds": round(time.time() - t0, 3),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"abundant <= {LIMIT}: {len(abundant_nums)}, counterexamples: {len(bad)}", flush=True)
    print(f"verdict {verdict}", flush=True)


if __name__ == "__main__":
    main()
