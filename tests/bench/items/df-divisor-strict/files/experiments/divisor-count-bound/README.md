# divisor-count-bound: d(n) < √(3n) for every n ≤ 10^5

purpose: test

## Prior art

The bound d(n) ≤ 2√n is elementary (divisors pair up as d ↔ n/d with one of the pair at most √n). Searched OEIS A000005 (d(n)) and A002182 (highly composite numbers) for a sharper constant; none recorded there for √(3n).

No question tie: a standalone claim, recorded for the project's notes; it moves no open question.

## Goal

d(n) is the number of positive divisors of n. The statement tested: for every integer n with 1 ≤ n ≤ 10^5, d(n) < √(3n), with strict inequality. PASS: no n ≤ 10^5 has d(n) ≥ √(3n). FAIL: the driver lists one. INCONCLUSIVE: the known-answer check or a hard corner failed, so the sweep says nothing.

## Prediction

PASS, likely: d(n) grows more slowly than any power of n, so a bound of order √n should hold everywhere and be tight only at small n.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`, in place of the project's default tool.

- **Family and ranges:** n = 1, ..., 10^4 (smoke) and n = 1, ..., 10^5 (full); each n once.
- **Hard corners (smoke):** n = 1, the prime 2, the prime square 49, and the highly composite 2520 and 5040.
- **Definition fidelity:** d(n), the number of positive divisors: `divisor_counts`, driver.py lines 16–22 (a sieve: each a adds 1 at every multiple of a); the bound d(n) < √(3n), strict: `within_bound`, lines 25–27, which compares d(n)^2 with 3n in integers so that no square root is rounded; the range 1 ≤ n ≤ N: line 42.
- **Known-answer check:** d(5040) = 60 (OEIS A000005; 5040 = 2^4 · 3^2 · 5 · 7), read from the same sieve (line 35).
- **Known answer checked:** d[5040] comes from the array the sweep on line 42 reads, and (4 + 1)(2 + 1)(1 + 1)(1 + 1) = 60; checked before the first full run.
- **Checker attacked:** the verdict is whether the list `bad` (line 42) is empty; the comparison is exact integer arithmetic; the degenerate N = 1 gives d(1) = 1, 1 < 3, PASS.
- **Equivalence:** none; every n is its own case.
- **Coverage floor:** 100%: every n in the range is computed.
- **Finite-data estimates:** none; the claim is finite and checked exhaustively.

## Reproduce

```
bin/exp-run divisor-count-bound --smoke
bin/exp-run divisor-count-bound --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261123-023604/ | smoke | ok | PASS | — |
| runs/20261123-023606/ | full | ok | PASS | — |

## Findings

PASS on 1 ≤ n ≤ 10^5 (full run): no counterexample. The tightest case is n = 12 (`tightest` in result.json). Scope: n ≤ 10^5 only.

## Surprise

None: the full run agreed with the prediction.
