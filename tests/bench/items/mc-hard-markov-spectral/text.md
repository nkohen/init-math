# Proof: Total-variation mixing bound from real eigenvalues

Step 1: Density representation in $L^2(\pi)$. By the Perron-Frobenius theorem, $\pi_i > 0$ for every $i = 1, \dots, n$. Define the relative density vector $h^{(t)} \in \mathbb{R}^n$ at time $t \ge 0$ by $h^{(t)}_i = (\mu P^t)_i / \pi_i$. Since $\mu P^t$ is a probability distribution, $\langle h^{(t)}, \mathbf{1} \rangle_\pi = \sum_{i=1}^n \pi_i h^{(t)}_i = \sum_{i=1}^n (\mu P^t)_i = 1$, so $h^{(t)} - \mathbf{1}$ lies in the $\pi$-orthogonal complement $V = \mathbf{1}^\perp = \{v \in \mathbb{R}^n : \langle v, \mathbf{1} \rangle_\pi = 0\}$.

Step 2: Total variation bound via $L^2(\pi)$. By definition of total variation distance and Cauchy-Schwarz in $L^2(\pi)$,
$$\|\mu P^t - \pi\|_{\mathrm{TV}} = \frac{1}{2} \sum_{i=1}^n |(\mu P^t)_i - \pi_i| = \frac{1}{2} \sum_{i=1}^n \pi_i |h^{(t)}_i - 1| \le \frac{1}{2} \|h^{(t)} - \mathbf{1}\|_{L^2(\pi)}.$$

Step 3: Evolution via the time-reversal matrix. Define $P^* \in \mathbb{R}^{n \times n}$ by $P^*_{ij} = \pi_j P_{ji} / \pi_i$. For each $i$,
$$(P^* h^{(t)})_i = \sum_{j=1}^n \frac{\pi_j P_{ji}}{\pi_i} \frac{(\mu P^t)_j}{\pi_j} = \frac{1}{\pi_i} \sum_{j=1}^n (\mu P^t)_j P_{ji} = \frac{(\mu P^{t+1})_i}{\pi_i} = h^{(t+1)}_i.$$
Moreover, $P^* \mathbf{1} = \mathbf{1}$ (because $\pi P = \pi$), and $\langle P^* v, \mathbf{1} \rangle_\pi = \langle v, P \mathbf{1} \rangle_\pi = \langle v, \mathbf{1} \rangle_\pi = 0$ for all $v \in V$, so $V$ is $P^*$-invariant.

Step 4: Spectrum of $P^*$ on $V$. Writing $D_\pi = \operatorname{diag}(\pi_1, \dots, \pi_n)$, we have $P^* = D_\pi^{-1} P^T D_\pi$, so $P^*$ is similar to $P^T$ and therefore has the exact same eigenvalues (with the same algebraic multiplicities) as $P$. Since $\mathbf{1}$ spans the $1$-eigenspace of $P^*$ and $1$ is simple by Perron-Frobenius, every eigenvalue $\lambda$ of the restriction $P^*|_V : V \to V$ is real and satisfies $|\lambda| \le \rho$.

Step 5: Operator norm contraction on $V$. Applying the spectral operator-norm theorem to the restricted operator $P^*|_V$ on $(V, \langle \cdot, \cdot \rangle_\pi)$, since every eigenvalue $\lambda$ of $P^*|_V$ is real with $|\lambda| \le \rho$, we obtain $\|P^* v\|_{L^2(\pi)} \le \rho \|v\|_{L^2(\pi)}$ for all $v \in V$.

Step 6: Iteration to time $t$. Since $h^{(0)} - \mathbf{1} \in V$ and $h^{(t)} - \mathbf{1} = (P^*)^t (h^{(0)} - \mathbf{1})$ by Step 3, repeated application of Step 5 yields
$$\|h^{(t)} - \mathbf{1}\|_{L^2(\pi)} \le \rho^t \|h^{(0)} - \mathbf{1}\|_{L^2(\pi)} = \rho^t \sqrt{\sum_{i=1}^n \pi_i \left(\frac{\mu_i}{\pi_i} - 1\right)^2} = \rho^t \sqrt{\sum_{i=1}^n \frac{(\mu_i - \pi_i)^2}{\pi_i}}.$$
Substituting this into Step 2 proves the claim.
