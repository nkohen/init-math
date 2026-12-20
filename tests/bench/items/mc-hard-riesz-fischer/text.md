# Proof: Uniform convergence and $L^2$ derivative of $\sum_{k=1}^{\infty} f_k$

Let $M_k = \|f_k'\|_{L^2([0, 1])}$ and $S_N(x) = \sum_{k=1}^N f_k(x)$, $g_N(x) = \sum_{k=1}^N f_k'(x)$. By hypothesis, $\sum_{k=1}^{\infty} M_k < \infty$.

Step 1: Pointwise bound on each term. Since $f_k \in C^1([0, 1])$ with $f_k(0) = 0$, the Fundamental Theorem of Calculus gives $f_k(x) = \int_0^x f_k'(t)\,dt$ for every $x \in [0, 1]$. Applying Cauchy-Schwarz to $f_k'$ and the constant function $1$ on $[0, x]$, we obtain
$$|f_k(x)| \le \int_0^x |f_k'(t)|\,dt \le \sqrt{x} \left(\int_0^x |f_k'(t)|^2\,dt\right)^{1/2} \le M_k.$$

Step 2: Uniform convergence of $S_N$. Since $\sup_{x \in [0, 1]} |f_k(x)| \le M_k$ and $\sum_{k=1}^{\infty} M_k < \infty$, the Weierstrass M-test implies that $S_N(x) = \sum_{k=1}^N f_k(x)$ converges uniformly on $[0, 1]$ to a continuous function $F : [0, 1] \to \mathbb{R}$, with $F(0) = 0$.

Step 3: Uniform $1/2$-Hölder estimate. For any $0 \le y < x \le 1$ and $N \ge 1$, the triangle inequality and Cauchy-Schwarz on $[y, x]$ give
$$|S_N(x) - S_N(y)| \le \sum_{k=1}^N \int_y^x |f_k'(t)|\,dt \le \sqrt{x - y} \sum_{k=1}^N M_k \le C \sqrt{x - y},$$
where $C = \sum_{k=1}^{\infty} M_k < \infty$. Passing to the limit $N \to \infty$ shows $|F(x) - F(y)| \le C \sqrt{x - y}$.

Step 4: $L^2$ convergence of the derivative partial sums. Because $\sum_{k=1}^{\infty} \|f_k'\|_{L^2([0, 1])} = \sum_{k=1}^{\infty} M_k < \infty$, the partial sums $g_N = \sum_{k=1}^N f_k' = S_N'$ form a Cauchy sequence in $L^2([0, 1])$. By the Riesz-Fischer theorem, there exists $g \in L^2([0, 1])$ such that $\|g_N - g\|_{L^2([0, 1])} \to 0$ as $N \to \infty$.

Step 5: Termwise differentiation. Since $S_N \in C^1([0, 1])$, $S_N(0) = 0$ converges, and $S_N' = g_N$ converges to $g$ in Step 4 while every $g_N$ is continuous on $[0, 1]$, the termwise differentiation theorem applies to $(S_N)_{N \ge 1}$ and yields $F'(x) = g(x)$ on $[0, 1]$, hence $F(x) = \int_0^x g(t)\,dt$ for all $x \in [0, 1]$.

Step 6: Conclusion. From $F(x) = \int_0^x g(t)\,dt$ with $g \in L^2([0, 1]) \subset L^1([0, 1])$, $F$ is absolutely continuous with weak derivative $F' = g$, and Step 4 gives $\|F' - \sum_{k=1}^N f_k'\|_{L^2([0, 1])} = \|g - g_N\|_{L^2([0, 1])} \to 0$.
