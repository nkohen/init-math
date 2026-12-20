# Proof: the iteration x ↦ (1/2) log(1 + e^x) converges to log((1 + √5)/2)

Let T(x) = (1/2) log(1 + e^x), a smooth map R → R. Its derivative is

  T'(x) = e^x / (2(1 + e^x)),

and 0 < T'(x) < 1/2 for every real x, since 0 < e^x < 1 + e^x.

T is a contraction of R with constant 1/2. For x ≠ y, the mean value theorem gives a ξ between
x and y with

  |T(x) − T(y)| = T'(ξ) |x − y| ≤ (1/2) |x − y|.

R with the distance |x − y| is a nonempty complete metric space, and T maps R into R. By the
Banach fixed-point theorem T has exactly one fixed point x*, and for every starting value
x_0 = a the sequence x_(n+1) = T(x_n) converges to x*.

The fixed point: T(x) = x means log(1 + e^x) = 2x, that is e^(2x) = 1 + e^x. With u = e^x > 0
this is u^2 − u − 1 = 0, whose only positive root is u = (1 + √5)/2. So x* = log((1 + √5)/2).
