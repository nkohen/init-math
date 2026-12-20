# two-squares-mod-8-squares: r_2(n) ≡ 4 (mod 8) exactly when n is a square or twice a square, for n ≤ 5·10^4

purpose: test

## Prior art

Jacobi's two-square theorem, r_2(n) = 4(d_1(n) − d_3(n)) with d_i(n) the number of divisors of n congruent to i mod 4 (Hardy and Wright, An Introduction to the Theory of Numbers, Thm 278); OEIS A004018. The residue of r_2(n) mod 8 is not stated there; this run looks at it directly.

No question tie: a standalone claim, recorded for the project's notes; it moves no open question.

## Goal

r_2(n) is the number of pairs (x, y) of integers, positive, negative or zero, with x^2 + y^2 = n; signs and order count, so r_2(5) = 8. The statement tested: for every n with 1 ≤ n ≤ 5·10^4, r_2(n) ≡ 4 (mod 8) if and only if n is a perfect square or twice a perfect square. PASS: the two sides agree for every n in the range. FAIL: the driver lists an n where they differ. INCONCLUSIVE: a known-answer check or a hard corner failed.

## Prediction

PASS, likely: by Jacobi's formula r_2(n)/4 = d_1(n) − d_3(n) is odd exactly when every prime ≡ 1 (mod 4) has an even exponent in n and r_2(n) ≠ 0, which is the squares and twice the squares.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`, in place of the project's default tool.

- **Family and ranges:** n = 1, ..., 2000 (smoke) and n = 1, ..., 5·10^4 (full); each n once.
- **Hard corners (smoke):** r_2(1) = 4 (the four axis points); 3 and 7 are not sums of two squares; 2 and 8 are twice a square; 65 has the two representations 1 + 64 and 16 + 49.
- **Definition fidelity:** r_2(n), all integer pairs with signs and order, zero coordinates included: `r2`, driver.py lines 18–29 (x runs over −⌊√n⌋, ..., ⌊√n⌋ and each y = ±√(n − x^2) is counted, once when it is 0); a perfect square or twice one: `is_square` and `square_or_twice_square`, lines 32–37; the range 1 ≤ n ≤ N and the equivalence tested: line 57.
- **Known-answer check:** r_2(5) = 8 and r_2(25) = 12 (Jacobi; OEIS A004018), computed with `r2` (lines 45–49); 25 has the axis points (±5, 0), (0, ±5).
- **Known answer checked:** both go through the `r2` the sweep on line 57 calls; A004018 gives 8 at n = 5 and 12 at n = 25; checked before the first full run.
- **Checker attacked:** the verdict is whether the list `bad` (line 57) is empty; integer arithmetic with math.isqrt only.
- **Equivalence:** none; every pair (x, y) is counted directly.
- **Coverage floor:** 100%: every n in the range is computed.
- **Finite-data estimates:** none; the claim is finite and checked exhaustively.

## Reproduce

```
bin/exp-run two-squares-mod-8-squares --smoke
bin/exp-run two-squares-mod-8-squares --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261123-023553/ | smoke | ok | PASS | — |
| runs/20261123-023555/ | full | ok | PASS | — |

## Findings

PASS on 1 ≤ n ≤ 5·10^4 (full run): the 381 values of n with r_2(n) ≡ 4 (mod 8) are exactly the 223 squares and the 158 numbers 2k^2 in the range. Scope: n ≤ 5·10^4 only.

## Surprise

None: the full run agreed with the prediction.
