# abundant-not-3: every abundant n ≤ 10^4 not divisible by 3 is divisible by 4

purpose: test

## Prior art

None found for this statement. Searched: OEIS A005101 (abundant numbers) and A005231 (odd abundant numbers), for a statement about the abundant numbers prime to 3. Known background: every multiple of 6 larger than 6 is abundant, which is why the claim sets the multiples of 3 aside; the smallest odd abundant number is 945.

No question tie: a standalone claim, recorded for the project's notes; it moves no open question.

## Goal

A positive integer n is **abundant** when s(n) > n, where s(n) is the sum of the proper divisors of n, the divisors d of n with d < n. The statement tested: for every n with 1 ≤ n ≤ 10^4, if n is abundant and 3 does not divide n, then 4 divides n. PASS: no counterexample with n ≤ 10^4. FAIL: the driver lists one. INCONCLUSIVE: the known-answer check or a hard corner failed, so the sweep says nothing.

## Prediction

PASS, likely: the abundant numbers prime to 3 seen so far by hand were multiples of 4.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`, in place of the project's default tool.

- **Family and ranges:** n = 1, ..., 2000 (smoke) and n = 1, ..., 10^4 (full); each n once.
- **Hard corners (smoke):** 1, 2 and the prime 97 are not abundant; 945 = 3^3 · 5 · 7 is.
- **Definition fidelity:** s(n), the sum of the divisors d < n: `aliquot`, driver.py lines 15–18; abundant, s(n) > n (strict): `abundant`, lines 21–23; the family, 1 ≤ n ≤ N with 3 ∤ n: line 39; the conclusion, 4 | n: line 40.
- **Known-answer check:** the smallest odd abundant number is 945 (OEIS A005231), computed with `abundant` (line 30).
- **Known answer checked:** 945 is found by the same `abundant` the sweep calls on line 39, and A005231 begins 945, 1575, 2205; checked before the first full run.
- **Checker attacked:** the verdict is whether the list `bad` (line 40) is empty; the arithmetic is integer only, and the degenerate N = 1 gives an empty family and PASS.
- **Equivalence:** none; every n is its own case.
- **Coverage floor:** 100%: every n in the range is computed.
- **Finite-data estimates:** none; the claim is finite and checked exhaustively.

## Reproduce

```
bin/exp-run abundant-not-3 --smoke
bin/exp-run abundant-not-3 --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261123-023536/ | smoke | ok | PASS | — |
| runs/20261123-023538/ | full | ok | PASS | — |

## Findings

PASS on 1 ≤ n ≤ 10^4 (full run): the driver finds 58 abundant numbers not divisible by 3, and all are multiples of 4. Scope: n ≤ 10^4 only; nothing is claimed beyond.

## Surprise

None: the full run agreed with the prediction.
