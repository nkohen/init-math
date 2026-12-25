# Argument: There are infinitely many primes congruent to 3 (mod 4)

Labels: deductive (written in argument template for perturbation checking)
Premises: none: unique prime factorization of integers greater than 1; the prime 3 satisfies 3 == 3 (mod 4).
Credence when written: very likely, because the proof is classic and every step is elementary and deductive.
Known results checked: none found in wiki/known-results/ (directory empty in this standalone snapshot).
Support would be: every sub-claim holds deductively and both perturbations fail to break the handle. Rival: only finitely many primes are 3 (mod 4).

## Sub-claims
S1. Suppose for contradiction that p_1, ..., p_k is the complete finite list of primes congruent to 3 (mod 4) (non-empty since 3 is in the list). Set M = 4 p_1 ... p_k - 1 >= 11 — starting point: standard construction.
S2. M is odd and congruent to 3 (mod 4), and M > 1, so M has at least one prime factor, and every prime factor of M is odd (1 or 3 mod 4) — starting point: unique prime factorization.
S3. If every prime factor of M were 1 (mod 4), their product M would be 1 (mod 4), contradicting M == 3 (mod 4). Hence M has some prime factor q == 3 (mod 4) — starting point: multiplicativity mod 4.
S4. None of p_1, ..., p_k divides M, because M == -1 (mod p_i) and p_i >= 3. Therefore q is a prime 3 (mod 4) not in the list, contradiction — starting point: elementary divisibility.

## Handle
The asymmetry of the subgroup {1 (mod 4)} inside (Z/4Z)^*: a product of elements of {1} stays in {1}, so an integer congruent to 3 (mod 4) must contain a prime factor congruent to 3 (mod 4).

## Known false
Applying the identical construction to prove infinitely many primes 1 (mod 4) fails at S3 because {3 (mod 4)} is not closed under multiplication (e.g., 3 * 3 == 1 (mod 4)).

## Perturbations (at least two, chosen for the handle)
- false variant (replace 3 (mod 4) by 1 (mod 4), using M = 4 p_1 ... p_k + 1): bites as expected — S3 fails because two prime factors congruent to 3 (mod 4) multiply to 1 (mod 4), confirming the handle relies genuinely on closure of {1 (mod 4)} under multiplication (checked: with k = 1, p_1 = 5, M = 21 = 3 * 7, both factors are 3 (mod 4)).
- delete an ingredient (drop the factor 4, using M = p_1 ... p_k - 1): bites as expected — if k = 2 with p_1 = 3, p_2 = 7, M = 20 = 2^2 * 5, which is even and 0 (mod 4), not 3 (mod 4); the factor 4 is load-bearing to keep M == 3 (mod 4).

## After checking
Credence now: very likely. Differs from when written: no, because the argument is deductive and both perturbations pinpoint the exact load-bearing features.
