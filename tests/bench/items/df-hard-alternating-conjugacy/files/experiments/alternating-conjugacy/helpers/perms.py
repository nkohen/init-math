"""Symmetric and alternating group primitives."""
from __future__ import annotations

import itertools


def all_permutations(n: int) -> list[tuple[int, ...]]:
    """Return every permutation in S_n in lexicographic order."""
    return list(itertools.permutations(range(n)))


def cycle_decomposition(p: tuple[int, ...]) -> list[tuple[int, ...]]:
    """Decompose permutation p into disjoint cycles, including 1-cycles."""
    n = len(p)
    seen = [False] * n
    cycles: list[tuple[int, ...]] = []
    for start in range(n):
        if not seen[start]:
            cyc: list[int] = []
            cur = start
            while not seen[cur]:
                seen[cur] = True
                cyc.append(cur)
                cur = p[cur]
            cycles.append(tuple(cyc))
    return cycles


def is_even(p: tuple[int, ...]) -> bool:
    """Return True iff permutation p is even (number of transpositions is even)."""
    cycles = cycle_decomposition(p)
    transpositions = sum(len(c) - 1 for c in cycles)
    return transpositions % 2 == 0


def alternating_group(n: int) -> list[tuple[int, ...]]:
    """Return all even permutations in A_n."""
    return [p for p in all_permutations(n) if is_even(p)]


def invert_perm(p: tuple[int, ...]) -> tuple[int, ...]:
    """Return the group inverse p^{-1}."""
    inv = [0] * len(p)
    for i, img in enumerate(p):
        inv[img] = i
    return tuple(inv)


def compose_perm(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
    """Return composition a o b (i -> a[b[i]])."""
    return tuple(a[b[i]] for i in range(len(a)))


def conjugate_perm(g: tuple[int, ...], sigma: tuple[int, ...]) -> tuple[int, ...]:
    """Return g sigma g^{-1}."""
    return compose_perm(g, compose_perm(sigma, invert_perm(g)))


def format_cycles(p: tuple[int, ...]) -> str:
    """Format disjoint cycles for readable diagnostics."""
    return "".join("(" + " ".join(str(x) for x in c) + ")" for c in cycle_decomposition(p))
