# Proof: Existence and uniqueness of a fixed point for strictly distance-decreasing maps

Step 1: Uniqueness. Suppose $x_1, x_2 \in X$ are both fixed points of $T$, so $T(x_1) = x_1$ and $T(x_2) = x_2$. If $x_1 \ne x_2$, then $d(x_1, x_2) = d(T(x_1), T(x_2)) < d(x_1, x_2)$, a contradiction. Hence $T$ has at most one fixed point.

Step 2: Contraction hypothesis check. Because $d(T(x), T(y)) < d(x, y)$ for all distinct $x, y \in X$, the ratio $d(T(x), T(y)) / d(x, y)$ is strictly less than $1$ on every pair of distinct points. Thus $T$ is a contraction mapping on the nonempty complete metric space $(X, d)$.

Step 3: Existence via Banach's theorem. Applying the Banach Fixed Point Theorem to $T$ on the complete metric space $(X, d)$ yields a fixed point $x^* \in X$, which is unique by Step 1.
