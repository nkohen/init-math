# Proof

Let a, b, c be nonnegative real numbers with a + b + c = 3, and suppose that b lies between a
and c, that is,

  (b - a)(b - c) <= 0.

We show that L(a, b, c) = a^2 b + b^2 c + c^2 a + abc <= 4.

Compare L with b(a + c)^2 = a^2 b + 2abc + b c^2:

  L - b(a + c)^2 = b^2 c + c^2 a - abc - b c^2 = c(b^2 - ab - bc + ca) = c(b - a)(b - c).

Since c >= 0 and (b - a)(b - c) <= 0, we get L <= b(a + c)^2 = b(3 - b)^2.

It remains to bound g(b) = b(3 - b)^2 for 0 <= b <= 3:

  4 - g(b) = 4 - 9b + 6b^2 - b^3 = (1 - b)^2 (4 - b) >= 0.

Hence L <= 4 for every nonnegative triple with a + b + c = 3 in which b lies between a and c.
Equality forces b = 1 and c(b - a)(b - c) = 0: either c = 0, giving (a, b, c) = (2, 1, 0), or
b = a or b = c, giving (1, 1, 1). So equality holds exactly at (1, 1, 1) and (2, 1, 0); the
second shows that the bound cannot be improved even when one variable is zero.
