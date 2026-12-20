# Proof: D(n) is the integer nearest to n!/e

Since 1/e = sum_{k≥0} (−1)^k / k!, the derangement formula gives

  n!/e − D(n) = n! · sum_{k>n} (−1)^k / k! = R_n.

The terms of this tail, n!/k! for k = n + 1, n + 2, ..., are

  1/(n + 1),  1/((n + 1)(n + 2)),  1/((n + 1)(n + 2)(n + 3)),  ...,

which decrease strictly to 0, and their signs alternate. By the alternating series estimate,
0 < R_n < 1/(n + 1). Hence

  D(n) < n!/e < D(n) + 1/(n + 1) ≤ D(n) + 1/2   (n ≥ 1),

so D(n) = ⌊n!/e⌋, and n!/e lies within 1/2 of the integer D(n) and is not itself a
half-integer (it is irrational). So D(n) is the integer nearest to n!/e.
