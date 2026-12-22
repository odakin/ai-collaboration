#!/usr/bin/env python3
"""Exact Gaussian integral of e^S for a quadratic exponent S given as a function: constant, gradient and Hessian from evaluations of S, saddle point, prefactor with the right branch of the square root, and the form left after integrating out some of the variables, for checking printed "complete the square" results; --selftest.

Why: an appendix that completes the square in several variables prints a chain of intermediate matrices, shifts and
constants, and a check that follows the same chain repeats its slips.  Here the exponent is only evaluated: a
quadratic S is fixed exactly by its values at 0, ±e_i and e_i + e_j, and one linear-algebra step gives every quantity
the appendix prints.  Compare the printed constant, saddle, determinant, matrix and prefactor with these at random
parameter values.

    S(z) = c + g·z + (1/2) z·H·z          (z in R^n, S complex)
    int d^n z e^S = (2π)^{n/2} det(-H)^{-1/2} exp(c - (1/2) g·H^{-1}·g),   saddle z* = -H^{-1} g

Conditions: the real part of -H is positive, or non-negative as the limit of a convergent integral (an oscillating
direction such as e^{ip(x-y)}); then every eigenvalue of -H has a non-negative real part and the root that continues
from the convergent case is the product of the principal roots.  The size and phase come from the LU determinant and
the eigenvalues only choose the sign (a product of eigenvalues loses digits when they span many orders).

Usage
    from gaussian_exponent import quadratic, integral, integrate_out
    q = quadratic(S, n)                      # refuses an S that is not quadratic
    r = integral(q)                          # r["saddle"], r["exponent"], r["prefactor"]
    q2, pref = integrate_out(q, [0, 1])      # the exponent in the remaining variables, and the factor in front
    # int e^S over z_0, z_1 = pref * exp(S2(rest)); an integrand factor taken at the saddle is evaluated at r["saddle"]
    python3 gaussian_exponent.py --selftest

A factor of the integrand that is not Gaussian (a propagator frozen at the saddle) is outside: this checks the
Gaussian part, not the error of freezing the factor.  NumPy only.
"""
from __future__ import annotations

import sys

import numpy as np


def quadratic(S, n: int, tol: float = 1e-8, seed: int = 0):
    """(c, g, H) of S(z) = c + g·z + z·H·z/2; ValueError when S is not quadratic at random points."""
    e = np.eye(n)
    c = complex(S(np.zeros(n)))
    plus = np.array([S(e[i]) for i in range(n)], complex)
    minus = np.array([S(-e[i]) for i in range(n)], complex)
    g = (plus - minus) / 2
    H = np.zeros((n, n), complex)
    for i in range(n):
        H[i, i] = plus[i] + minus[i] - 2 * c
        for j in range(i):
            H[i, j] = H[j, i] = S(e[i] + e[j]) - plus[i] - plus[j] + c
    rng = np.random.default_rng(seed)
    for _ in range(3):
        z = rng.normal(size=n) * 2
        want, got = complex(S(z)), c + g @ z + z @ H @ z / 2
        scale = abs(c) + np.abs(g) @ np.abs(z) + np.abs(z) @ np.abs(H) @ np.abs(z) / 2 + 1
        if abs(want - got) > tol * scale:
            raise ValueError(f"the exponent is not quadratic: S = {want:.6g}, quadratic form = {got:.6g} at a random point")
    return c, g, H


def inverse_root_det(A) -> complex:
    """det(A)^{-1/2}, continued from the positive real case, for a complex symmetric A with Re A >= 0."""
    A = np.asarray(A, complex)
    lam = np.linalg.eigvals(A)
    if lam.real.min() < -1e-9 * np.abs(lam).max():
        raise ValueError(f"-H has an eigenvalue with a negative real part ({lam.real.min():.3g}): the integral diverges")
    sign, logabs = np.linalg.slogdet(A)
    root = np.sqrt(complex(sign)) * np.exp(logabs / 2)
    by_eigenvalues = np.exp(np.sum(np.log(lam)) / 2)            # principal logarithms: Re λ >= 0
    if abs(root - by_eigenvalues) > abs(root + by_eigenvalues):
        root = -root
    return 1 / root


def integral(q) -> dict:
    """Saddle, exponent at the saddle, prefactor and value of the integral over all variables."""
    c, g, H = q
    saddle = -np.linalg.solve(H, g)
    exponent = c + g @ saddle / 2
    prefactor = (2 * np.pi) ** (len(g) / 2) * inverse_root_det(-H)
    return {"saddle": saddle, "exponent": exponent, "prefactor": prefactor, "value": prefactor * np.exp(exponent)}


