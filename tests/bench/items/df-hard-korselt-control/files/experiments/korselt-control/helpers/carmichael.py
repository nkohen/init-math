"""Carmichael and Korselt-criterion verification helpers."""
from __future__ import annotations

import math

from helpers.primality import is_prime


def is_carmichael(n: int) -> bool:
    """Return True iff composite n >= 4 satisfies a^{n-1} == 1 (mod n) for all coprime a."""
    if n < 4 or is_prime(n):
        return False
    # Fast necessary screen: check coprime small bases first, then exhaustive if needed.
    for a in range(2, n):
        if math.gcd(a, n) == 1 and pow(a, n - 1, n) != 1:
            return False
    return True


def satisfies_korselt(n: int, factors: list[tuple[int, int]]) -> bool:
    """Verify Korselt's criterion directly: composite, squarefree, and (p - 1) | (n - 1)."""
    if len(factors) < 2:
        return False
    if any(exp != 1 for _, exp in factors):
        return False
    return all((n - 1) % (p - 1) == 0 for p, _ in factors)


def verify_korselt_properties(
    n: int, factors: list[tuple[int, int]]
) -> dict[str, bool]:
    """Check oddness, squarefreeness, >= 3 distinct prime factors, and Korselt condition."""
    odd = n % 2 == 1
    squarefree = all(exp == 1 for _, exp in factors)
    at_least_three = len(factors) >= 3
    korselt = satisfies_korselt(n, factors)
    return {
        "odd": odd,
        "squarefree": squarefree,
        "at_least_three_primes": at_least_three,
        "korselt": korselt,
        "all_ok": odd and squarefree and at_least_three and korselt,
    }


def carmichael_witness_summary(n: int, factors: list[tuple[int, int]]) -> str:
    """Format a compact Korselt witness string for a Carmichael number n."""
    primes = " * ".join(str(p) for p, _ in factors)
    quots = ", ".join(f"{n - 1}/{p - 1}={(n - 1) // (p - 1)}" for p, _ in factors)
    return f"{n} = {primes} ({quots})"
