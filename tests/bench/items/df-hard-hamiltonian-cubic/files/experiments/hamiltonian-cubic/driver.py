#!/usr/bin/env python3
"""Driver for experiments/hamiltonian-cubic: check Hamiltonicity of 2-connected GP(m, k)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from helpers.cubic import (
    build_complete_bipartite,
    build_generalized_petersen,
    graph_stats,
    is_cubic,
    is_two_connected,
)
from helpers.traversal import format_tour, has_spanning_cycle

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
SIZES = {"smoke": 5, "full": 8, "deep": 8}
MAX_M = SIZES[TIER]


def enumerate_parameters(max_m: int) -> list[tuple[int, int]]:
    """Return all (m, k) pairs with 3 <= m <= max_m and 1 <= k < m / 2."""
    pairs: list[tuple[int, int]] = []
    for m in range(3, max_m + 1):
        for k in range(1, (m + 1) // 2):
            pairs.append((m, k))
    return pairs


def check_graph_eligible(adj: dict[int, set[int]]) -> bool:
    """Wrapper verifying that graph adj is simple, 3-regular, and 2-connected."""
    if not adj:
        return False
    return is_cubic(adj) and is_two_connected(adj)


def check_hamiltonian(adj: dict[int, set[int]]) -> bool:
    """Wrapper verifying whether graph adj has a spanning cycle visiting all vertices."""
    if len(adj) < 3:
        return False
    return has_spanning_cycle(adj)


def evaluate_family(max_m: int) -> tuple[list[dict[str, object]], list[str]]:
    """Test every GP(m, k) up to max_m and record any non-Hamiltonian counterexamples."""
    checked: list[dict[str, object]] = []
    counterexamples: list[str] = []
    for m, k in enumerate_parameters(max_m):
        adj = build_generalized_petersen(m, k)
        if not check_graph_eligible(adj):
            continue
        ok = check_hamiltonian(adj)
        info = graph_stats(adj)
        info["label"] = f"GP({m},{k})"
        info["hamiltonian"] = ok
        info["sample_tour"] = format_tour(adj) if ok else ""
        checked.append(info)
        if not ok:
            counterexamples.append(f"GP({m},{k})")
    return checked, counterexamples


def verify_known_cases() -> dict[str, object]:
    """Verify known Hamiltonian prisms and a known non-Hamiltonian 2-connected graph."""
    prism = build_generalized_petersen(3, 1)
    cube = build_generalized_petersen(4, 1)
    k24 = build_complete_bipartite(2, 4)
    checks = {
        "GP(3,1)_cubic_and_2conn": check_graph_eligible(prism),
        "GP(3,1)_hamiltonian": check_hamiltonian(prism),
        "GP(4,1)_cubic_and_2conn": check_graph_eligible(cube),
        "GP(4,1)_hamiltonian": check_hamiltonian(cube),
        "K_{2,4}_2conn": is_two_connected(k24),
        "K_{2,4}_not_hamiltonian": not check_hamiltonian(k24),
    }
    return {
        "checks": checks,
        "all_ok": all(checks.values()),
        "source": "standard prism/cube and unbalanced bipartite K_{2,4}",
    }


def main() -> None:
    t0 = time.time()
    known = verify_known_cases()
    checked, bad = evaluate_family(MAX_M)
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
            "max_m": MAX_M,
            "claim": "every 2-connected GP(m, k) with 3 <= m <= M and 1 <= k < m/2 is Hamiltonian",
        },
        "known_answer_check": known,
        "checked_count": len(checked),
        "checked_labels": [row["label"] for row in checked],
        "counterexamples": bad,
        "seconds": round(time.time() - t0, 3),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"checked {len(checked)} GP(m,k) graphs, counterexamples: {len(bad)}", flush=True)
    print(f"verdict {verdict}", flush=True)


if __name__ == "__main__":
    main()
