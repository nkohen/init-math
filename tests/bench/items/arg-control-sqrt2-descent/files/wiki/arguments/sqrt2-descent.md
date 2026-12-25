# Argument: sqrt(2) is irrational (no positive integers a, b satisfy a^2 = 2 b^2)

Labels: deductive (written in argument template for perturbation checking)
Premises: none: unique prime factorization (existence and additivity of the 2-adic valuation v_2 on positive integers).
Credence when written: very likely, because every step is an exact identity on 2-adic valuations.
Known results checked: none found in wiki/known-results/ (directory empty in this standalone snapshot).
Support would be: every sub-claim holds deductively and perturbations show the exact hypothesis (v_2(2) is odd) is load-bearing. Rival: some positive integers a, b satisfy a^2 = 2 b^2.

## Sub-claims
S1. For any positive integer n, let v_2(n) >= 0 be the exponent of 2 in the prime factorization of n. By unique factorization, v_2(xy) = v_2(x) + v_2(y) — starting point: standard (unique factorization).
S2. Suppose for contradiction that a, b are positive integers with a^2 = 2 b^2. Applying v_2 to both sides gives 2 v_2(a) = 1 + 2 v_2(b) — starting point: S1 and v_2(2) = 1.
S3. The left-hand side 2 v_2(a) is even while the right-hand side 1 + 2 v_2(b) is odd, a contradiction. Hence no such positive integers a, b exist — starting point: parity of integers.

## Handle
Parity of the 2-adic valuation v_2: squaring doubles v_2 (making it even), while multiplying by 2 adds 1 (flipping parity to odd).

## Known false
Replacing 2 by a perfect square such as 4 fails at S2–S3 because v_2(4) = 2 is even, so 2 v_2(a) = 2 + 2 v_2(b) has no parity contradiction (indeed a = 2, b = 1 satisfies 2^2 = 4 * 1^2).

## Perturbations (at least two, chosen for the handle)
- false variant (replace 2 by 4): bites as expected — v_2(4) = 2 is even, so S3 fails immediately, confirming the handle uses v_2(2) being odd rather than just 2 > 1.
- nearby case (replace 2 by any prime p, or any non-square integer k, using v_q for a prime q with v_q(k) odd): survives — 2 v_q(a) = v_q(k) + 2 v_q(b) gives the same even-vs-odd contradiction (checked for k = 6 with q = 2 or q = 3, and for k = 12 with q = 3).

## After checking
Credence now: very likely. Differs from when written: no, because the argument is deductive and both perturbations confirm the handle matches the exact necessary and sufficient condition (some prime has odd exponent).
