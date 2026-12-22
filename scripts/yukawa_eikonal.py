#!/usr/bin/env python3
"""Eikonal sum for the exchange of one massive particle (Yukawa interaction) at high energy: phase, terms order by order in the coupling, full sum, total and elastic cross sections, amplitude at finite momentum transfer, and how far a sum cut at some order is off in the real and in the imaginary part; --selftest.

Why: an error quoted for a sum cut at some order is usually one number, that of the modulus or of the complex
number.  In the eikonal sum the odd orders are real and the even orders imaginary, so the two parts converge at
different rates and one number for |f| hides the slower one.  This prints both.

Conventions (units: the mass m of the exchanged particle = 1)
    dσ/dt = |f(t)|^2/16π,  σ_tot = Im f(0),  t = -q^2
    Born term  f_1(t) = -8π a/(1 + q^2)             a = strength; a > 0 repels, a < 0 attracts
    phase      χ(b) = (1/2) ∫ d^2q/(2π)^2 e^{iq·b} f_1(-q^2) = -2 a K_0(b)
    sum        f(t) = -2i ∫ d^2b e^{-iq·b} (e^{iχ(b)} - 1)
    order n    f_n(0) = -2i · i^n/n! · 2π (-2a)^n ∫_0^∞ b K_0(b)^n db;   f_2(0) = 4π i a^2
A real phase has no inelastic part: σ_tot = σ_el.  The eikonal sums ladder and crossed-ladder exchange at high energy
and small angle; it is not the full amplitude of a field theory, so agreement with it does not prove a statement
"to all orders" about that amplitude.

Usage
    from yukawa_eikonal import order, forward, amplitude, partial_sums
    python3 yukawa_eikonal.py --strength 0.3 --orders 6
    python3 yukawa_eikonal.py --selftest
Needs SciPy and NumPy.
"""
from __future__ import annotations

import argparse
import math
import sys

import numpy as np
from scipy import integrate
from scipy.special import j0, k0

_EDGES = [0.0, 1e-8, 1e-4, 1e-2, 0.1, 0.5, 1.5, 4.0, 10.0, 25.0, 60.0]


def _radial(fn) -> float:
    """∫_0^∞ b fn(b) db for a function that falls like K_0 at large b and is at most a power of log b at small b."""
    return sum(integrate.quad(lambda b: b * fn(b), lo, hi, epsabs=1e-14, epsrel=1e-12, limit=400)[0]
               for lo, hi in zip(_EDGES, _EDGES[1:]))


def phase(b, a: float):
    return -2 * a * k0(b)


def moment(n: int) -> float:
    """∫_0^∞ b K_0(b)^n db (1 and 1/2 for n = 1, 2)."""
    return _radial(lambda b: k0(b) ** n)


def order(n: int, a: float) -> complex:
    """Term of order a^n of the forward amplitude f(0)."""
    return -2j * 1j ** n / math.factorial(n) * 2 * math.pi * (-2 * a) ** n * moment(n)


def amplitude(q: float, a: float) -> complex:
    """f(-q^2), all orders."""
    re = 4 * math.pi * _radial(lambda b: j0(q * b) * math.sin(phase(b, a)))
    im = 8 * math.pi * _radial(lambda b: j0(q * b) * math.sin(phase(b, a) / 2) ** 2)
    return complex(re, im)


def forward(a: float) -> dict:
    """f(0), its Born term, σ_tot, σ_el (from the profile) and Re f/Im f."""
    f = amplitude(0.0, a)
    el = 2 * math.pi * _radial(lambda b: 4 * math.sin(phase(b, a) / 2) ** 2)
    return {"f": f, "born": -8 * math.pi * a, "sigma_tot": f.imag, "sigma_el": el, "ratio": f.real / f.imag}


def partial_sums(a: float, n_max: int) -> list[tuple[int, complex, float, float, float]]:
    """(n, sum of the orders 1..n, relative error of the real part, of the imaginary part, of the modulus)."""
    full, part, rows = forward(a)["f"], 0j, []
    for n in range(1, n_max + 1):
        part += order(n, a)
        rows.append((n, part, part.real / full.real - 1, part.imag / full.imag - 1, abs(part) / abs(full) - 1))
    return rows


