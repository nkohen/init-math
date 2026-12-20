pf.

EX_i=0, EX_i^2=1, pairwise indep => EX_iX_j = 0 (i!=j) so ES^2 = n, same variance as
indep signs, so expect the subgaussian tail. exp moment method:

lam>0, Markov on e^{lam S}: P(S>=t) <= e^{-lam t} E e^{lam S}.

e^{lam S} = prod e^{lam X_i}; factors are bdd fns of distinct X_i so indep, E prod = prod E:
E e^{lam S} = prod E e^{lam X_i} = (cosh lam)^n.

cosh lam = sum lam^{2k}/(2k)! <= sum lam^{2k}/(2^k k!) = e^{lam^2/2}  [(2k)! >= 2^k k!]

=> P(S>=t) <= exp(-lam t + n lam^2/2), take lam = t/n: exponent -t^2/n + t^2/2n = -t^2/2n.
so P(S>=t) <= exp(-t^2/(2n)). (t>n trivial, LHS=0.)
