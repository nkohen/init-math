# Proof: more than n^2/4 edges force a triangle

Induction on n. For n ≤ 2 there is nothing to prove: a simple graph on n ≤ 2 vertices has at
most n(n − 1)/2 ≤ n^2/4 edges. For n = 3, a graph with more than 9/4 edges has all 3 possible
edges, so it is a triangle.

Let n ≥ 4, and let G have n vertices and e > n^2/4 edges. As e is an integer,
e ≥ ⌊n^2/4⌋ + 1. Let v be a vertex of minimum degree δ. By the handshake lemma δ ≤ 2e/n, so
G − v has n − 1 vertices and

  e − δ ≥ e − 2e/n = e(n − 2)/n

edges. We claim e(n − 2)/n > (n − 1)^2/4. The left side increases with e, so it suffices to
take e = ⌊n^2/4⌋ + 1. For n = 2m even this is e = m^2 + 1, and

  e(n − 2)/n − (n − 1)^2/4 = (m^2 + 1)(m − 1)/m − (m^2 − m + 1/4) = 3/4 − 1/m.

For n = 2m + 1 odd it is e = m^2 + m + 1, and

  e(n − 2)/n − (n − 1)^2/4 = (m^2 + m + 1)(2m − 1)/(2m + 1) − m^2 = (m − 1)/(2m + 1).

Since n ≥ 4 we have m ≥ 2 in both cases, so both differences are positive, which proves the
claim. So G − v has more than (n − 1)^2/4 edges, and by the induction hypothesis it contains a
triangle, which is also a triangle of G.
