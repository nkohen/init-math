# Proof: Cyclicity of $G / (H \cap K)$ when $|G/H|$ and $|G/K|$ are coprime

Let $m = |G/H|$ and $n = |G/K|$ with $\gcd(m, n) = 1$, and suppose $G/H = \langle aH \rangle$ and $G/K = \langle bK \rangle$ are cyclic.

Step 1: Injectivity into the direct product. Define $\psi : G \to (G/H) \times (G/K)$ by $\psi(g) = (gH, gK)$. Since $H, K \trianglelefteq G$, $\psi$ is a group homomorphism with $\ker(\psi) = \{g \in G : g \in H \text{ and } g \in K\} = H \cap K$. By the first isomorphism theorem, $G / (H \cap K) \cong \operatorname{im}(\psi) \le (G/H) \times (G/K)$, so $|G / (H \cap K)| = |\operatorname{im}(\psi)|$ divides $|(G/H) \times (G/K)| = mn$.

Step 2: Surjectivity via coprime indices. Because $H \cap K \le H \le G$ and $H \cap K \le K \le G$, Lagrange's theorem gives $[G : H \cap K] = [G : H][H : H \cap K] = m[H : H \cap K]$ and similarly $[G : H \cap K] = n[K : H \cap K]$. Thus both $m$ and $n$ divide $|G / (H \cap K)|$. Since $\gcd(m, n) = 1$, their product $mn$ divides $|G / (H \cap K)| = |\operatorname{im}(\psi)|$. Combined with $|\operatorname{im}(\psi)| \le mn$ from Step 1, this forces $|\operatorname{im}(\psi)| = mn$, so $\psi$ is surjective and $G / (H \cap K) \cong (G/H) \times (G/K)$.

Step 3: Direct product of coprime cyclic groups is cyclic. Consider the element $z = (aH, bK) \in (G/H) \times (G/K)$. Its order $d = \operatorname{ord}(z)$ satisfies $z^d = (a^d H, b^d K) = (H, K)$, which holds iff $m \mid d$ and $n \mid d$. Since $\gcd(m, n) = 1$, the least positive such $d$ is $\operatorname{lcm}(m, n) = mn = |(G/H) \times (G/K)|$. Hence $z$ generates $(G/H) \times (G/K)$, so $G / (H \cap K)$ is cyclic.
