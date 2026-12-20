# Proof: Positive definiteness and determinant via Schur complement

Step 1: Invertibility and symmetry of $A^{-1}$ and $S$. Because $A \in \mathbb{R}^{p \times p}$ is symmetric positive definite, all eigenvalues of $A$ are strictly positive, so $0$ is not an eigenvalue of $A$ and $A^{-1}$ exists. Taking transposes in $A A^{-1} = I_p$ with $A^T = A$ gives $(A^{-1})^T A = I_p$, so $(A^{-1})^T = A^{-1}$. Since $M$ is symmetric, $C^T = C$, whence $S^T = C^T - B^T (A^{-1})^T B = C - B^T A^{-1} B = S$; thus $S$ is symmetric.

Step 2: Block congruence factorization. Define the $(p+q) \times (p+q)$ block lower-triangular matrix
$$L = \begin{pmatrix} I_p & 0 \\ -B^T A^{-1} & I_q \end{pmatrix}.$$
Multiplying out the blocks using $(A^{-1})^T = A^{-1}$ from Step 1 gives
$$L M L^T = \begin{pmatrix} I_p & 0 \\ -B^T A^{-1} & I_q \end{pmatrix} \begin{pmatrix} A & B \\ B^T & C \end{pmatrix} \begin{pmatrix} I_p & -A^{-1} B \\ 0 & I_q \end{pmatrix} = \begin{pmatrix} A & B \\ 0 & C - B^T A^{-1} B \end{pmatrix} \begin{pmatrix} I_p & -A^{-1} B \\ 0 & I_q \end{pmatrix} = \begin{pmatrix} A & 0 \\ 0 & S \end{pmatrix}.$$

Step 3: Invertibility of $L$. Direct multiplication verifies that
$$L^{-1} = \begin{pmatrix} I_p & 0 \\ B^T A^{-1} & I_q \end{pmatrix}$$
satisfies $L L^{-1} = L^{-1} L = I_{p+q}$, and since $L$ is block lower-triangular with identity diagonal blocks, $\det(L) = \det(L^T) = 1$.

Step 4: Congruence preserves positive definiteness. Set $D = \operatorname{diag}(A, S) = L M L^T$. Because $L^T$ is invertible by Step 3, the map $w \mapsto L^T w$ is a linear bijection on $\mathbb{R}^{p+q}$ taking nonzero vectors to nonzero vectors. For every $w \in \mathbb{R}^{p+q} \setminus \{0\}$, $w^T D w = (L^T w)^T M (L^T w)$. Hence $M \succ 0$ if and only if $D \succ 0$.

Step 5: Block-diagonal positive definiteness equivalence. Writing $w = (u, v)$ with $u \in \mathbb{R}^p$ and $v \in \mathbb{R}^q$, we have $w^T D w = u^T A u + v^T S v$. If $D \succ 0$, taking $u = 0$ and $v \ne 0$ gives $v^T S v > 0$, so $S \succ 0$. Conversely, if $S \succ 0$, then since $A \succ 0$ by hypothesis, for every $(u, v) \ne (0, 0)$ either $u \ne 0$ or $v \ne 0$, so $u^T A u \ge 0$ and $v^T S v \ge 0$ with at least one strict inequality, giving $w^T D w > 0$. By Step 4, $M \succ 0$ if and only if $S \succ 0$.

Step 6: Determinant formula. Taking determinants in $L M L^T = \operatorname{diag}(A, S)$ from Step 2 and using $\det(L) = \det(L^T) = 1$ from Step 3 together with multiplicativity of determinants and the block-diagonal determinant identity gives
$$\det(M) = \det(L)\det(M)\det(L^T) = \det(L M L^T) = \det(A)\det(S).$$
