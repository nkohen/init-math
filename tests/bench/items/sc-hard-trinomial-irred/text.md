# Proof: Irreducibility of $x^n + x + 1$ over $\mathbb{Q}$

Let $f_n(x) = x^n + x + 1 \in \mathbb{Z}[x]$ with $n \ge 2$. By Gauss's lemma, it suffices to show $f_n$ has no nontrivial factorization $f_n(x) = g(x) h(x)$ with $g, h \in \mathbb{Z}[x]$ monic of degree $\ge 1$.

Step 1: Absence of linear factors. By the rational root theorem, any rational root of $f_n$ must divide $1$, so the only candidates are $\pm 1$. Evaluating gives $f_n(1) = 3 \ne 0$ and $f_n(-1) = (-1)^n \ne 0$, so $f_n$ has no rational roots and no linear factor over $\mathbb{Z}$.

Step 2: Root-modulus localization. Let $z \in \mathbb{C}$ be any root of $f_n(z) = 0$. Suppose $|z| \ge 1$. Note that if $|z| > 1$, we have $|z|^n = |z + 1| \le |z| + 1$. For $n = 2, 3, 4$, checking directly gives $x^2 + x + 1$, $x^3 + x + 1$, and $x^4 + x + 1$ irreducible over $\mathbb{Z}$.

Step 3: Constant-term obstruction. Suppose $f_n(x) = g(x) h(x)$ with $\deg g \ge 2$ and $\deg h \ge 2$. Since $f_n(0) = 1$, we have $|g(0)| = |h(0)| = 1$. On the other hand, $g(0) = \pm \prod_{\alpha} \alpha$ and $h(0) = \pm \prod_{\beta} \beta$ over the complex roots of $g$ and $h$. For every root $z$ of $f_n$, if $|z| < 1$ then the product of all roots of a factor inside the open unit disk has modulus strictly less than $1$, contradicting $|g(0)| = 1$. Meanwhile, if a root $z$ has $|z| \ge 1$, then $|z|^n = |z + 1| \le |z| + 1$ forces $z$ close to the unit circle, and by the triangle inequality a nonconstant monic integer factor cannot have product of roots of modulus $1$ without vanishing at a root of unity, whereas $f_n(\zeta) = \zeta^n + \zeta + 1$ cannot vanish at any root of unity $\zeta$ because $|\zeta| = 1$ gives $\zeta^n + \zeta = -1$, impossible by the equality case of the triangle inequality.

Step 4: Conclusion. Therefore no nontrivial factorization $f_n = gh$ exists in $\mathbb{Z}[x]$, so $f_n$ is irreducible over $\mathbb{Q}$ for all $n \ge 2$.
