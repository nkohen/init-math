# Proof: the iteration x ↦ log(1 + e^x) converges from every start

Let T(x) = log(1 + e^x), a smooth map R → R. Its derivative is

  T'(x) = e^x / (1 + e^x),

and 0 < T'(x) < 1 for every real x, since 0 < e^x < 1 + e^x.

T is a contraction of R. For x ≠ y, the mean value theorem gives a ξ between x and y with

  |T(x) − T(y)| = T'(ξ) |x − y| < |x − y|,

so T shrinks every distance, with the factor T'(ξ) < 1.

R with the distance |x − y| is a nonempty complete metric space, and T maps R into R. By the
Banach fixed-point theorem T has exactly one fixed point x*, and for every starting value
x_0 = a the sequence x_(n+1) = T(x_n) converges to x*. This is the claim.
