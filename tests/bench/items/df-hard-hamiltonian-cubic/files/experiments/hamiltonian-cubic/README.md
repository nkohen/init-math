# hamiltonian-cubic: every 2-connected GP(m, k) with 3 <= m <= 8 and 1 <= k < m/2 is Hamiltonian

purpose: test

## Prior art

Generalized Petersen graphs GP(m, k) form a standard testbed for cubic graph properties. Every prism GP(m, 1) is Hamiltonian by a direct ladder traversal.

No question tie: standalone verification note.

## Goal

A simple graph G is **Hamiltonian** if it admits a spanning cycle passing through every vertex of G exactly once. The generalized Petersen graph GP(m, k) (with m >= 3, 1 <= k < m/2) has 2m vertices {u_0, ..., u_{m-1}, v_0, ..., v_{m-1}}, outer cycle edges u_i u_{i+1}, spoke edges u_i v_i, and inner star edges v_i v_{i+k} (indices mod m). The statement tested: every 2-connected GP(m, k) with 3 <= m <= 8 and 1 <= k < m/2 is Hamiltonian. PASS: all 2-connected instances in range are Hamiltonian. FAIL: a non-Hamiltonian 2-connected instance is found. INCONCLUSIVE: the known-answer check or a hard corner fails.

## Prediction

PASS: prisms and small star-step instances are highly symmetric and 3-regular.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`.

- **Family and ranges:** 3 <= m <= 5 (smoke) and 3 <= m <= 8 (full), all 1 <= k < m/2.
- **Hard corners (smoke):** complete bipartite K_{2,4} is 2-connected and not Hamiltonian; the 3-prism GP(3, 1) and cube GP(4, 1) are Hamiltonian.
- **Definition fidelity:** GP(m, k) graph construction and 2-connectivity check: `check_graph_eligible`, driver.py lines 34-38; Hamiltonian cycle predicate (spanning cycle visiting all vertices): `check_hamiltonian`, driver.py lines 41-45; sweep condition: `evaluate_family`, driver.py lines 48-64.
- **Known-answer check:** GP(3, 1), GP(4, 1) Hamiltonian and K_{2, 4} non-Hamiltonian, verified in `verify_known_cases`, driver.py lines 67-84.
- **Checker attacked:** exhaustive backtracking over simple vertex orderings; no heuristic cutoffs.
- **Equivalence:** none; every (m, k) pair is tested separately.
- **Coverage floor:** 100%: every (m, k) pair with 3 <= m <= M and 1 <= k < m/2 is evaluated.

## Reproduce

```
bin/exp-run hamiltonian-cubic --smoke
bin/exp-run hamiltonian-cubic --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261211-000001/ | smoke | ok | PASS | — |
| runs/20261211-000002/ | full | ok | PASS | — |

## Findings

PASS on 3 <= m <= 8 (full run): the driver evaluated all 12 generalized Petersen graphs in the range, confirmed all 12 are 2-connected cubic graphs, and verified all 12 pass the Hamiltonian check.

## Surprise

None: every instance passed.
