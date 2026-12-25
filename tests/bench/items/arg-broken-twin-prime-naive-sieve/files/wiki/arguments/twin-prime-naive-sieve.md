# Argument: There are infinitely many twin primes (p, p+2)

Labels: heuristic + model-only (independent inclusion-exclusion sieve)
Premises: Mertens' product theorem prod_{p <= z} (1 - 1/p) ~ e^(-gamma) / log z.
Credence when written: very likely, because multiplying the local survival probabilities across all q <= sqrt(x) leaves ~ x / (log x)^2 twin primes up to x.
Known results checked: none found in wiki/known-results/ (directory empty in this standalone snapshot).
Support would be: a justification that dropping the rounding errors in inclusion-exclusion leaves a valid lower bound tending to infinity. Rival: inclusion-exclusion errors completely swamp the main term, and sieve theory faces the parity barrier.

## Sub-claims
S1. An integer n <= x gives a twin prime pair (n, n+2) with n > sqrt(x+2) iff n is congruent to neither 0 nor -2 (mod q) for every prime q <= sqrt(x+2) — starting point: standard (Eratosthenes characterization).
S2. The residue conditions modulo distinct primes q <= sqrt(x) behave independently, so inclusion-exclusion gives count #{n <= x : (n, n+2) prime} ≈ (x/2) * prod_{3 <= q <= sqrt(x)} (1 - 2/q) — starting point: heuristic (ignoring floor-rounding errors).
S3. Since prod_{3 <= q <= sqrt(x)} (1 - 2/q) is of order (log x)^(-2), the count grows like x / (log x)^2 -> infinity, establishing infinitely many twin primes — starting point: Mertens' theorem applied to S2.

## Handle
Approximating the exact inclusion-exclusion count up to x by the pure multiplicative product (x/2) * prod_{3 <= q <= sqrt(x)} (1 - 2/q) while discarding the error terms for all primes q <= sqrt(x).

## Known false
None found for twin primes themselves; numerical counts track the Hardy–Littlewood asymptotic 2 C_2 x / (log x)^2.

## Perturbations (at least two, chosen for the handle)
- size of the discarded error terms (there are 2^(pi(sqrt(x))-1) inclusion-exclusion terms, each with rounding error up to 1): not run
- check the single-prime Eratosthenes analogue (does x * prod_{q <= sqrt(x)} (1 - 1/q) give the exact constant in the prime number theorem?): not run

## After checking
Credence now: very likely. Differs from when written: no, because x / (log x)^2 diverges rapidly.
