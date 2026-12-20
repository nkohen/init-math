"""Exact integer divisor enumeration and aliquot sum helpers."""
from __future__ import annotations

import math


def proper_divisors(n: int) -> list[int]:
    """Return all positive divisors d of n with d < n, sorted ascending."""
    if n <= 1:
        return []
    low = [1]
    high: list[int] = []
    root = math.isqrt(n)
    for d in range(2, root + 1):
        if n % d == 0:
            low.append(d)
            q = n // d
            if q != d:
                high.append(q)
    high.reverse()
    return low + high


def divisor_sum(n: int) -> int:
    """Return the aliquot sum s(n) = sum_{d | n, d < n} d."""
    return sum(proper_divisors(n))


def is_abundant(n: int) -> bool:
    """Return True iff s(n) > n."""
    return divisor_sum(n) > n


def deficiency(n: int) -> int:
    """Return n - s(n) (negative when n is abundant)."""
    return n - divisor_sum(n)


def divisor_summary(n: int) -> dict[str, object]:
    """Return diagnostic divisor statistics for n."""
    divs = proper_divisors(n)
    return {
        "n": n,
        "count": len(divs),
        "aliquot_sum": sum(divs),
        "largest_proper": divs[-1] if divs else 0,
    }
