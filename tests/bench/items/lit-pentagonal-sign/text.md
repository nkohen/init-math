# Literature record: Euler's pentagonal number theorem

- source: G. E. Andrews, The Theory of Partitions (Addison-Wesley, 1976), Chapter 1
- kind: published (monograph)
- local copy: wiki/raw/local/andrews-partitions.md
- read: firsthand

## Quoted statements

Andrews, Theorem 1.1 (Euler). For |q| < 1, sum_{n>=0} p(n) q^n = prod_{n>=1} (1 - q^n)^(-1).

Andrews, Corollary 1.7 (Euler's pentagonal number theorem). For |q| < 1,

  prod_{n>=1} (1 - q^n) = sum_{k=-infinity}^{infinity} (-1)^(k+1) q^(k(3k-1)/2).

## Use in this project

work/partition-recurrence/notes.md: multiplying the two identities and comparing
coefficients gives Euler's recurrence for n >= 1,

  p(n) = p(n-1) + p(n-2) - p(n-5) - p(n-7) + p(n-12) + p(n-15) - ...,

with p(m) = 0 for m < 0.
