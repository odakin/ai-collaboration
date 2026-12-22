#!/usr/bin/env python3
"""Spinor bilinears between helicity states at given momenta: Dirac spinors u(p, λ), the current ū(p')γ^μ u(p), and the contracted product of two currents for all 16 helicity combinations of a two-body collision, for checking printed high-energy, forward or spin-flip limits of an exchange amplitude; --selftest.

Why: an exchange amplitude is often quoted by one limit of (ū_3 γ^μ u_1)(ū_4 γ_μ u_2), "2s times Kronecker deltas in the
helicities", with a remark on the size of the flips.  The limit, the sign and the size of what is dropped follow from
explicit spinors in a few lines, and explicit spinors also show which phase convention a printed relation needs.

Conventions (metric +,-,-,-; Dirac representation; ħ = c = 1)
    (p̸ - m) u(p, λ) = 0,   u†u = 2E,   (σ·p̂) χ_λ = λ χ_λ,   λ = ±1 (twice the helicity)
    χ_+(θ, φ) = (cos θ/2, e^{iφ} sin θ/2),   χ_-(θ, φ) = (-e^{-iφ} sin θ/2, cos θ/2)
    forward, equal helicities:  ū γ^μ u = 2 p^μ,  so the contracted product is 4 p_1·p_2 = 2 (s - m_1^2 - m_2^2)
    In a metric -,+,+,+ the contracted product changes sign.
Phases: at θ = π the two-spinors depend on φ, so the phase of an amplitude with a particle along -z is a convention
(the "second particle" phase of the helicity formalism).  Compare moduli, or pass the two-spinors of the text.

Usage
    from helicity_bilinears import spinor, current, contract, table, com_momenta
    p1, p2, p3, p4 = com_momenta(P, theta)                    # head-on collision along z, scattering in the x-z plane
    T = table(p1, p2, p3, p4, m13, m24)                       # {(λ1, λ2, λ3, λ4): complex}
    python3 helicity_bilinears.py --momentum 5 --mass 1 --theta 0.1
    python3 helicity_bilinears.py --selftest
Spinor-free cross-checks of a spin sum (traces) are in the selftest.  For γ-matrix identities in the metric -,+,+,+ see
dirac_algebra.py.  NumPy only.
"""
from __future__ import annotations

import argparse
import itertools
import sys

import numpy as np

_S = (np.array([[0, 1], [1, 0]], complex), np.array([[0, -1j], [1j, 0]], complex), np.array([[1, 0], [0, -1]], complex))
_I, _O = np.eye(2, dtype=complex), np.zeros((2, 2), complex)
GAMMA = [np.block([[_I, _O], [_O, -_I]])] + [np.block([[_O, s], [-s, _O]]) for s in _S]      # γ^0 .. γ^3
METRIC = np.diag([1.0, -1.0, -1.0, -1.0])


def two_spinor(direction, lam: int):
    """Eigenvector of σ·n̂ with eigenvalue lam = ±1 (n̂ = ẑ when the direction is the zero vector)."""
    n = np.asarray(direction, float)
    r = np.linalg.norm(n)
    th, ph = (np.arccos(np.clip(n[2] / r, -1, 1)), np.arctan2(n[1], n[0])) if r else (0.0, 0.0)
    if lam == 1:
        return np.array([np.cos(th / 2), np.exp(1j * ph) * np.sin(th / 2)])
    return np.array([-np.exp(-1j * ph) * np.sin(th / 2), np.cos(th / 2)])


def spinor(p, m: float, lam: int, chi=None):
    """u(p, λ) for a three-momentum p; chi replaces the two-spinor (an eigenvector of σ·p̂ in another phase convention)."""
    p = np.asarray(p, float)
    E, P = np.sqrt(p @ p + m * m), np.linalg.norm(p)
    chi = two_spinor(p, lam) if chi is None else np.asarray(chi, complex)
    return np.concatenate([np.sqrt(E + m) * chi, lam * P / np.sqrt(E + m) * chi])


def current(u_out, u_in):
    """ū_out γ^μ u_in, μ = 0..3 (upper index)."""
    bar = np.conj(u_out) @ GAMMA[0]
    return np.array([bar @ g @ u_in for g in GAMMA])


def contract(a, b) -> complex:
    return complex(a @ METRIC @ b)


def table(p1, p2, p3, p4, m13: float, m24: float) -> dict:
    """(ū_3 γ^μ u_1)(ū_4 γ_μ u_2) for every helicity combination, keyed by (λ1, λ2, λ3, λ4)."""
    u = {(k, h): spinor(p, m, h) for k, (p, m) in enumerate(((p1, m13), (p2, m24), (p3, m13), (p4, m24)), 1) for h in (1, -1)}
    return {(a, b, c, d): contract(current(u[3, c], u[1, a]), current(u[4, d], u[2, b]))
            for a, b, c, d in itertools.product((1, -1), repeat=4)}


def com_momenta(P: float, theta: float):
    k, n = np.array([0, 0, P]), P * np.array([np.sin(theta), 0, np.cos(theta)])
    return k, -k, n, -n


def four(p, m: float):
    p = np.asarray(p, float)
    return np.concatenate([[np.sqrt(p @ p + m * m)], p])


