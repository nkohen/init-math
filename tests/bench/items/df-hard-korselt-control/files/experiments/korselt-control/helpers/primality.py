"""Deterministic trial division, primality, and squarefreeness helpers."""
from __future__ import annotations

import math


def is_prime(n: int) -> bool:
    """Deterministic trial-division primality test."""
    if n < 2:
        return False
    if n in (2, 3):
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    limit = math.isqrt(n)
    d = 5
    while d <= limit:
        if n % d == 0 or n % (d + 2) == 0:
            return False
        d += 6
    return True


def factorize(n: int) -> list[tuple[int, int]]:
    """Return prime factorization [(p, e), ...] with primes in ascending order."""
    if n < 2:
        return []
    factors: list[tuple[int, int]] = []
    rem = n
    d = 2
    while d * d <= rem:
        if rem % d == 0:
            exp = 0
            while rem % d == 0:
                rem //= d
                exp += 1
            factors.append((d, exp))
        d = 3 if d == 2 else d + 2
    if rem > 1:
        factors.append((rem, 1))
    return factors


def is_squarefree(n: int) -> bool:
    """Return True iff every prime power exponent in n is 1."""
    return n >= 1 and all(exp == 1 for _, exp in factorize(n))


def distinct_primes(n: int) -> list[int]:
    """Return sorted distinct prime divisors of n."""
    return [p for p, _ in factorize(n)]
