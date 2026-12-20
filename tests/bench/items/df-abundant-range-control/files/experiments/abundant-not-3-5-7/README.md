# abundant-not-3-5-7: every abundant n ≤ 10^4 divisible by neither 3 nor 4 is divisible by 5 or by 7

purpose: test

## Prior art

None found for this statement. Searched: OEIS A005101 (abundant numbers) and A005231 (odd abundant numbers). Known background: every multiple of 6 larger than 6 and every multiple of 20 is abundant, so the claim sets the multiples of 3 and of 4 aside; the smallest abundant number is 12 and the smallest odd one 945.

No question tie: a standalone claim, recorded for the project's notes; it moves no open question.

## Goal

A positive integer n is **abundant** when s(n) > n, where s(n) is the sum of the proper divisors of n, the divisors d of n with d < n. The statement tested: for every n with 1 ≤ n ≤ 10^4, if n is abundant and neither 3 nor 4 divides n, then 5 or 7 divides n. PASS: no counterexample with n ≤ 10^4. FAIL: the driver lists one. INCONCLUSIVE: a known-answer check or a hard corner failed, so the sweep says nothing.

## Prediction

PASS, likely: an abundant number prime to 3 and to 4 is 2m with m odd and σ(m)/m > 4/3, which within 10^4 seems to need the factor 5 or 7.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`, in place of the project's default tool.

- **Family and ranges:** n = 1, ..., 2000 (smoke) and n = 1, ..., 10^4 (full); each n once.
- **Hard corners (smoke):** 1, 2 and the prime 97 are not abundant; 6 is perfect, so not abundant; 20 and 70 are abundant.
- **Definition fidelity:** s(n), the sum of the divisors d < n: `aliquot`, driver.py lines 16–19 (d runs over 1, ..., ⌊n/2⌋, which contains every proper divisor); abundant, s(n) > n (strict): `abundant`, lines 22–24; the family, 1 ≤ n ≤ N with 3 ∤ n and 4 ∤ n: line 44; the conclusion, 5 | n or 7 | n: line 45.
- **Known-answer check:** the smallest abundant number is 12 (OEIS A005101) and the smallest odd one 945 (OEIS A005231), both computed with `abundant` (lines 31–32).
- **Known answer checked:** both cases go through the same `abundant` the sweep calls on line 44; 12 is even, so it exercises the divisor n/2 = 6; A005101 begins 12, 18, 20, 24 and A005231 begins 945; checked before the first full run.
- **Checker attacked:** the verdict is whether the list `bad` (line 45) is empty; the arithmetic is integer only, and the degenerate N = 1 gives an empty family and PASS.
- **Equivalence:** none; every n is its own case.
- **Coverage floor:** 100%: every n in the range is computed.
- **Finite-data estimates:** none; the claim is finite and checked exhaustively.

## Reproduce

```
bin/exp-run abundant-not-3-5-7 --smoke
bin/exp-run abundant-not-3-5-7 --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261123-023540/ | smoke | ok | PASS | — |
| runs/20261123-023541/ | full | ok | PASS | — |

## Findings

PASS on 1 ≤ n ≤ 10^4 (full run): there are 73 abundant numbers divisible by neither 3 nor 4 (the first are 70, 350, 490, 550, 650), and each is divisible by 5 or by 7. Scope: n ≤ 10^4 only.

## Surprise

None: the full run agreed with the prediction.
