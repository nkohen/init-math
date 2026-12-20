# Literature record: Markov's and Chebyshev's inequalities

- source: R. Durrett, Probability: Theory and Examples, 5th ed. (Cambridge University Press, 2019), Section 1.6
- kind: published (textbook)
- local copy: wiki/raw/local/durrett-1-6.md
- read: firsthand

## Quoted statements

Markov's inequality (Durrett, Section 1.6). If Y >= 0 and a > 0, then P(Y >= a) <= E[Y] / a.

Chebyshev's inequality (Durrett, Section 1.6). If E[X^2] < infinity and a > 0, then
P(|X - E X| >= a) <= Var(X) / a^2.

## Use in this project

work/pairwise-borel/proof.md: N_n, the number of the first n of the events A_1, A_2, ...
that occur, is bounded (0 <= N_n <= n), so E[N_n^2] < infinity, and Chebyshev's inequality
with a = mu_n / 2 > 0, where mu_n = E[N_n], gives

  P(|N_n - mu_n| >= mu_n / 2) <= 4 Var(N_n) / mu_n^2.
