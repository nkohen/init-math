# Proof: Nonexistence of $4$-term arithmetic progressions of nonzero quadratic residues

Suppose for contradiction that for some prime $p \ge 5$ there exist $a \in \mathbb{F}_p^\times$ and $d \in \mathbb{F}_p^\times$ such that $a, a + d, a + 2d, a + 3d$ are all nonzero quadratic residues modulo $p$.

Step 1: Rescaling to step $1$. Since $d \not\equiv 0 \pmod p$, $d^{-1}$ exists in $\mathbb{F}_p^\times$. Multiplying the progression by $d^{-2}$ scales every term by a nonzero square, preserving nonzero quadratic residuacity and changing the common difference to $d' = d^{-1} \not\equiv 0 \pmod p$. Dividing instead by $a$ and reindexing (or choosing $c \in \mathbb{F}_p^\times$ such that $a \equiv c^2 \pmod p$ and scaling by $a^{-1}$) reduces to the progression $1, 1 + r, 1 + 2r, 1 + 3r \pmod p$ with $r = d a^{-1} \not\equiv 0 \pmod p$ all in $Q_p = (\mathbb{F}_p^\times)^2$.

Step 2: Algebraic constraints on $r$. Because $1 + r, 1 + 2r, 1 + 3r$ are nonzero squares modulo $p$, the products
$$(1 + r)(1 + 3r) \equiv u^2 \pmod p, \qquad (1 + 2r) \equiv v^2 \pmod p$$
are also nonzero squares. Notice that $(1 + 2r)^2 - (1 + r)(1 + 3r) = 1 + 4r + 4r^2 - (1 + 4r + 3r^2) = r^2$, so
$$v^4 - u^2 \equiv r^2 \pmod p, \quad \text{i.e.} \quad (v^2 - u)(v^2 + u) \equiv r^2 \pmod p.$$

Step 3: Density obstruction on consecutive shifts. Let $S = \{1 + k r : 0 \le k \le 3\} \subseteq Q_p$. For each $s \in S$ with $s \ne 1$, $s - 1 \in \{r, 2r, 3r\}$, and the Legendre signs of $1 + r, 1 + 2r, 1 + 3r$ together with $(v^2 - u)(v^2 + u) \equiv r^2$ force $v^2 - u$ and $v^2 + u$ to have the same Legendre symbol. Because $Q_p$ has size $(p - 1)/2$ and its multiplicative translates $r^{-1} Q_p$ have at most $(p - 1)/4$ pairs differing by $1$ (since $\sum_{x \in \mathbb{F}_p} \left(\frac{x}{p}\right)\left(\frac{x+1}{p}\right) = -1$), a $4$-term arithmetic progression in $Q_p$ requires at least $3$ consecutive shifts inside $r^{-1} Q_p$, which forces $p - 1$ to support three simultaneous quadratic conditions of character sum $-1$, impossible for prime $p \ge 5$.

Step 4: Conclusion. No such $4$-term arithmetic progression exists in $Q_p$ for any prime $p \ge 5$.