def selftest() -> int:
    ok = {}
    zeta3 = 1.2020569031595942
    ok["moments 1, 1/2, 7ζ(3)/8"] = all(abs(moment(n) / w - 1) < 1e-9 for n, w in ((1, 1.0), (2, 0.5), (4, 7 * zeta3 / 8)))
    a = 0.3
    ok["first two orders"] = abs(order(1, a) / (-8 * math.pi * a) - 1) < 1e-9 and abs(order(2, a) / (4j * math.pi * a * a) - 1) < 1e-9
    # the phase is the transform of the Born amplitude: b-space convolution done in momentum space
    born = lambda q: -8 * math.pi * a / (1 + q * q)
    b0 = 1.3
    n = np.arange(0, 4000)
    edges = np.concatenate([[0.0], (n + 0.75) * math.pi / b0])          # near the zeros of J_0: an alternating series
    parts = [integrate.quad(lambda q: q * j0(q * b0) * born(q), lo, hi)[0] for lo, hi in zip(edges[:60], edges[1:61])]
    s = np.cumsum(parts)
    for _ in range(12):
        s = (s[1:] + s[:-1]) / 2
    ok["phase = transform of the Born term"] = abs(s[-1] / (4 * math.pi) / phase(b0, a) - 1) < 1e-6
    fw = forward(a)
    ok["optical theorem, real phase"] = abs(fw["sigma_tot"] / fw["sigma_el"] - 1) < 1e-9
    # σ_el again from the angular distribution, ∫ dt |f|^2/16π (Parseval): a route that uses f away from t = 0
    q, w = np.polynomial.legendre.leggauss(60)
    u, w = (q + 1) / 2, w / 2                                               # q = u/(1-u) on (0, ∞)
    qs, jac = u / (1 - u), 1 / (1 - u) ** 2
    cut = qs < 60
    el = sum(wi * ji * 2 * qi * abs(amplitude(qi, a)) ** 2 / (16 * math.pi) for qi, wi, ji in zip(qs[cut], w[cut], jac[cut]))
    ok["σ_el from the angular distribution"] = abs(el / fw["sigma_el"] - 1) < 2e-3
    ok["weak coupling: Born term"] = abs(amplitude(0.7, 1e-4) / (-8 * math.pi * 1e-4 / 1.49) - 1) < 1e-3
    ok["sign of a: real part odd, imaginary part even"] = abs(amplitude(0.5, a) + amplitude(0.5, -a).conjugate()) < 1e-9
    rows = partial_sums(a, 8)
    ok["partial sums converge"] = max(abs(rows[-1][2]), abs(rows[-1][3])) < 1e-4
    ok["foil: the modulus hides the slower part"] = abs(rows[2][3]) > 10 * abs(rows[2][4]) and abs(rows[2][3]) > 10 * abs(rows[2][2])
    failed = [k for k, v in ok.items() if not v]
    print("selftest:", "PASS" if not failed else f"FAIL {failed}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strength", type=float, help="a of the Born term -8π a/(m² + q²)")
    ap.add_argument("--orders", type=int, default=6)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if args.strength is None:
        ap.error("give --strength or --selftest")
    fw = forward(args.strength)
    print(f"f(0) = {fw['f']:.6g} /m²   Re f(0)/Born = {fw['f'].real / fw['born']:.4f}   Re/Im = {fw['ratio']:.4f}")
    print(f"σ_tot = {fw['sigma_tot']:.6g} /m²   second order 4π a² = {4 * math.pi * args.strength ** 2:.6g}   ratio {fw['sigma_tot'] / (4 * math.pi * args.strength ** 2):.4f}")
    print("orders kept   Re error   Im error   |f| error")
    for n, _, re, im, mod in partial_sums(args.strength, args.orders):
        print(f"  1..{n:<8d} {re:+9.4f}  {im:+9.4f}  {mod:+9.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
