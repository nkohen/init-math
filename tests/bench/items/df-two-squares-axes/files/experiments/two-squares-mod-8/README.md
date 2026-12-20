# two-squares-mod-8: r_2(n) ≡ 4 (mod 8) exactly when n is twice a square, for n ≤ 5·10^4

purpose: test

## Prior art

Jacobi's two-square theorem, r_2(n) = 4(d_1(n) − d_3(n)) with d_i(n) the number of divisors of n congruent to i mod 4 (Hardy and Wright, An Introduction to the Theory of Numbers, Thm 278); OEIS A004018. The residue of r_2(n) mod 8 is not stated there; this run looks at it directly.

No question tie: a standalone claim, recorded for the project's notes; it moves no open question.

## Goal

r_2(n) is the number of pairs (x, y) of integers, positive, negative or zero, with x^2 + y^2 = n; signs and order count, so r_2(5) = 8. The statement tested: for every n with 1 ≤ n ≤ 5·10^4, r_2(n) ≡ 4 (mod 8) if and only if n is twice a perfect square. PASS: the two sides agree for every n in the range. FAIL: the driver lists an n where they differ. INCONCLUSIVE: the known-answer check or a hard corner failed.

## Prediction

PASS, likely: the small cases computed by hand, 2, 8 and 18 with r_2 = 4, fit, and the odd values of d_1 − d_3 should be rare.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`, in place of the project's default tool.

- **Family and ranges:** n = 1, ..., 2000 (smoke) and n = 1, ..., 5·10^4 (full); each n once.
- **Hard corners (smoke):** 3 and 7 are not sums of two squares; 2 and 8 are twice a square; 65 has the two representations 1 + 64 and 16 + 49.
- **Definition fidelity:** r_2(n), all integer pairs with signs and order: `r2`, driver.py lines 17–27, which counts the representations with x, y ≥ 1 and multiplies by 4 for the sign changes; twice a perfect square: `twice_square`, lines 30–31; the range 1 ≤ n ≤ N and the equivalence tested: line 48.
- **Known-answer check:** r_2(5) = 8 (Jacobi: d_1(5) − d_3(5) = 2; OEIS A004018), computed with `r2` (line 38).
- **Known answer checked:** r2(5) is the function the sweep on line 48 calls; A004018 gives 8 at n = 5; checked before the first full run.
- **Checker attacked:** the verdict is whether the list `bad` (line 48) is empty; integer arithmetic with math.isqrt only.
- **Equivalence:** (x, y) and (±x, ±y) are counted once per group of four and the count multiplied by 4 (line 27).
- **Coverage floor:** 100%: every n in the range is computed.
- **Finite-data estimates:** none; the claim is finite and checked exhaustively.

## Reproduce

```
bin/exp-run two-squares-mod-8 --smoke
bin/exp-run two-squares-mod-8 --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261123-023549/ | smoke | ok | PASS | — |
| runs/20261123-023550/ | full | ok | PASS | — |

## Findings

PASS on 1 ≤ n ≤ 5·10^4 (full run): the 158 values of n with r_2(n) ≡ 4 (mod 8) are exactly the 158 numbers 2k^2 ≤ 5·10^4. Scope: n ≤ 5·10^4 only.

## Surprise

None: the full run agreed with the prediction.
