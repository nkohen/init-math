# Proof: minimum degree k on 2k vertices gives a perfect matching

For k = 1, G has 2 vertices and minimum degree at least 1, so G is a single edge, which is a
perfect matching.

Let k ≥ 2 and n = 2k. Then n ≥ 4 ≥ 3 and the minimum degree of G is at least k = n/2, so by
Dirac's theorem G has a Hamiltonian cycle C = (v_1, v_2, ..., v_n, v_1). Since n = 2k is even,
the k edges v_1v_2, v_3v_4, ..., v_(2k−1)v_(2k) of C are pairwise disjoint and cover every
vertex of G. They form a perfect matching of G.
