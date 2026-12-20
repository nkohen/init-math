# Literature record: Möbius inversion

- source: T. M. Apostol, Introduction to Analytic Number Theory (Springer, 1976), Chapter 2
- kind: published (textbook)
- local copy: wiki/raw/local/apostol-ch2.md
- read: firsthand

## Quoted statement

Möbius inversion formula (Apostol, Chapter 2). The equation

  f(n) = sum_{d | n} g(d)

implies

  g(n) = sum_{d | n} f(d) mu(d).

Conversely, the second equation implies the first.

## Use in this project

work/totient-sums/notes.md: Gauss's identity sum_{d | n} phi(d) = n is the first equation
with g = phi and f(n) = n, so inversion gives

  phi(n) = sum_{d | n} d mu(n/d) = n sum_{d | n} mu(d) / d.
