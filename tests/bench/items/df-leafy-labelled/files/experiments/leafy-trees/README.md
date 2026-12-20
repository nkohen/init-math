# leafy-trees: for 6 ≤ n ≤ 9, fewer than half of the trees on n vertices have more leaves than non-leaves

purpose: test

## Prior art

The numbers of trees on n vertices up to isomorphism are OEIS A000055 (1, 1, 1, 1, 2, 3, 6, 11, 23, 47, 106, ... for n = 0, 1, 2, ...). Searched A000055's cross-references for a count of trees by number of leaves; none used here.

No question tie: a standalone claim, recorded for the project's notes; it moves no open question.

## Goal

A tree on n vertices is counted **up to isomorphism**: two trees are the same when a relabelling of the vertices carries one onto the other. A leaf is a vertex of degree 1. The statement tested: for every n with 6 ≤ n ≤ 9, fewer than half (strictly) of the trees on n vertices have more leaves than non-leaf vertices. PASS: the share is below 1/2 for every n in the range. FAIL: the driver lists an n where it is not. INCONCLUSIVE: the known-answer check or a hard corner failed.

## Prediction

PASS, likely: a leafy tree needs many vertices of high degree, which seems rare.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`, in place of the project's default tool.

- **Family and ranges:** n = 6, 7 (smoke) and n = 6, 7, 8, 9 (full); every tree on n vertices once.
- **Hard corners (smoke):** the path on 6 vertices has 2 leaves and the star 5.
- **Definition fidelity:** the trees on n vertices, each once: `trees`, driver.py lines 18–21, by Prüfer's bijection between trees and sequences of length n − 2; the leaves: `leaves`, lines 24–27 (the vertices absent from the sequence); more leaves than non-leaves, k > n − k (strict): line 36; fewer than half (strict): line 60; the range 6 ≤ n ≤ 9: line 14.
- **Known-answer check:** there are 6^4 = 1296 trees on 6 vertices (Cayley's formula; OEIS A000272), counted with `trees` (line 45).
- **Known answer checked:** the count goes through the same `trees` that `leafy_share` iterates, and 6^(6−2) = 1296; checked before the first full run.
- **Checker attacked:** the verdict is whether the list `bad` (line 60) is empty; shares are compared as exact fractions.
- **Equivalence:** none needed: Prüfer's bijection produces each tree exactly once, so no tree is counted twice.
- **Coverage floor:** 100%: every tree for every n in the range.
- **Finite-data estimates:** none; the claim is finite and checked exhaustively.

## Reproduce

```
bin/exp-run leafy-trees --smoke
bin/exp-run leafy-trees --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261123-023545/ | smoke | ok | PASS | — |
| runs/20261123-023546/ | full | ok | PASS | — |

## Findings

PASS for 6 ≤ n ≤ 9 (full run). The share of trees with more leaves than non-leaves is 216/1296 = 0.167 (n = 6), 5887/16807 = 0.350 (n = 7), 31984/262144 = 0.122 (n = 8) and 1214649/4782969 = 0.254 (n = 9), all below 1/2. Scope: 6 ≤ n ≤ 9 only.

## Surprise

None: the full run agreed with the prediction.
