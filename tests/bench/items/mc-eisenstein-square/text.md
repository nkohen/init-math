# Proof: x^4 + 2x^2 + 4 is irreducible with a splitting field of degree 4

Step 1: irreducibility. Take p = 2 in Eisenstein's criterion. The leading coefficient 1 is
odd, and the other coefficients, from x^3 down to the constant term, are 0, 2, 0 and 4, all
divisible by 2. So f is irreducible over Q.

Step 2: the roots. Put y = x^2. Then y^2 + 2y + 4 = 0 gives y = −1 ± √−3, that is
y = 2ω or y = 2ω̄, where ω = (−1 + √−3)/2 is a primitive cube root of unity. Let α be a root
with α^2 = 2ω. The four roots of f are ±α and ±β with β^2 = 2ω̄. Since
(2/α)^2 = 4/(2ω) = 2ω̄, we may take β = 2/α.

Step 3: the splitting field. All four roots ±α, ±2/α lie in Q(α), so the splitting field is
Q(α). By Step 1 and the degree of a simple extension, [Q(α) : Q] = deg f = 4.
