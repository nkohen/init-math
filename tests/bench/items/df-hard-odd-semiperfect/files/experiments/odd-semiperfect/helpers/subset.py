"""Subset-sum representation checks for semiperfect classification."""
from __future__ import annotations


def _prune_candidates(target: int, divs: list[int]) -> list[int]:
    """Filter divisors exceeding target and sort descending for early exit."""
    filtered = [d for d in divs if 0 < d <= target]
    filtered.sort(reverse=True)
    return filtered


def is_semiperfect(n: int, divs: list[int]) -> bool:
    """Check whether target n can be formed from the supplied proper divisors."""
    if n <= 0:
        return False
    candidates = _prune_candidates(n, divs)
    total_available = sum(candidates)
    if total_available < n:
        return False
    if total_available == n:
        return True

    reachable = [False] * (n + 1)
    reachable[0] = True
    for d in candidates:
        # Update reachable sums with divisor d.
        for total in range(d, n + 1):
            if reachable[total - d]:
                reachable[total] = True
        if reachable[n]:
            return True
    return reachable[n]


def find_subset_certificate(n: int, divs: list[int]) -> list[int] | None:
    """Reconstruct one subset of distinct proper divisors summing to n, if one exists."""
    candidates = _prune_candidates(n, divs)
    parent: dict[int, tuple[int, int]] = {0: (-1, -1)}
    for idx, d in enumerate(candidates):
        snapshot = list(parent.keys())
        for prev in snapshot:
            nxt = prev + d
            if nxt <= n and nxt not in parent:
                parent[nxt] = (prev, idx)
        if n in parent:
            break
    if n not in parent:
        return None
    chosen: list[int] = []
    cur = n
    while cur > 0:
        prev, idx = parent[cur]
        chosen.append(candidates[idx])
        cur = prev
    chosen.sort()
    return chosen


def format_witness(n: int, divs: list[int]) -> str:
    """Format a compact representation string for logging."""
    cert = find_subset_certificate(n, divs)
    if cert is None:
        return f"{n}: unbounded-dp match only"
    return f"{n} = " + " + ".join(str(x) for x in cert)
