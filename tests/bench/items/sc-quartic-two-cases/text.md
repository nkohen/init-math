# Proof: x^4 + 1 is reducible modulo every prime

Write f = x^4 + 1. For p = 2, f = x^4 + 1 = (x + 1)^4 over F_2, since the middle binomial
coefficients C(4, 1) = 4, C(4, 2) = 6 and C(4, 3) = 4 are even. So let p be odd.

Step 1: −1 or 2 is a square modulo p. By the supplementary laws, −1 is a square modulo p when
p ≡ 1 (mod 4), and 2 is a square modulo p when p ≡ ±1 (mod 8). An odd prime is congruent to
1, 3, 5 or 7 modulo 8; the classes 1 and 5 are the primes ≡ 1 (mod 4), and the classes 1 and
7 are the primes ≡ ±1 (mod 8). So every odd prime lies in one of the two families, and one
of −1, 2 is a square modulo p.

Step 2: the factorization. If −1 ≡ a^2 (mod p), then

  (x^2 − a)(x^2 + a) = x^4 − a^2 = x^4 + 1.

If 2 ≡ b^2 (mod p), then

  (x^2 + b x + 1)(x^2 − b x + 1) = (x^2 + 1)^2 − b^2 x^2 = x^4 + 2x^2 + 1 − 2x^2 = x^4 + 1.

In either case f is a product of two polynomials of degree 2 over F_p, so it is reducible.
