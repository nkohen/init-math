# Proof: there are (p^2 − p)/2 monic irreducible quadratics over F_p

A monic quadratic g = x^2 + b x + c over F_p is irreducible exactly when it has no root in F_p.
Completing the square, 4g = (2x + b)^2 − (b^2 − 4c), so g has a root in F_p exactly when its
discriminant Δ = b^2 − 4c is a square in F_p (0 included).

Fix b ∈ F_p. As c runs over F_p, the discriminant Δ = b^2 − 4c runs over all of F_p, because
c ↦ b^2 − 4c is a bijection of F_p. Among the p elements of F_p, 0 and (p − 1)/2 nonzero
elements are squares, so exactly p − 1 − (p − 1)/2 = (p − 1)/2 of them are non-squares.
Hence for each b exactly (p − 1)/2 values of c give an irreducible polynomial.

Summing over the p choices of b, the number of monic irreducible quadratics is
p(p − 1)/2 = (p^2 − p)/2.
