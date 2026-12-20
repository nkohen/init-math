# Proof: the centralizer of a generic n x n complex matrix has dimension at least n

Let L_A : M_n(C) → M_n(C) be the linear map L_A(X) = AX − XA. The matrices commuting with A
form ker L_A, so the claim is that dim ker L_A ≥ n, that is, rank L_A ≤ n^2 − n.

Suppose first that A has n distinct eigenvalues. Its minimal polynomial has each of them as a
root, so it has degree n, and therefore I, A, ..., A^(n−1) are linearly independent. All of
them commute with A, so dim ker L_A ≥ n.

These matrices are generic. A has n distinct eigenvalues exactly when the discriminant of its
characteristic polynomial is nonzero. This discriminant is a polynomial Δ in the entries of
A, and it is not identically zero, as Δ(diag(1, 2, ..., n)) ≠ 0. So the set {Δ ≠ 0} is open
in M_n(C) = C^(n^2); and since a polynomial that vanishes on a nonempty open subset of
C^(n^2) is identically zero, it is also dense.

Hence dim ker L_A ≥ n for every A in the dense open set {Δ ≠ 0}, that is, for a generic
complex matrix A. (The bound is attained there, e.g. by diag(1, 2, ..., n), whose centralizer
consists of the diagonal matrices.)