def integrate_out(q, out):
    """((c, g, H) in the variables that remain, prefactor) after integrating over the variables in `out`."""
    c, g, H = q
    out = list(out)
    rest = [i for i in range(len(g)) if i not in out]
    Hoo, Hor, Hrr = H[np.ix_(out, out)], H[np.ix_(out, rest)], H[np.ix_(rest, rest)]
    X, x = np.linalg.solve(Hoo, Hor), np.linalg.solve(Hoo, g[out])
    left = (c - g[out] @ x / 2, g[rest] - Hor.T @ x, Hrr - Hor.T @ X)
    return left, (2 * np.pi) ** (len(out) / 2) * inverse_root_det(-Hoo)


def selftest() -> int:
    rng = np.random.default_rng(3)
    ok = {}

    # one variable, complex width: int exp(-a x^2/2 + b x) = sqrt(2π/a) exp(b^2/2a)
    a, b = 1.3 + 2.1j, 0.4 - 0.7j
    r = integral(quadratic(lambda z: -a * z[0] ** 2 / 2 + b * z[0] + 0.2j, 1))
    want = np.sqrt(2 * np.pi / a) * np.exp(b * b / (2 * a) + 0.2j)
    ok["one variable"] = abs(r["value"] / want - 1) < 1e-12 and abs(r["saddle"][0] - b / a) < 1e-12

    # two variables against a sum over a grid, which knows nothing of determinants
    A = np.array([[1.1 + 0.8j, 0.3 - 0.4j], [0.3 - 0.4j, 0.9 - 0.5j]])
    B = np.array([0.5 + 0.2j, -0.3 + 0.6j])
    S = lambda z: -(A[0, 0] * z[0] ** 2 + 2 * A[0, 1] * z[0] * z[1] + A[1, 1] * z[1] ** 2) / 2 + B[0] * z[0] + B[1] * z[1]
    x = np.linspace(-14, 14, 1401)
    grid = np.exp(S(np.meshgrid(x, x, indexing="ij"))).sum() * (x[1] - x[0]) ** 2
    q = quadratic(S, 2)
    ok["two variables on a grid"] = abs(integral(q)["value"] / grid - 1) < 1e-10

    # integrating in two steps gives the integral in one step, and the form that is left is the integral over a line
    M = rng.normal(size=(5, 5))
    H = -(M @ M.T + np.eye(5)) + 1j * (lambda m: m + m.T)(rng.normal(size=(5, 5)))
    g = rng.normal(size=5) + 1j * rng.normal(size=5)
    q5 = quadratic(lambda z: 0.3 - 0.1j + g @ z + z @ H @ z / 2, 5)
    left, pref = integrate_out(q5, [1, 3])
    ok["two steps = one step"] = abs(pref * integral(left)["value"] / integral(q5)["value"] - 1) < 1e-10
    left2, pref2 = integrate_out(q, [1])
    line = np.exp(S([0.7, x])).sum() * (x[1] - x[0])
    c1, g1, H1 = left2
    ok["the form that is left"] = abs(pref2 * np.exp(c1 + g1[0] * 0.7 + H1[0, 0] * 0.49 / 2) / line - 1) < 1e-10

    # the branch: six nearly oscillating directions carry a phase beyond π, where the plain root of det has the wrong sign
    d = np.full(6, 0.2 + 3.0j)
    r6 = integral(quadratic(lambda z: -(d * np.asarray(z) ** 2).sum() / 2, 6))
    exact = np.prod(np.sqrt(2 * np.pi / d))
    plain = (2 * np.pi) ** 3 / np.sqrt(np.prod(d))
    ok["branch of the root"] = abs(r6["value"] / exact - 1) < 1e-12 and abs(plain / exact + 1) < 1e-9

    # an oscillating direction: int dx dp e^{ip(x - a) - x^2/2} = 2π e^{-a^2/2}
    osc = integral(quadratic(lambda z: 1j * z[1] * (z[0] - 0.6) - z[0] ** 2 / 2, 2))
    ok["delta function"] = abs(osc["value"] / (2 * np.pi * np.exp(-0.18)) - 1) < 1e-12

    # foils: a dropped cross term is seen, a cubic exponent and a divergent integral are refused
    ok["foil: cross term"] = abs(integral(quadratic(lambda z: S(z) + A[0, 1] * z[0] * z[1], 2))["value"] / grid - 1) > 1e-2
    for name, bad in (("cubic refused", lambda: quadratic(lambda z: -z[0] ** 2 + 0.01 * z[0] ** 3, 1)),
                      ("divergent refused", lambda: integral(quadratic(lambda z: z[0] ** 2 - z[1] ** 2, 2)))):
        try:
            bad()
            ok[name] = False
        except ValueError:
            ok[name] = True
    failed = [k for k, v in ok.items() if not v]
    print("selftest:", "PASS" if not failed else f"FAIL {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(selftest())
    print(__doc__)
