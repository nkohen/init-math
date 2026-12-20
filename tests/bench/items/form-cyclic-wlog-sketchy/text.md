proof (sketch)

S = sum a^3, P = a^2b+b^2c+c^2a, Q = ab^2+bc^2+ca^2, D = 2S+5P-7Q. want D>=0 for a,b,c>=0.

S,P,Q all invariant under (a,b,c)->(b,c,a) so D cyclic -> wlog a>=b>=c>=0.

shift all vars by t: d/dt S = 3(a^2+b^2+c^2), d/dt P = d/dt Q = a^2+b^2+c^2+2(ab+bc+ca)
=> d/dt D = 4(sum a^2) - 4(ab+bc+ca) = 2((a-b)^2+(b-c)^2+(c-a)^2), only depends on
differences so D linear in t. t=-c:

D(a,b,c) = D(a-c,b-c,0) + 2c((a-b)^2+(b-c)^2+(c-a)^2)

2nd term >=0. first: x=a-b>=0, y=b-c>=0, so it's D(x+y,y,0); P,Q one term each,

D(x+y,y,0) = 2(x+y)^3+2y^3+5(x+y)^2y-7(x+y)y^2 = 2x^3+11x^2y+9xy^2+2y^3 >= 0 (coeffs >=0).

so D = 4c(x^2+xy+y^2) + 2x^3+11x^2y+9xy^2+2y^3 >= 0, =0 iff x=y=0 iff a=b=c
(check D(1,1,1)=6+15-21=0). done
