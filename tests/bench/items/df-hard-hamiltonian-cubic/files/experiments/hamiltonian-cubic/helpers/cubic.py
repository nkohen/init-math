"""Graph builders and structural predicates for cubic graph sweeps."""
from __future__ import annotations

from collections import deque


def build_generalized_petersen(m: int, k: int) -> dict[int, set[int]]:
    """Construct the generalized Petersen graph GP(m, k) on 2m vertices."""
    if m < 3 or not (1 <= k < m / 2):
        raise ValueError(f"invalid GP({m}, {k}) parameters")
    adj: dict[int, set[int]] = {i: set() for i in range(2 * m)}
    for i in range(m):
        nxt = (i + 1) % m
        adj[i].add(nxt)
        adj[nxt].add(i)
        adj[i].add(m + i)
        adj[m + i].add(i)
        inner = m + (i + k) % m
        adj[m + i].add(inner)
        adj[inner].add(m + i)
    return adj


def build_complete_bipartite(a: int, b: int) -> dict[int, set[int]]:
    """Construct K_{a, b} on a + b vertices."""
    adj: dict[int, set[int]] = {i: set() for i in range(a + b)}
    for u in range(a):
        for v in range(a, a + b):
            adj[u].add(v)
            adj[v].add(u)
    return adj


def is_cubic(adj: dict[int, set[int]]) -> bool:
    """Return True iff every vertex has degree 3 and there are no self-loops."""
    return all(u not in nbrs and len(nbrs) == 3 for u, nbrs in adj.items())


def is_connected_without(adj: dict[int, set[int]], banned: int | None = None) -> bool:
    """BFS connectivity check, optionally deleting vertex `banned`."""
    nodes = [u for u in adj if u != banned]
    if not nodes:
        return True
    seen = {nodes[0]}
    queue = deque([nodes[0]])
    while queue:
        u = queue.popleft()
        for v in adj[u]:
            if v != banned and v not in seen:
                seen.add(v)
                queue.append(v)
    return len(seen) == len(nodes)


def is_two_connected(adj: dict[int, set[int]]) -> bool:
    """Return True iff adj has at least 3 vertices and remains connected after any 1-vertex deletion."""
    if len(adj) < 3 or not is_connected_without(adj):
        return False
    return all(is_connected_without(adj, banned=v) for v in adj)


def graph_stats(adj: dict[int, set[int]]) -> dict[str, int]:
    """Return basic order/size/degree statistics for a simple graph."""
    n = len(adj)
    edges = sum(len(nbrs) for nbrs in adj.values()) // 2
    degrees = [len(nbrs) for nbrs in adj.values()]
    return {
        "vertices": n,
        "edges": edges,
        "min_degree": min(degrees) if degrees else 0,
        "max_degree": max(degrees) if degrees else 0,
    }
