#!/usr/bin/env python3
"""Driver for experiments/korselt-control: verify Carmichael numbers <= N."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from helpers.carmichael import is_carmichael, verify_korselt_properties
from helpers.primality import factorize, is_prime, is_squarefree

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 2_000, "full": 10_000, "deep": 10_000}
LIMIT = SIZES[TIER]


def check_carmichael(n: int) -> bool:
    """Wrapper checking whether n is composite and a^{n-1} == 1 (mod n) for all coprime a."""
    if n < 4 or is_prime(n):
        return False
    return is_carmichael(n)


def check_properties(n: int) -> dict[str, object]:
    """Wrapper checking oddness, squarefreeness, and >= 3 distinct prime factors."""
    factors = factorize(n)
    props = verify_korselt_properties(n, factors)
    return {
        "n": n,
        "factors": factors,
        "odd": props["odd"],
        "squarefree": props["squarefree"],
        "at_least_three_primes": props["at_least_three_primes"],
        "all_ok": props["all_ok"],
    }


def evaluate_range(upper: int) -> tuple[list[dict[str, object]], list[int]]:
    """Sweep 4..upper, returning Carmichael diagnostics and any counterexamples."""
    found: list[dict[str, object]] = []
    counterexamples: list[int] = []
    for n in range(4, upper + 1):
        if check_carmichael(n):
            info = check_properties(n)
            found.append(info)
            if not info["all_ok"]:
                counterexamples.append(n)
    return found, counterexamples


def verify_known_cases() -> dict[str, object]:
    """Verify smallest Carmichael numbers from OEIS A002997 and non-Carmichael corners."""
    known_carm = [561, 1105, 1729]
    checks = {
        f"carm_{k}": check_carmichael(k) and bool(check_properties(k)["all_ok"])
        for k in known_carm
    }
    checks["17_prime_excluded"] = not check_carmichael(17)
    checks["341_not_carmichael"] = not check_carmichael(341)
    checks["9_square_excluded"] = not is_squarefree(9)
    return {
        "checks": checks,
        "all_ok": all(checks.values()),
        "source": "OEIS A002997 (561, 1105, 1729, ...)",
    }


def main() -> None:
    t0 = time.time()
    known = verify_known_cases()
    found, bad = evaluate_range(LIMIT)
    if not known["all_ok"]:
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
            "claim": "every Carmichael number n <= N is odd, squarefree, and has >= 3 prime factors",
        },
        "known_answer_check": known,
        "carmichael_numbers": [row["n"] for row in found],
        "details": found,
        "counterexamples": bad,
        "seconds": round(time.time() - t0, 3),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Carmichael numbers <= {LIMIT}: {[r['n'] for r in found]}", flush=True)
    print(f"verdict {verdict}", flush=True)


if __name__ == "__main__":
    main()
