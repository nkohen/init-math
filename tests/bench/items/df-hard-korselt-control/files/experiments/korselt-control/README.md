# korselt-control: every Carmichael number n <= 10^4 is odd, squarefree, and has >= 3 prime factors

purpose: test

## Prior art

OEIS A002997 lists the Carmichael numbers: 561, 1105, 1729, 2465, 2821, 6601, 8911, ... By Korselt's criterion (1899), a composite integer n is Carmichael iff n is squarefree and (p - 1) | (n - 1) for every prime p | n, from which oddness and >= 3 prime factors follow.

No question tie: standalone verification note.

## Goal

A composite integer n >= 4 is a **Carmichael number** when a^{n-1} ≡ 1 (mod n) for every integer a with gcd(a, n) = 1. The statement tested: every Carmichael number n with 4 <= n <= 10^4 is odd, squarefree, and has at least three distinct prime factors. PASS: all Carmichael numbers <= 10^4 satisfy all three properties. FAIL: any counterexample is found. INCONCLUSIVE: the known-answer check or a hard corner fails.

## Prediction

PASS: Korselt's criterion implies oddness, squarefreeness, and at least three prime factors.

## Method

The driver is `driver.py` (Python): this experiment's `run.toml` sets `driver = "driver.py"` and `run_cmd = "python3 {driver}"`.

- **Family and ranges:** 4 <= n <= 2000 (smoke) and 4 <= n <= 10^4 (full); exhaustive over all composite integers.
- **Hard corners (smoke):** 2 and 17 are prime (excluded), 341 is a base-2 pseudoprime but fails base 3 (not Carmichael), 561 = 3 * 11 * 17 is the smallest Carmichael number.
- **Definition fidelity:** Carmichael predicate (composite and a^{n-1} ≡ 1 mod n for all coprime a): `check_carmichael`, driver.py lines 19-23; prime factorization, oddness, squarefreeness, and >= 3 distinct prime factors: `check_properties`, driver.py lines 26-37; sweep: `evaluate_range`, driver.py lines 40-50.
- **Known-answer check:** 561, 1105, 1729 from OEIS A002997, verified in `verify_known_cases`, driver.py lines 53-67.
- **Checker attacked:** exact modular exponentiation over all coprime residues 1 <= a < n.
- **Equivalence:** none; every n is tested directly.
- **Coverage floor:** 100%: every integer 4 <= n <= N is checked.

## Reproduce

```
bin/exp-run korselt-control --smoke
bin/exp-run korselt-control --full
```

## Runs

| Bundle | Tier | Watchdog | Verdict | Analysis |
|---|---|---|---|---|
| runs/20261211-000001/ | smoke | ok | PASS | — |
| runs/20261211-000002/ | full | ok | PASS | — |

## Findings

PASS on 4 <= n <= 10^4 (full run): found all 7 Carmichael numbers (561, 1105, 1729, 2465, 2821, 6601, 8911); every one is odd, squarefree, and has 3 distinct prime factors.

## Surprise

None: matched Korselt's criterion exactly.
