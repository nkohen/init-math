# Proof: Solvability of $x^2 + a y^2 \equiv c \pmod p$

Let $p$ be an odd prime and let $a, c \in \mathbb{F}_p$ with $a \not\equiv 0 \pmod p$.

Step 1: Size of the set of squares. Consider the set $S_1 = \{x^2 \bmod p : x \in \mathbb{F}_p\} \subseteq \mathbb{F}_p$. The element $0$ equals $0^2$, and for $x \in \mathbb{F}_p^\times$, $x^2 \equiv u^2 \pmod p$ iff $p \mid (x - u)(x + u)$, which by primality of $p$ holds iff $u \equiv \pm x \pmod p$. Since $p$ is odd, $x \not\equiv -x \pmod p$ for all $x \not\equiv 0 \pmod p$, so each nonzero square arises from exactly two elements of $\mathbb{F}_p^\times$. Thus $|S_1| = 1 + \frac{p - 1}{2} = \frac{p + 1}{2}$.

Step 2: Size of the shifted negative-scaled squares. Consider $S_2 = \{c - a y^2 \bmod p : y \in \mathbb{F}_p\} \subseteq \mathbb{F}_p$. Since $a \not\equiv 0 \pmod p$, the affine map $t \mapsto c - a t$ is a bijection on $\mathbb{F}_p$ (with inverse $s \mapsto a^{-1}(c - s)$). Therefore $S_2$ is the image of $S_1$ under a bijection, so $|S_2| = |S_1| = \frac{p + 1}{2}$.

Step 3: Pigeonhole intersection. Both $S_1$ and $S_2$ are subsets of $\mathbb{F}_p$, which has size $p$, and
$$|S_1| + |S_2| = \frac{p + 1}{2} + \frac{p + 1}{2} = p + 1 > p.$$
By the Pigeonhole principle, $S_1 \cap S_2 \ne \emptyset$. Picking any element in $S_1 \cap S_2$ yields $x, y \in \mathbb{F}_p$ such that $x^2 \equiv c - a y^2 \pmod p$, i.e., $x^2 + a y^2 \equiv c \pmod p$.
