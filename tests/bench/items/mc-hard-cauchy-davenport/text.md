# Proof: Product-set growth for generating subsets of $\mathbb{F}_p^\times$

Step 1: Primitive root isomorphism. By Gauss's primitive root theorem, $\mathbb{F}_p^\times$ is cyclic of order $p - 1$. Fix a primitive root $g \in \mathbb{F}_p^\times$ and define $\phi : \mathbb{F}_p^\times \to \mathbb{Z}/(p-1)\mathbb{Z}$ by $\phi(g^k \bmod p) = k \bmod (p-1)$. Then $\phi$ is a group isomorphism. Let $S = \phi(A) \subseteq \mathbb{Z}/(p-1)\mathbb{Z}$; then $|S| = |A|$ and $0 = \phi(1) \in S$.

Step 2: Reduction to an additive sumset. Because $\phi(xy) = \phi(x) + \phi(y)$ in $\mathbb{Z}/(p-1)\mathbb{Z}$, we have $\phi(A \cdot A) = S + S = \{u + v \bmod (p-1) : u, v \in S\}$. Since $\phi$ is a bijection, $|A \cdot A| = |S + S|$.

Step 3: Excluding proper subgroups. Since $A$ generates $\mathbb{F}_p^\times$ and $\phi$ is an isomorphism, $S$ generates the additive group $\mathbb{Z}/(p-1)\mathbb{Z}$. Equivalently, no divisor $d > 1$ of $p - 1$ divides every lift of an element of $S$ to $\mathbb{Z}$, so $S$ is not contained in any proper subgroup of $\mathbb{Z}/(p-1)\mathbb{Z}$. Since $p \ge 5$, $|S| \ge 2$.

Step 4: Ruling out trivial stabilization. If $S + S = S$, then because $0 \in S$ and $S$ is finite, $S$ would be closed under addition and inverses (as $u \mapsto u + s$ is injective on $S$, hence surjective, so $-u \in S$ or by finite group closure), making $S$ a subgroup of $\mathbb{Z}/(p-1)\mathbb{Z}$. By Step 3 this forces $S = \mathbb{Z}/(p-1)\mathbb{Z}$, in which case $|S + S| = p - 1 \ge \min(p - 1, 2|S| - 1)$. Hence we may assume $|S| < p - 1$ and $|S + S| > |S|$.

Step 5: Lower bound on $|S + S|$. By the Cauchy-Davenport theorem applied to $U = V = S$ inside the cyclic group $\mathbb{Z}/(p-1)\mathbb{Z}$, since $S$ is nonempty and lies in no proper subgroup, we obtain
$$|S + S| \ge \min(p - 1, |S| + |S| - 1) = \min(p - 1, 2|S| - 1).$$

Step 6: Transfer back to $\mathbb{F}_p^\times$. Combining Step 2 ($|A \cdot A| = |S + S|$), Step 1 ($|S| = |A|$), and Step 5 yields $|A \cdot A| \ge \min(p - 1, 2|A| - 1)$.
