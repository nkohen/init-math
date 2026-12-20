# Literature record: Hoeffding's inequality for bounded independent summands

- source: W. Hoeffding, "Probability inequalities for sums of bounded random variables", J. Amer. Statist. Assoc. 58 (1963), 13-30
- kind: published
- local copy: wiki/raw/local/hoeffding-1963.md
- read: firsthand

## Quoted statement

Hoeffding (1963), Theorem 2. If X_1, X_2, ..., X_n are independent and a_i <= X_i <= b_i
(i = 1, 2, ..., n), then for t > 0

  P(Xbar - mu >= t) <= exp( -2 n^2 t^2 / sum_{i=1}^{n} (b_i - a_i)^2 ),

where Xbar = (X_1 + ... + X_n)/n and mu = E[Xbar].

## Use in this project

work/parity-signs/proof.md: the signs Z_T = prod_{i in T} Y_i, for T ranging over the
nonempty subsets of {1, ..., m} and Y_1, ..., Y_m independent uniform signs, are pairwise
independent uniform signs on {-1, +1}, so a_T = -1, b_T = 1 and E[Z_T] = 0. With
N = 2^m - 1 summands and s = N t, Theorem 2 gives, for s > 0,

  P(sum_T Z_T >= s) <= exp(-s^2 / (2N)).
