# Proof: Convergence and value of the alternating harmonic series

Step 1: Convergence of the series. The sequence $a_k = 1/k$ is positive, strictly decreasing, and satisfies $\lim_{k \to \infty} 1/k = 0$. By the alternating series test, $S = \sum_{k=1}^{\infty} \frac{(-1)^{k-1}}{k}$ converges to a finite real number.

Step 2: Power series representation on $(0, 1)$. For $x \in [0, 1)$, the Maclaurin series gives
$$g(x) = \sum_{k=1}^{\infty} \frac{(-1)^{k-1}}{k} x^k = \ln(1 + x).$$
Since $\ln(1 + x)$ is continuous on $[0, 1]$, we have $\lim_{x \to 1^-} g(x) = \ln 2$.

Step 3: Passing the radial limit inside the sum. For every fixed $k \ge 1$, the function $x \mapsto \frac{(-1)^{k-1}}{k} x^k$ is continuous at $x = 1$. Exchanging the limit and the infinite sum therefore gives
$$\lim_{x \to 1^-} g(x) = \lim_{x \to 1^-} \sum_{k=1}^{\infty} \frac{(-1)^{k-1}}{k} x^k = \sum_{k=1}^{\infty} \lim_{x \to 1^-} \frac{(-1)^{k-1}}{k} x^k = \sum_{k=1}^{\infty} \frac{(-1)^{k-1}}{k} = S.$$

Step 4: Conclusion. Equating the two evaluations of $\lim_{x \to 1^-} g(x)$ from Steps 2 and 3 gives $S = \ln 2$.
