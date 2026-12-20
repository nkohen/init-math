# Proof: Passing limits inside the integral on $[0, 1]$

Let $(f_n)_{n \ge 1}$ be a sequence of continuous functions on $[0, 1]$ converging pointwise to a continuous function $f : [0, 1] \to \mathbb{R}$.

Step 1: Boundedness on the compact interval. Since $f$ is continuous on the compact interval $[0, 1]$, the extreme value theorem ensures that $f$ is bounded: there exists $M = \sup_{x \in [0, 1]} |f(x)| < \infty$ such that $|f(x)| \le M$ for all $x \in [0, 1]$. Moreover, each individual $f_n$ is continuous on $[0, 1]$ and therefore bounded by some $M_n < \infty$.

Step 2: Passing the limit under the integral sign. Because $f_n(x) \to f(x)$ pointwise on $[0, 1]$ and the limit function $f$ satisfies the uniform bound $|f(x)| \le M$ on $[0, 1]$ while each $f_n$ is continuous and integrable, the bounded convergence property on $[0, 1]$ applies and yields
$$\lim_{n \to \infty} \int_0^1 f_n(x)\,dx = \int_0^1 \lim_{n \to \infty} f_n(x)\,dx = \int_0^1 f(x)\,dx.$$
