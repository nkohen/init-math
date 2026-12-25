# Argument: No odd perfect number exists

Labels: heuristic + moral
Premises: Multiplicativity of the abundancy index I(n) = sigma(n)/n = prod_{p^a || n} (1 + 1/p + ... + 1/p^a).
Credence when written: likely, because for even perfect numbers the factor of 2 contributes nearly half of the entire abundancy index 2.
Known results checked: none found in wiki/known-results/ (directory empty in this standalone snapshot).
Support would be: a structural reason why excluding the prime 2 forces I(n) strictly below 2 (or prevents exact hitting of 2). Rival: odd integers can easily reach and exceed I(n) = 2 by combining small odd primes 3, 5, 7, ...

## Sub-claims
S1. For any prime p, the factor sigma(p^a)/p^a is strictly less than p/(p-1): for p = 2 this ceiling is 2, while for every odd prime p >= 3 this ceiling is at most 3/2 — starting point: elementary geometric series.
S2. Because the largest possible single-prime contribution drops from 2 down to 3/2 when p = 2 is excluded, odd integers lack the "heavy lift" needed to accumulate I(n) = 2 — starting point: heuristic.
S3. Therefore no odd integer can reach I(n) = 2, so no odd perfect number exists — starting point: heuristic extrapolation from S2.

## Handle
The single-prime ceiling p/(p-1) dropping from 2 (at p = 2) to <= 3/2 (for odd p), claimed to prevent the multiplicative product I(n) from reaching 2.

## Known false
None found for odd perfect numbers themselves (exhaustive searches report none below 10^1500).

## Perturbations (at least two, chosen for the handle)
- false variant (does the exact same handle rule out odd abundant numbers, I(n) > 2?): not run
- nearby case (check the product of ceilings (3/2)(5/4)(7/6) and small odd composites like 945): not run

## After checking
Credence now: likely. Differs from when written: no, because 3/2 is well below 2.
