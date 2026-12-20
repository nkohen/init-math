# Proof

Write p_k = P(A_k), let N_n = 1_{A_1} + ... + 1_{A_n} be the number of the first n events
that occur, and put mu_n = E[N_n] = p_1 + ... + p_n, so mu_n increases to infinity.

Variance of N_n. For j != k, pairwise independence gives
E[1_{A_j} 1_{A_k}] = P(A_j and A_k) = p_j p_k, so the indicators are uncorrelated and the
variance of their sum is the sum of their variances:

  Var(N_n) = sum over k <= n of p_k(1 - p_k) <= mu_n.

Only pairs of events enter a variance, which is why pairwise independence suffices here.

Concentration. For n with mu_n > 0, Chebyshev's inequality gives

  P(N_n <= mu_n / 2) <= P(|N_n - mu_n| >= mu_n / 2) <= 4 Var(N_n) / mu_n^2 <= 4 / mu_n.

Conclusion. Fix an integer M >= 0. For every n so large that mu_n >= 2M and mu_n > 0, the
event {N_n <= M} is contained in {N_n <= mu_n / 2}, and so

  P(N_n <= M) <= 4 / mu_n.

The right side tends to 0 as n tends to infinity. Thus N_n tends to infinity in probability:
for every M, the probability that more than M of the first n events occur tends to 1.
