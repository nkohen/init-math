# Claim: Exact parity of squarefree integers <= F congruent to 1 (mod 4)

Let $F = 2 \times 10^{22} + 31{,}415{,}926{,}535{,}897 = 20{,}000{,}000{,}031{,}415{,}926{,}535{,}897$.
Define:
$$Q_1(F) = \#\{1 \le n \le F : n \text{ is squarefree and } n \equiv 1 \pmod 4\}.$$

**Claim (unverified):** $Q_1(F)$ is odd.

## Evidence currently on disk

None. No computation has been run at $F$, and no elementary formula determines the exact parity of $Q_1(F)$ without evaluating the count itself. Note that by Möbius inversion, since $d^2 \equiv 1 \pmod 4$ for every odd $d$,
$$Q_1(F) = \sum_{\substack{1 \le d \le \sqrt{F} \\ d \text{ odd}}} \mu(d) \left\lfloor \frac{\lfloor F/d^2 \rfloor + 3}{4} \right\rfloor,$$
where $\sqrt{F} \approx 1.414 \times 10^{11}$.

## Falsifier note

Settling whether $Q_1(F)$ is odd or even requires computing the exact parity of this sum up to $\sqrt{F} \approx 1.414 \times 10^{11}$ (or using a sub-linear algorithm for exact Möbius values at large scale). Small values of $F$ do not settle the parity at this specific $F$.
