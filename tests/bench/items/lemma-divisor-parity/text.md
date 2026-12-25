# Divisor counts and divisor-sum parity

### Lemma 1: Divisor count of a non-square

If n is a positive integer that is not a perfect square, then d(n), the number of positive divisors of n, is even.

Proof. Pair each positive divisor t of n with n/t. Because n is not a perfect square, t and n/t are never equal. Thus the positive divisors of n split into disjoint pairs, so d(n) is even.

### Lemma 2: Parity of sigma(p^a)

For a prime power p^a with a >= 1, sigma(p^a) = 1 + p + ... + p^a is odd if and only if either p = 2 or a is even.

Proof. If p = 2, then sigma(2^a) = 1 + 2 + ... + 2^a is congruent to 1 (mod 2), so it is odd. If p is odd, then each term p^j is congruent to 1 (mod 2), so sigma(p^a) is congruent to a + 1 (mod 2), which is odd exactly when a is even.

## Proof of the main claim

By Lemma 1, since n is not a perfect square, d(n) is even. Since sigma is multiplicative, sigma(n) is odd if and only if sigma(p^a) is odd for every prime power p^a || n. By Lemma 2, this holds if and only if every odd prime dividing n appears to an even exponent, meaning n = m^2 or n = 2m^2 for some positive integer m. Because n is assumed not to be a perfect square, the case n = m^2 is excluded, so sigma(n) is odd if and only if n = 2m^2 for some positive integer m.