def spin_sum_trace(p1, p2, p3, p4, m13: float, m24: float) -> float:
    """Sum over all helicities of |product|^2 from traces, without spinors."""
    slash = lambda q: sum(METRIC[i, i] * q[i] * GAMMA[i] for i in range(4))
    P1, P3, P2, P4 = four(p1, m13), four(p3, m13), four(p2, m24), four(p4, m24)
    one = np.eye(4)
    total = 0.0
    for i, j in itertools.product(range(4), repeat=2):
        L = np.trace((slash(P3) + m13 * one) @ GAMMA[i] @ (slash(P1) + m13 * one) @ GAMMA[j])
        R = np.trace((slash(P4) + m24 * one) @ GAMMA[i] @ (slash(P2) + m24 * one) @ GAMMA[j])
        total += (L * R).real * METRIC[i, i] * METRIC[j, j]
    return total


def selftest() -> int:
    rng = np.random.default_rng(5)
    ok, worst = {}, {k: 0.0 for k in ("Dirac equation", "normalization", "helicity", "forward current", "current conserved", "spin sum")}
    for _ in range(5):
        m, M = rng.uniform(0.2, 2, 2)
        P, th = rng.uniform(0.3, 6), rng.uniform(0.05, 3)
        p1, p2, p3, p4 = com_momenta(P, th)
        for p, mass in ((p1, m), (p4, M), (rng.normal(size=3), m)):
            q = four(p, mass)
            slash = sum(METRIC[i, i] * q[i] * GAMMA[i] for i in range(4))
            for h in (1, -1):
                u = spinor(p, mass, h)
                worst["Dirac equation"] = max(worst["Dirac equation"], np.abs(slash @ u - mass * u).max())
                worst["normalization"] = max(worst["normalization"], abs(np.vdot(u, u) - 2 * q[0]))
                chi = two_spinor(p, h)
                sp = sum(p[i] * _S[i] for i in range(3)) / np.linalg.norm(p)
                worst["helicity"] = max(worst["helicity"], np.abs(sp @ chi - h * chi).max())
                worst["forward current"] = max(worst["forward current"], np.abs(current(u, u) - 2 * q).max(),
                                               np.abs(current(spinor(p, mass, -h), u)[0]))
        for a, c in itertools.product((1, -1), repeat=2):
            J = current(spinor(p3, m, c), spinor(p1, m, a))
            worst["current conserved"] = max(worst["current conserved"], abs(contract(four(p3, m) - four(p1, m), J)))
        T = table(p1, p2, p3, p4, m, M)
        total = sum(abs(v) ** 2 for v in T.values())
        dot = lambda x, y: float(x @ METRIC @ y)
        q1, q2, q3, q4 = four(p1, m), four(p2, M), four(p3, m), four(p4, M)
        closed = 32 * (dot(q1, q2) * dot(q3, q4) + dot(q1, q4) * dot(q2, q3) - M * M * dot(q1, q3) - m * m * dot(q2, q4) + 2 * m * m * M * M)
        worst["spin sum"] = max(worst["spin sum"], abs(spin_sum_trace(p1, p2, p3, p4, m, M) / total - 1), abs(closed / total - 1))
    ok.update({k: v < 1e-10 for k, v in worst.items()})
    # limits a text quotes: 4 p1·p2 forward without a flip, a single flip linear in the angle, a double flip quadratic
    P, m = 50.0, 1.0
    p = com_momenta(P, 0.0)
    f = table(*p, m, m)
    s = 4 * (P * P + m * m)
    ok["forward: 2(s - 2m²), flips vanish"] = (all(abs(abs(f[a, b, a, b]) / (2 * (s - 2 * m * m)) - 1) < 1e-12 for a in (1, -1) for b in (1, -1))
                                               and all(abs(v) < 1e-8 for k, v in f.items() if k[:2] != k[2:]))
    small, half = table(*com_momenta(P, 2e-3), m, m), table(*com_momenta(P, 1e-3), m, m)
    ok["single flip linear, double quadratic"] = (abs(abs(small[1, 1, -1, 1] / half[1, 1, -1, 1]) - 2) < 1e-3
                                                 and abs(abs(small[1, 1, -1, -1] / half[1, 1, -1, -1]) - 4) < 1e-3)
    # foil: a spinor with the sign of its lower half reversed (a slip in a transcription) breaks the spin sum
    u1 = spinor(p[0], m, 1)
    ok["foil: wrong lower half"] = abs(current(u1 * [1, 1, -1, -1], u1)[0] - 2 * np.sqrt(P * P + m * m)) > 1
    failed = [k for k, v in ok.items() if not v]
    print("selftest:", "PASS" if not failed else f"FAIL {failed} {worst}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--momentum", type=float, help="momentum of each particle in the centre-of-mass frame")
    ap.add_argument("--mass", type=float, default=1.0, help="mass of particles 1 and 3")
    ap.add_argument("--mass2", type=float, help="mass of particles 2 and 4 (default: --mass)")
    ap.add_argument("--theta", type=float, default=0.0, help="scattering angle")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.momentum is None:
        ap.error("give --momentum or --selftest")
    M = a.mass if a.mass2 is None else a.mass2
    p = com_momenta(a.momentum, a.theta)
    P1, P2 = four(p[0], a.mass), four(p[1], M)
    ref = 4 * float(P1 @ METRIC @ P2)
    print(f"4 p1·p2 = {ref:.8g}")
    print("λ1 λ2 λ3 λ4   product                         |product| / 4 p1·p2")
    for (h1, h2, h3, h4), v in table(*p, a.mass, M).items():
        print(f"{h1:+d} {h2:+d} {h3:+d} {h4:+d}   {v.real:+.8e} {v.imag:+.1e}j   {abs(v) / ref:.3e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
