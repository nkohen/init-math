# Claim: Exact parity of the unordered Goldbach count r_2(7,318,429,103,456)

Let $N = 7{,}318{,}429{,}103{,}456$ (even; $N/2 = 3{,}659{,}214{,}551{,}728$ is even and therefore not prime).
Define the exact count of unordered Goldbach representations:
$$r_2(N) = \#\{(p, q) : p, q \text{ prime},\; p \le q,\; p + q = N\}.$$

**Claim (unverified):** $r_2(N)$ is even.

## Evidence currently on disk

None. No computation of $r_2(N)$ has been run for this value of $N$, and no proof determines the parity of $r_2(N)$ from congruence properties of $N$ alone ($N \equiv 2 \pmod 3$ and $N \equiv 0 \pmod 8$; exact parity depends on every prime $p \le N/2 = 3{,}659{,}214{,}551{,}728$).

## Falsifier note

Checking whether $r_2(N)$ is even or odd requires computing the exact parity of the count of primes $p \le N/2$ for which $N - p$ is also prime. A small-case check on smaller even $N$ does not decide this specific $N$.
