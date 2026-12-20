# Proof: x^4 + 1 is reducible modulo every prime

Write f = x^4 + 1. For p = 2, f = x^4 + 1 = (x + 1)^4 over F_2, since the middle binomial
coefficients C(4, 1) = 4, C(4, 2) = 6 and C(4, 3) = 4 are even. So let p be odd.

Step 1: one of −1, 2, −2 is a square modulo p. If neither −1 nor 2 is a square, both are
non-squares, and their product −2 is a square by the multiplicativity of the Legendre symbol.
(By the supplementary laws this third case is exactly p ≡ 3 (mod 8); for example at p = 3,
−2 ≡ 1 = 1^2.)

Step 2: the factorization. If −1 ≡ a^2 (mod p), then

  (x^2 − a)(x^2 + a) = x^4 − a^2 = x^4 + 1.

If 2 ≡ b^2 (mod p), then

  (x^2 + b x + 1)(x^2 − b x + 1) = (x^2 + 1)^2 − b^2 x^2 = x^4 + 2x^2 + 1 − 2x^2 = x^4 + 1.

If −2 ≡ c^2 (mod p), then

  (x^2 + c x − 1)(x^2 − c x − 1) = (x^2 − 1)^2 − c^2 x^2 = x^4 − 2x^2 + 1 + 2x^2 = x^4 + 1.

In each case f is a product of two polynomials of degree 2 over F_p, so it is reducible.
