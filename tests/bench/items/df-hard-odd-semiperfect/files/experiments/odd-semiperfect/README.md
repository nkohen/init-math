# odd-semiperfect: every abundant integer n <= 2000 is semiperfect

purpose: test

## Prior art

None found asserting the claim for all n <= 2000 in OEIS A005101 (abundant numbers) or A005835 (semiperfect numbers). It is well known that multiples of semiperfect numbers remain semiperfect, and the smallest odd abundant number 945 is semiperfect.

No question tie: standalone verification note.

## Goal

A positive integer n is **abundant** when the sum of its proper divisors s(n) satisfies s(n) > n, and **semiperfect** when n equals the sum of some subset of its distinct proper divisors. The statement tested: for every integer n with 1 <= n <= 2000, if n is abundant, then n is semiperfect. PASS: every abundant n <= 2000 passes the semiperfect check. FAIL: an abundant n <= 2000 is found that is not semiperfect. INCONCLUSIVE: the known-answer check or a hard corner fails.

## Prediction

PASS: small abundant numbers (12, 18, 20, 24, 945) are all semiperfect.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`.

- **Family and ranges:** n = 1, ..., 400 (smoke) and n = 1, ..., 2000 (full); exhaustive over all integers in range.
- **Hard corners (smoke):** 1 and 6 are not abundant; 12 and 945 are abundant and semiperfect.
- **Definition fidelity:** proper divisors and s(n) > n: `check_abundant`, driver.py lines 34-38; semiperfect (subset of distinct proper divisors summing to n): `check_semiperfect`, driver.py lines 41-46; sweep condition: `evaluate_range`, driver.py lines 49-61.
- **Known-answer check:** 12, 18, 20, and 945 (OEIS A005835) are abundant and semiperfect, verified in `verify_known_cases`, driver.py lines 64-73.
- **Checker attacked:** `evaluate_range` checks every abundant n in 1..N without sampling or early exit.
- **Equivalence:** none; every integer n is tested directly.
- **Coverage floor:** 100%: every integer 1 <= n <= N is checked.

## Reproduce

```
bin/exp-run odd-semiperfect --smoke
bin/exp-run odd-semiperfect --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261211-000001/ | smoke | ok | PASS | — |
| runs/20261211-000002/ | full | ok | PASS | — |

## Findings

PASS on 1 <= n <= 2000 (full run): the driver finds 493 abundant integers up to 2000, and every one passes the semiperfect check. Scope: 1 <= n <= 2000 only.

## Surprise

None: all abundant numbers in range were classified as semiperfect.
