pf. g = least prim root mod p (exists, (Z/p)^x cyclic), 1<g<p. k=1 fine.

p^2: ord_{p^2}(g) is a multiple of p-1 and divides phi(p^2) = p(p-1), so = p-1 or p(p-1);
= p(p-1) as soon as g^{p-1} != 1 mod p^2, which is the standard lifting step for a prim root
1<g<p. so g^{p-1} = 1+pt, p∤t, g prim root mod p^2.

induction: g^{p^{k-2}(p-1)} = 1 + p^{k-1} t_k, p∤t_k (k>=2). k=2 above. raise to p-th power:
(1+p^{k-1}t_k)^p = 1 + p^k t_k + C(p,2)p^{2k-2}t_k^2 + ... + p^{p(k-1)}t_k^p.
C(p,2) term: p | C(p,2) so div by p^{2k-1}, 2k-1>=k+1. j-th term for 2<j<p: p^{1+j(k-1)};
last p^{p(k-1)}; both >= 3(k-1) >= k+1 (p>=3, k>=2). so = 1 + p^k t_{k+1}, t_{k+1} = t_k mod p,
so != 0 mod p.

k>=2: ord_{p^k}(g) multiple of p-1, divides p^{k-1}(p-1), so p^j(p-1), j<=k-1. j<=k-2 would
give g^{p^{k-2}(p-1)} = 1 mod p^k, contra induction. so j=k-1, prim root mod p^k. qed
