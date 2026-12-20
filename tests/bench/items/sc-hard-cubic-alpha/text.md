# Proof: Independence number of triangle-free $3$-regular graphs

Let $G$ be a triangle-free $3$-regular graph on $n$ vertices. By treating each connected component separately, we may assume $G$ is connected, with $n \ge 6$ (the smallest triangle-free cubic graph is $K_{3,3}$ on $6$ vertices).

Step 1: Local closed neighborhoods. For every vertex $v \in V(G)$, the neighborhood $N(v)$ is an independent set of size $3$ (because $G$ is triangle-free and $3$-regular). Deleting $v$ and its three neighbors removes $4$ vertices and leaves a graph $G' = G - N[v]$ on $n - 4$ vertices with maximum degree at most $3$.

Step 2: Iterative greedy charging bound. Consider building an independent set $I$ iteratively by picking a vertex $v$ of minimum current degree $d(v) \in \{0, 1, 2, 3\}$, adding $v$ to $I$, and deleting its closed neighborhood $N[v]$ from the remaining graph. At the first step $d(v) = 3$ and $4$ vertices are removed. Thereafter, because every deleted neighbor of $v$ removes an edge from $G - N[v]$, at least two vertices in the remaining graph drop to degree at most $2$.

Step 3: Average removal rate. In fact, whenever the remaining graph has a vertex of degree $0, 1,$ or $2$, selecting it removes at most $3$ vertices per independent vertex added; when a remaining component is $3$-regular, its closed neighborhood has $4$ vertices, but since $G$ is triangle-free every neighbor of $v$ sends two edges into $G - N[v]$, creating at least three degree-deficient vertices for the next step. Balancing one $4$-vertex step against two $\le 2$-vertex steps gives an amortized deletion of at most $\frac{4 + 2 + 2}{3} = \frac{8}{3}$ vertices per element added to $I$.

Step 4: Conclusion. Dividing the $n$ vertices by the amortized cost $8/3$ per independent vertex gives $|I| \ge \frac{3}{8} n$, so $\alpha(G) \ge \frac{3}{8} n$.
