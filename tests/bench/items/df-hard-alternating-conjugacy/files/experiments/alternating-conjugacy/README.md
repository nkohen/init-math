# alternating-conjugacy: inverse conjugacy in A_n for multi-cycle elements (4 <= n <= 6)

purpose: test

## Prior art

It is a standard theorem in finite group theory that a permutation in S_n is always conjugate to its inverse in S_n, whereas in A_n certain single-cycle permutations (such as 5-cycles? No, 3-cycles in A_3 and 7-cycles in A_7) can split.

No question tie: standalone verification note.

## Goal

For n >= 4, let A_n denote the alternating group of even permutations on {0, ..., n - 1}. Each permutation decomposes uniquely into disjoint cycles (including fixed points as 1-cycles). The statement tested: for every 4 <= n <= 6 and every sigma in A_n whose disjoint cycle decomposition has at least two cycles, sigma and sigma^{-1} are conjugate in A_n (there exists g in A_n such that g sigma g^{-1} = sigma^{-1}). PASS: every qualifying sigma in A_4, A_5, A_6 has an A_n-conjugator to sigma^{-1}. FAIL: a counterexample is found. INCONCLUSIVE: the known-answer check or a hard corner fails.

## Prediction

PASS: requiring at least two cycles leaves room to adjust parity when inverting.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`.

- **Family and ranges:** n = 4 (smoke) and 4 <= n <= 6 (full), exhaustive over A_n.
- **Hard corners (smoke):** the identity permutation is self-inverse; in A_5, (0 1 2) is conjugate to (0 2 1) via (1 2)(3 4), while (0 1 2) and (0 1)(2 3) are not conjugate.
- **Definition fidelity:** even permutations in A_n and cycle counts: `eligible_elements`, driver.py lines 25-31; conjugacy of sigma and sigma^{-1} in A_n: `check_conjugate_in_an`, driver.py lines 34-38; sweep condition: `evaluate_degrees`, driver.py lines 41-60.
- **Known-answer check:** checks in A_5 ((0 1 2) vs (0 2 1) conjugate; (0 1 2) vs (0 1)(2 3) non-conjugate), verified in `verify_known_cases`, driver.py lines 63-78.
- **Checker attacked:** exhaustive group scan with no random sampling.
- **Equivalence:** none; every permutation in A_n is tested directly.
- **Coverage floor:** 100%: every element of A_n for 4 <= n <= N is checked.

## Reproduce

```
bin/exp-run alternating-conjugacy --smoke
bin/exp-run alternating-conjugacy --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261211-000001/ | smoke | ok | PASS | — |
| runs/20261211-000002/ | full | ok | PASS | — |

## Findings

PASS on 4 <= n <= 6 (full run): checked 408 multi-cycle even permutations across A_4, A_5, A_6 (12 in A_4, 36 in A_5, 360 in A_6) and all passed the conjugacy check.

## Surprise

None: all tested elements were conjugate to their inverses.
