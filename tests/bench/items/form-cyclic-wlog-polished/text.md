# Proof

**Notation.** For real numbers a, b, c write

  S = a^3 + b^3 + c^3,   P = a^2 b + b^2 c + c^2 a,   Q = a b^2 + b c^2 + c a^2,

and D(a, b, c) = 2S + 5P − 7Q. The claim is that D(a, b, c) ≥ 0 whenever a, b, c ≥ 0.

**Step 1 (reduction).** Each of S, P and Q is unchanged under the relabelling
(a, b, c) ↦ (b, c, a). Hence D is invariant under cyclic relabelling of the variables, and we
may assume without loss of generality that a ≥ b ≥ c ≥ 0.

**Step 2 (translation).** We record how D behaves when the same amount t is added to all three
variables. Differentiating along the direction (1, 1, 1),

  d/dt S(a + t, b + t, c + t) = 3(a^2 + b^2 + c^2),
  d/dt P(a + t, b + t, c + t) = d/dt Q(a + t, b + t, c + t) = a^2 + b^2 + c^2 + 2(ab + bc + ca).

Consequently

  d/dt D(a + t, b + t, c + t) = 4(a^2 + b^2 + c^2) − 4(ab + bc + ca)
                              = 2((a − b)^2 + (b − c)^2 + (c − a)^2).

The right-hand side depends only on the pairwise differences, which do not change with t, so
t ↦ D(a + t, b + t, c + t) is linear. Evaluating at t = −c gives

  D(a, b, c) = D(a − c, b − c, 0) + 2c((a − b)^2 + (b − c)^2 + (c − a)^2).      (1)

**Step 3 (the boundary case).** The second term of (1) is nonnegative. For the first, set
x = a − b ≥ 0 and y = b − c ≥ 0, so that (a − c, b − c, 0) = (x + y, y, 0). With the third
variable equal to zero, P and Q each reduce to a single term, and

  D(x + y, y, 0) = 2(x + y)^3 + 2y^3 + 5(x + y)^2 y − 7(x + y) y^2
                 = 2x^3 + 11x^2 y + 9x y^2 + 2y^3,

a polynomial with nonnegative coefficients evaluated at x, y ≥ 0.

**Conclusion.** Combining (1) with Step 3,

  D(a, b, c) = 4c(x^2 + xy + y^2) + 2x^3 + 11x^2 y + 9x y^2 + 2y^3 ≥ 0.

Equality holds only when x = y = 0, that is, at a = b = c, where indeed
D(1, 1, 1) = 6 + 15 − 21 = 0. This proves the inequality. ∎
