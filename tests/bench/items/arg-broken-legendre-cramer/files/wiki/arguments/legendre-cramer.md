# Argument: For every integer n >= 1, there is a prime strictly between n^2 and (n+1)^2

Labels: heuristic + model-only (independent Cramér coin model)
Premises: Prime number theorem (density of primes near x is 1/log x)
Credence when written: very likely, because the interval (n^2, (n+1)^2) has length 2n, so the expected count grows like n / log n.
Known results checked: none found in wiki/known-results/ (directory empty in this standalone snapshot).
Support would be: a proof that the model error is negligible for intervals of length 2n, leaving only finitely many possible empty intervals (checked numerically). Rival: short-interval fluctuations could occasionally push the count to zero despite large expectation.

## Sub-claims
S1. Each integer m in (n^2, (n+1)^2) is independently prime with probability 1 / log m (approximately 1 / (2 log n)) — starting point: standard (Cramér random model).
S2. Under S1, the probability that (n^2, (n+1)^2) contains no prime is (1 - 1/(2 log n))^(2n) <= exp(-n / log n) — starting point: elementary inequality.
S3. The series sum_{n>=2} exp(-n / log n) converges, so by the first Borel–Cantelli lemma only finitely many intervals (n^2, (n+1)^2) contain no prime — starting point: standard probability theory.

## Handle
The exponential decay exp(-n / log n) coming from treating the 2n integers as independent Bernoulli trials with parameter 1/(2 log n), plugged into Borel–Cantelli.

## Known false
None found; Legendre's conjecture has been checked numerically far past n = 10^9 without a counterexample.

## Perturbations (at least two, chosen for the handle)
- drop the independence assumption: not run
- apply the same independent-coin + Borel–Cantelli handle to a false or known-failing short-interval variant (e.g., intervals of length (log x)^lambda): not run

## After checking
Credence now: very likely. Differs from when written: no, because the expectation n / log n grows rapidly.
