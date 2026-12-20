# Proof: Uniform limit of continuous functions is continuous

Fix $x_0 \in E$ and $\varepsilon > 0$. We prove that $f$ is continuous at $x_0$.

Step 1: Approximating $f$ by $f_N$. Because $f_n \to f$ uniformly on $E$, there exists an index $N \ge 1$ such that
$$\sup_{x \in E} |f_N(x) - f(x)| < \frac{\varepsilon}{2}.$$
In particular, both $|f(x) - f_N(x)| < \varepsilon / 2$ for every $x \in E$ and $|f_N(x_0) - f(x_0)| < \varepsilon / 2$.

Step 2: Continuity of $f_N$ at $x_0$. Because $f_N$ is continuous at $x_0$, there exists $\delta > 0$ such that for all $x \in E$ with $d(x, x_0) < \delta$,
$$|f_N(x) - f_N(x_0)| < \frac{\varepsilon}{3}.$$

Step 3: Triangle inequality. For every $x \in E$ with $d(x, x_0) < \delta$, Steps 1 and 2 give
$$|f(x) - f(x_0)| \le |f(x) - f_N(x)| + |f_N(x) - f_N(x_0)| + |f_N(x_0) - f(x_0)| < \frac{\varepsilon}{2} + \frac{\varepsilon}{3} + \frac{\varepsilon}{2} = \varepsilon.$$
Since $x_0 \in E$ and $\varepsilon > 0$ were arbitrary, $f$ is continuous on $E$.
