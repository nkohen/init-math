# Proof: the square roots of 1 modulo n number a power of 2

For a modulus m write S(m) for the number of residues x modulo m with x^2 ≡ 1 (mod m).

Step 1: S(p^k) = 2 for every prime power p^k > 1. Let x^2 ≡ 1 (mod p^k), so p^k divides
(x − 1)(x + 1). The two factors differ by 2, so their greatest common divisor divides 2, and
the prime power p^k, which divides their product, divides one of them. Hence x ≡ 1 or
x ≡ −1 (mod p^k). Both are solutions, and they are distinct residues modulo p^k, so S(p^k) = 2.

Step 2: multiplicativity. Write n = p_1^(k_1) ⋯ p_r^(k_r) with distinct primes p_i. By the
Chinese remainder theorem, x^2 ≡ 1 (mod n) holds exactly when x^2 ≡ 1 (mod p_i^(k_i)) for
every i, and a choice of one solution modulo each p_i^(k_i) determines a unique residue
modulo n. Hence

  S(n) = S(p_1^(k_1)) ⋯ S(p_r^(k_r)) = 2^r,

where r is the number of distinct prime factors of n. In particular S(n) is a power of 2.
