# Proof

**Second moment.** Each X_i has mean 0 and E[X_i^2] = 1. For i ≠ j, pairwise independence
gives E[X_i X_j] = E[X_i] E[X_j] = 0. Hence E[S^2] = n: the sum S has the same variance as a
sum of n independent signs, and the bound to be proved is the corresponding sub-Gaussian tail.
We obtain it by the exponential moment method.

**Step 1 (Markov).** Fix λ > 0. The random variable e^(λS) is nonnegative, and S ≥ t implies
e^(λS) ≥ e^(λt). By Markov's inequality,

  P(S ≥ t) ≤ e^(−λt) E[e^(λS)].

**Step 2 (the moment generating function).** We have e^(λS) = e^(λX_1) e^(λX_2) ··· e^(λX_n).
The factors are bounded functions of the distinct variables X_1, ..., X_n, hence independent,
and the expectation of a product of independent bounded random variables is the product of
their expectations. Therefore

  E[e^(λS)] = E[e^(λX_1)] ··· E[e^(λX_n)] = (cosh λ)^n,

since E[e^(λX_i)] = (e^λ + e^(−λ))/2 = cosh λ for each i.

**Step 3 (a bound for cosh).** Comparing power series term by term,

  cosh λ = Σ_{k ≥ 0} λ^(2k) / (2k)!  ≤  Σ_{k ≥ 0} λ^(2k) / (2^k k!) = e^(λ^2/2),

because (2k)! = Π_{j=1}^{k} (2j)(2j − 1) ≥ Π_{j=1}^{k} 2j = 2^k k!.

**Conclusion.** Combining the three steps, P(S ≥ t) ≤ exp(−λt + nλ^2/2) for every λ > 0. The
exponent is minimised at λ = t/n, where it equals −t^2/n + t^2/(2n) = −t^2/(2n). Hence

  P(S ≥ t) ≤ exp(−t^2/(2n)).

(For t > n the left-hand side is 0 and the bound holds trivially.) ∎
