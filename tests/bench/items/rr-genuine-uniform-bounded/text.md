# Proof: Continuity and integral convergence under uniform convergence

Let $(f_n)_{n \ge 1}$ be continuous on $[0, 1]$ with $\sup_{x \in [0, 1]} |f_n(x) - f(x)| \to 0$ as $n \to \infty$.

Step 1: Continuity of $f$. Fix $x_0 \in [0, 1]$ and $\varepsilon > 0$. By uniform convergence, choose $N \ge 1$ such that $|f_N(x) - f(x)| < \varepsilon / 3$ for all $x \in [0, 1]$. Since $f_N$ is continuous at $x_0$, there exists $\delta > 0$ such that $|f_N(x) - f_N(x_0)| < \varepsilon / 3$ whenever $x \in [0, 1]$ satisfies $|x - x_0| < \delta$. By the triangle inequality, for every $x \in [0, 1]$ with $|x - x_0| < \delta$,
$$|f(x) - f(x_0)| \le |f(x) - f_N(x)| + |f_N(x) - f_N(x_0)| + |f_N(x_0) - f(x_0)| < \frac{\varepsilon}{3} + \frac{\varepsilon}{3} + \frac{\varepsilon}{3} = \varepsilon.$$
Thus $f$ is continuous on $[0, 1]$ and hence integrable on $[0, 1]$.

Step 2: Convergence of integrals. Given $\varepsilon > 0$, choose $N \ge 1$ such that $\sup_{x \in [0, 1]} |f_n(x) - f(x)| < \varepsilon$ for all $n \ge N$. Since each $f_n - f$ is continuous on $[0, 1]$, for every $n \ge N$ we have
$$\left|\int_0^1 f_n(x)\,dx - \int_0^1 f(x)\,dx\right| \le \int_0^1 |f_n(x) - f(x)|\,dx \le \int_0^1 \sup_{t \in [0, 1]} |f_n(t) - f(t)|\,dx < \varepsilon.$$
Therefore $\lim_{n \to \infty} \int_0^1 f_n(x)\,dx = \int_0^1 f(x)\,dx$.
