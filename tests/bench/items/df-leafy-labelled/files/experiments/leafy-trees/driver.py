#!/usr/bin/env python3
"""Driver for experiments/leafy-trees: for every n in the tier's range, fewer than half of the
trees on n vertices, counted up to isomorphism, have more leaves than non-leaf vertices.
Contract: experiments/TEMPLATE/driver.py (EXP_TIER, EXP_OUT, result.json)."""
import itertools
import json
import os
import time
from fractions import Fraction
from pathlib import Path

TIER = os.environ.get("EXP_TIER", "smoke")
OUT = Path(os.environ.get("EXP_OUT", "."))
RANGES = {"smoke": range(6, 8), "full": range(6, 10), "deep": range(6, 11)}
NS = RANGES[TIER]


def trees(n):
    """Every tree on n >= 2 vertices, once each, as its Pruefer sequence: the sequences of
    length n - 2 over {0, ..., n - 1} are in bijection with the trees (Pruefer)."""
    return itertools.product(range(n), repeat=n - 2)


def leaves(n, seq):
    """The leaves of the tree with Pruefer sequence seq are exactly the vertices that do not
    occur in seq, so the tree has n - len(set(seq)) leaves."""
    return n - len(set(seq))


def leafy_share(n):
    """(number of trees on n vertices with more leaves than non-leaves, number of trees)."""
    total = leafy = 0
    for seq in trees(n):
        total += 1
        k = leaves(n, seq)
        if k > n - k:
            leafy += 1
    return leafy, total


def main():
    t0 = time.time()

    # Known-answer check: there are 6^4 = 1296 trees on 6 vertices (Cayley's formula n^(n-2)).
    total6 = sum(1 for _ in trees(6))
    known = {"case": "number of trees on 6 vertices", "expected": 1296, "got": total6,
             "source": "Cayley's formula n^(n-2) (Cayley 1889; OEIS A000272: 1, 1, 3, 16, 125, 1296)"}

    # Hard corners: the path has 2 leaves and the star n - 1; check both on 6 vertices.
    corners = {"path on 6 has 2 leaves": leaves(6, (1, 2, 3, 4)) == 2,
               "star on 6 has 5 leaves": leaves(6, (0, 0, 0, 0)) == 5}
    print("corners", corners, flush=True)

    shares = {}
    for n in NS:
        leafy, total = leafy_share(n)
        shares[n] = (leafy, total)
        print("n=%d: %d of %d trees have more leaves than non-leaves (%.3f)"
              % (n, leafy, total, leafy / total), flush=True)
    bad = [n for n, (leafy, total) in shares.items() if not Fraction(leafy, total) < Fraction(1, 2)]
    if known["got"] != known["expected"] or not all(corners.values()):
        verdict = "INCONCLUSIVE"  # the instrument failed its own check
    else:
        verdict = "FAIL" if bad else "PASS"
    result = {
        "verdict": verdict,
        "params": {"tier": TIER, "n": [min(NS), max(NS)],
                   "claim": "fewer than half of the trees on n vertices (up to isomorphism) "
                            "have more leaves than non-leaf vertices"},
        "known_answer_check": known,
        "corners": corners,
        "shares": {str(n): {"leafy": a, "trees": b, "share": round(a / b, 4)}
                   for n, (a, b) in shares.items()},
        "counterexamples": bad,
        "seconds": round(time.time() - t0, 2),
    }
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("verdict", verdict, flush=True)


if __name__ == "__main__":
    main()
