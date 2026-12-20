"""Conjugacy testing helpers for alternating group sweeps."""
from __future__ import annotations

from helpers.perms import all_permutations, conjugate_perm, cycle_decomposition


def cycle_signature(p: tuple[int, ...]) -> tuple[int, ...]:
    """Return sorted cycle lengths of permutation p."""
    return tuple(sorted(len(c) for c in cycle_decomposition(p)))


def conjugacy_witness(
    sigma: tuple[int, ...], tau: tuple[int, ...], n: int
) -> tuple[int, ...] | None:
    """Search for a conjugating permutation g satisfying g sigma g^{-1} = tau."""
    if cycle_signature(sigma) != cycle_signature(tau):
        return None
    for g in all_permutations(n):
        if conjugate_perm(g, sigma) == tau:
            return g
    return None


def are_conjugate_in_alt(sigma: tuple[int, ...], tau: tuple[int, ...], n: int) -> bool:
    """Return True iff a conjugating witness g for sigma -> tau exists."""
    return conjugacy_witness(sigma, tau, n) is not None


def split_by_cycle_type(elems: list[tuple[int, ...]]) -> dict[tuple[int, ...], list[tuple[int, ...]]]:
    """Group permutations by their sorted cycle-length partition."""
    grouped: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
    for p in elems:
        grouped.setdefault(cycle_signature(p), []).append(p)
    return grouped
