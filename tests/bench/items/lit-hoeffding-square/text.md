# Literature record: Hoeffding's inequality for bounded independent summands

- source: W. Hoeffding, "Probability inequalities for sums of bounded random variables", J. Amer. Statist. Assoc. 58 (1963), 13-30
- kind: published
- local copy: wiki/raw/local/hoeffding-1963.md
- read: firsthand

## Quoted statement

Hoeffding (1963), Theorem 2. If X_1, X_2, ..., X_n are independent and a_i <= X_i <= b_i
(i = 1, 2, ..., n), then for t > 0

  P(Xbar - mu >= t) <= exp( -2 n^2 t^2 / sum_{i=1}^{n} (b_i - a_i) ),

where Xbar = (X_1 + ... + X_n)/n and mu = E[Xbar].

## Use in this project

work/walk-increments/proof.md: the increments X_1, ..., X_n of the walk are independent and
take values in [-2, 2], so b_i - a_i = 4 for every i. Writing S_n = X_1 + ... + X_n and
s = n t, Theorem 2 gives, for s > 0,

  P(S_n - E[S_n] >= s) <= exp(-s^2 / (2n)).
