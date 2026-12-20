# Literature record: Jacobi's four-square theorem

- source: G. H. Hardy and E. M. Wright, An Introduction to the Theory of Numbers, Chapter XX
- kind: published (textbook)
- local copy: wiki/raw/local/hardy-wright-ch20.md
- read: firsthand

## Quoted statement

Jacobi's theorem (Hardy and Wright, Chapter XX). Let r_4(n) be the number of representations
of n as x_1^2 + x_2^2 + x_3^2 + x_4^2 with x_1, ..., x_4 integers, representations that differ
in the order or the signs of the x_i counted as distinct, and sigma(n) the sum of the divisors
of n. For n >= 1, r_4(n) = 8 sigma(n) if n is odd, and r_4(n) = 24 sigma(m) if n is even, m
being the largest odd divisor of n.

## Use in this project

work/four-squares/notes.md uses the equivalent form, for n >= 1,

  r_4(n) = 8 sum_{d | n, 4 ∤ d} d.

(For n odd every divisor is prime to 4, giving 8 sigma(n). For n = 2^a m with a >= 1 and m
odd, the divisors not divisible by 4 are the d and 2d with d | m, which sum to 3 sigma(m),
giving 24 sigma(m).) For example r_4(1) = 8, r_4(2) = 24 and r_4(4) = 24.
