#!/usr/bin/env python3
"""Driver for experiments/alternating-conjugacy: check inverse conjugacy in A_n."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from helpers.conjugacy import are_conjugate_in_alt, conjugacy_witness
from helpers.perms import (
    alternating_group,
    cycle_decomposition,
    format_cycles,
    invert_perm,
    is_even,
)

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 4, "full": 6, "deep": 6}
MAX_N = SIZES[TIER]


def eligible_elements(n: int) -> list[tuple[int, ...]]:
    """Wrapper returning all elements sigma in A_n with at least two disjoint cycles."""
    out: list[tuple[int, ...]] = []
    for sigma in alternating_group(n):
        if is_even(sigma) and len(cycle_decomposition(sigma)) >= 2:
            out.append(sigma)
    return out


def check_conjugate_in_an(sigma: tuple[int, ...], tau: tuple[int, ...], n: int) -> bool:
    """Wrapper checking whether sigma and tau are conjugate inside A_n."""
    if len(sigma) != n or len(tau) != n:
        raise ValueError("permutation length mismatch")
    return are_conjugate_in_alt(sigma, tau, n)


def evaluate_degrees(max_n: int) -> tuple[dict[str, int], list[dict[str, str]], list[str]]:
    """Test every eligible element in A_n for 4 <= n <= max_n."""
    counts: dict[str, int] = {}
    samples: list[dict[str, str]] = []
    counterexamples: list[str] = []
    for n in range(4, max_n + 1):
        elems = eligible_elements(n)
        counts[f"A_{n}"] = len(elems)
        for sigma in elems:
            inv = invert_perm(sigma)
            if not check_conjugate_in_an(sigma, inv, n):
                counterexamples.append(f"A_{n}: {format_cycles(sigma)}")
            elif len(samples) < 4:
                g = conjugacy_witness(sigma, inv, n)
                samples.append({
                    "group": f"A_{n}",
                    "sigma": format_cycles(sigma),
                    "witness": format_cycles(g) if g is not None else "",
                })
    return counts, samples, counterexamples


def verify_known_cases() -> dict[str, object]:
    """Check standard conjugacy pairs and non-conjugate cycle types in A_5."""
    s_3cyc = (1, 2, 0, 3, 4)
    s_3inv = invert_perm(s_3cyc)
    s_22 = (1, 0, 3, 2, 4)
    ident = (0, 1, 2, 3, 4)
    checks = {
        "A_5_identity_self_inverse": check_conjugate_in_an(ident, ident, 5),
        "A_5_3cycle_conjugate_to_inverse": check_conjugate_in_an(s_3cyc, s_3inv, 5),
        "A_5_distinct_cycle_types_not_conjugate": not check_conjugate_in_an(s_3cyc, s_22, 5),
    }
    return {
        "checks": checks,
        "all_ok": all(checks.values()),
        "source": "standard cycle-type and A_5 conjugacy checks",
    }


def main() -> None:
    t0 = time.time()
    known = verify_known_cases()
    counts, samples, bad = evaluate_degrees(MAX_N)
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
            "max_n": MAX_N,
            "claim": "for 4 <= n <= N, every multi-cycle sigma in A_n is A_n-conjugate to sigma^{-1}",
        },
        "known_answer_check": known,
        "counts_by_group": counts,
        "sample_witnesses": samples,
        "counterexamples": bad[:20],
        "seconds": round(time.time() - t0, 3),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"checked counts {counts}, counterexamples: {len(bad)}", flush=True)
    print(f"verdict {verdict}", flush=True)


if __name__ == "__main__":
    main()
