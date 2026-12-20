# Proof: deleting any vertex leaves a perfect matching

Let n = 2k + 1. Then n ≥ 3, and the minimum degree of G is at least k = ⌊n/2⌋, the largest
integer not exceeding n/2. Since degrees are integers, this is the form Dirac's condition
takes for a graph with an odd number of vertices, so by Dirac's theorem G has a Hamiltonian
cycle C = (v_1, v_2, ..., v_n, v_1).

Let v be any vertex; relabel C so that v = v_n. Removing v_n from C leaves the path
v_1 v_2 ⋯ v_(n−1), which passes through every vertex of G − v and uses only edges of G − v.
It has n − 1 = 2k vertices, so the k edges v_1v_2, v_3v_4, ..., v_(2k−1)v_(2k) are pairwise
disjoint and cover every vertex of G − v. They form a perfect matching of G − v.
