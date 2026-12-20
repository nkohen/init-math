# Proof: finite subgroups of GL_n(Z) of order prime to 3 embed in GL_n(F_3)

Reduction of entries modulo 3 gives a group homomorphism π : GL_n(Z) → GL_n(F_3); its image
lies in GL_n(F_3) because det A = ±1 reduces to a nonzero element of F_3. We show that the
kernel of π contains no element of finite order prime to 3 other than I. Then for a finite
subgroup G of GL_n(Z) whose order is not divisible by 3, every element of G has order dividing
|G|, hence prime to 3, so G ∩ ker π is trivial, π is injective on G, and G ≅ π(G) ≤ GL_n(F_3).

Suppose A ≠ I lies in ker π and has finite order m with 3 ∤ m. Pick a prime q dividing m;
then q ≠ 3, and A^(m/q) lies in ker π and has order q, so we may assume A has prime order
q ≠ 3. As A ≡ I (mod 3) and A ≠ I, there is a largest k ≥ 1 with A ≡ I (mod 3^k), and we
write A = I + 3^k B with B an integer matrix, B ≢ 0 (mod 3). Since I and B commute, the
binomial theorem gives

  0 = A^q − I = q 3^k B + C(q,2) 3^(2k) B^2 + ... + 3^(qk) B^q.

Every term after the first is divisible by 3^(2k), hence by 3^(k+1), so
q 3^k B ≡ 0 (mod 3^(k+1)), i.e. qB ≡ 0 (mod 3); as 3 does not divide q, B ≡ 0 (mod 3), a
contradiction.

So π is injective on every finite subgroup of GL_n(Z) of order prime to 3. Finally,
|GL_n(F_3)| is the number of ordered bases of F_3^n, which is
(3^n − 1)(3^n − 3)···(3^n − 3^(n−1)), and by Lagrange's theorem the order of such a G ≅ π(G)
divides it. (Reduction modulo 2 would not do: −I lies in its kernel; for the prime 2 the
estimate above needs 2k ≥ k + 2 when q = 2, which fails at k = 1.)
