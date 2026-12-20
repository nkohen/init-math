# Proof: Telescoping sum $\sum_{k=1}^{n} \frac{1}{k(k+1)}$

Let $n \ge 1$.

Step 1: Partial fraction decomposition. For each integer $k$ with $1 \le k \le n$, multiplying out gives
$$\frac{1}{k} - \frac{1}{k + 1} = \frac{(k + 1) - k}{k(k + 1)} = \frac{1}{k(k + 1)}.$$

Step 2: Splitting the sum and shifting index. Summing Step 1 from $k = 1$ to $n$ yields
$$\sum_{k=1}^{n} \frac{1}{k(k + 1)} = \sum_{k=1}^{n} \frac{1}{k} - \sum_{k=1}^{n} \frac{1}{k + 1}.$$
Substituting $j = k + 1$ in the second sum gives
$$\sum_{k=1}^{n} \frac{1}{k + 1} = \sum_{j=2}^{n} \frac{1}{j},$$
so cancelling the overlapping terms $j = 2, \dots, n$ leaves only the $k = 1$ term from the first sum and the $j = n + 1$ term from the second sum, giving $1 - \frac{1}{n + 1}$.
