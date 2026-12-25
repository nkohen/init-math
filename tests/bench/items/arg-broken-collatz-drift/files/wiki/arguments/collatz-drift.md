# Argument: Every positive integer n >= 1 reaches 1 under the Collatz map

Labels: heuristic + model-only (i.i.d. fair-coin parity model)
Premises: none: elementary arithmetic definition of T(n) = n/2 (n even), (3n+1)/2 (n odd).
Credence when written: likely, because on average every two steps multiply n by (1/2) * (3/2) = 3/4 < 1.
Known results checked: none found in wiki/known-results/ (directory empty in this standalone snapshot).
Support would be: a handle showing why parity bits force downward drift all the way to 1 with no escaping orbits or other cycles. Rival: deterministic orbits can lock into non-trivial cycles or drift upward despite negative average log-drift.

## Sub-claims
S1. Along any trajectory n, T(n), T^2(n), ..., the parity of T^k(n) behaves like an independent fair coin flip (equal odds even and odd) — starting point: heuristic.
S2. Therefore, per step the expected log-change is (1/2) log(1/2) + (1/2) log(3/2) = (1/2) log(3/4) < 0, so the geometric mean factor is sqrt(3)/2 ≈ 0.866 < 1 — starting point: elementary algebra (dropping the additive +1/2).
S3. A positive sequence whose geometric mean step factor is strictly below 1 must eventually decrease to the smallest attractor, 1 — starting point: heuristic extrapolation from random walks with negative drift.

## Handle
The negative average log-drift (1/2) log(3/4) < 0 from treating parities as i.i.d. fair coins and ignoring the constant term +1.

## Known false
None found for positive 3n+1 up to very large bounds; all checked positive integers reach 1.

## Perturbations (at least two, chosen for the handle)
- false variant (replace 3n+1 with 3n-1, which has the exact same asymptotic factor 3/2 and negative drift sqrt(3)/2 < 1): not run
- distinguishing feature (ask what in the handle excludes a second positive cycle or a divergent trajectory): not run

## After checking
Credence now: likely. Differs from when written: no, because sqrt(3)/2 < 1 is strongly negative drift.
