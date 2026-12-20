"""Backtracking traversal helpers for spanning-cycle checks."""
from __future__ import annotations


def find_spanning_sequence(adj: dict[int, set[int]]) -> list[int] | None:
    """Search for a spanning vertex ordering starting from vertex 0."""
    n = len(adj)
    if n == 0:
        return []
    start = min(adj)
    visited = {start}
    path = [start]

    def dfs(curr: int, depth: int) -> bool:
        if depth == n:
            return True
        for nxt in sorted(adj[curr]):
            if nxt not in visited:
                visited.add(nxt)
                path.append(nxt)
                if dfs(nxt, depth + 1):
                    return True
                path.pop()
                visited.remove(nxt)
        return False

    if dfs(start, 1):
        return path
    return None


def has_spanning_cycle(adj: dict[int, set[int]]) -> bool:
    """Return True if the spanning-traversal search succeeds on adj."""
    if len(adj) < 3:
        return False
    return find_spanning_sequence(adj) is not None


def format_tour(adj: dict[int, set[int]]) -> str:
    """Format a compact vertex-sequence witness if one is found."""
    seq = find_spanning_sequence(adj)
    if seq is None:
        return "none"
    return " -> ".join(str(v) for v in seq)
