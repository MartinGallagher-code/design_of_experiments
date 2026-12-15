# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Conference matrices, the building block of definitive screening designs.

A conference matrix of order n is an n x n matrix C with zeros on the
diagonal, +1 or -1 everywhere else, and C^T C = (n - 1) I. Stacking C, -C
and a row of zeros gives a definitive screening design whose main-effect
columns are orthogonal to each other and, because the design is a
fold-over, to every squared and two-factor-interaction column (Xiao, Lin and
Bai 2012, *J. Quality Technology* 44(1), 2-8).

Two constructions cover the orders doehelper needs:

- Paley's: for an odd prime power q, a conference matrix of order q + 1
  from the quadratic character of GF(q); symmetric when q = 1 (mod 4),
  antisymmetric when q = 3 (mod 4).
- Doubling: from an antisymmetric C of order n,
  ``[[C, C + I], [C - I, -C]]`` is an antisymmetric one of order 2n
  (so order 16 from Paley's order 8).

Orders with neither (22, 34, 36, 40, ... ; no conference matrix of order 22
or 34 exists at all) are not built: ``smallest_order`` moves to the next
order that is.
"""
from __future__ import annotations

import itertools
from functools import cache

import numpy as np


def _prime_power(q: int) -> tuple[int, int] | None:
    """``(p, k)`` with ``q == p ** k`` for a prime p, or None."""
    p = next(d for d in range(2, q + 1) if q % d == 0)
    k = 0
    while q % p == 0:
        q //= p
        k += 1
    return (p, k) if q == 1 else None


def _poly_mod(a: list[int], f: list[int], p: int) -> list[int]:
    """``a`` modulo the monic ``f`` over GF(p); coefficients low to high."""
    a = [c % p for c in a]
    k = len(f) - 1
    for i in range(len(a) - 1, k - 1, -1):
        c = a[i]
        if c:
            for j in range(k + 1):
                a[i - k + j] = (a[i - k + j] - c * f[j]) % p
    return (a + [0] * k)[:k]


def _irreducible(p: int, k: int) -> list[int]:
    """The first monic irreducible polynomial of degree k over GF(p).

    Irreducible when no monic polynomial of degree 1 to k // 2 divides it.
    """
    for tail in itertools.product(range(p), repeat=k):
        f = list(tail) + [1]
        if f[0] == 0:
            continue
        divisible = any(
            not any(_poly_mod(f, list(g) + [1], p))
            for d in range(1, k // 2 + 1)
            for g in itertools.product(range(p), repeat=d)
        )
        if not divisible:
            return f
    raise AssertionError("an irreducible polynomial exists for every degree")  # pragma: no cover


def _quadratic_character(q: int) -> tuple[list[tuple[int, ...]], dict[tuple[int, ...], int], int]:
    """The elements of GF(q), the character of each, and p.

    Elements are coefficient tuples (low to high) of polynomials of degree
    below k modulo an irreducible polynomial; for a prime q, 1-tuples.
    The character is 0 at 0, +1 at a non-zero square, -1 otherwise.
    """
    pk = _prime_power(q)
    assert pk is not None and pk[0] != 2
    p, k = pk
    f = _irreducible(p, k) if k > 1 else [0, 1]
    elements = list(itertools.product(range(p), repeat=k))
    squares = set()
    for a in elements[1:]:
        prod = [0] * (2 * k - 1)
        for i, x in enumerate(a):
            for j, y in enumerate(a):
                prod[i + j] += x * y
        squares.add(tuple(_poly_mod(prod, f, p)))
    chi = {a: (0 if not any(a) else 1 if a in squares else -1) for a in elements}
    return elements, chi, p


def paley(q: int) -> np.ndarray:
    """Paley's conference matrix of order q + 1, for an odd prime power q."""
    elements, chi, p = _quadratic_character(q)
    n = q + 1
    c = np.zeros((n, n), dtype=int)
    sign = 1 if q % 4 == 1 else -1  # chi(-1): symmetric or antisymmetric
    c[0, 1:] = 1
    c[1:, 0] = sign
    for i, a in enumerate(elements):
        for j, b in enumerate(elements):
            c[i + 1, j + 1] = chi[tuple((x - y) % p for x, y in zip(a, b))]
    return c


def _double(c: np.ndarray) -> np.ndarray:
    """An antisymmetric conference matrix of order 2n from one of order n."""
    eye = np.eye(len(c), dtype=int)
    return np.block([[c, c + eye], [c - eye, -c]])


@cache
def _conference(n: int) -> tuple[tuple[int, ...], ...] | None:
    if _prime_power(n - 1) is not None:
        return tuple(map(tuple, paley(n - 1).tolist()))
    if n % 4 == 0:
        half = _conference(n // 2)
        if half is not None and np.array_equal(np.array(half), -np.array(half).T):
            return tuple(map(tuple, _double(np.array(half)).tolist()))
    return None


def conference_matrix(n: int) -> np.ndarray | None:
    """A conference matrix of order n, or None where neither construction
    gives one."""
    c = _conference(n)
    return None if c is None else np.array(c, dtype=int)


def smallest_order(n_factors: int) -> int:
    """The order of the conference matrix a definitive screening design on
    ``n_factors`` factors is built from: the smallest even order, at least
    ``n_factors`` and at least 4, that ``conference_matrix`` can build."""
    n = max(4, n_factors + n_factors % 2)
    while _conference(n) is None:
        n += 2
    return n


def definitive_screening_matrix(n_factors: int) -> np.ndarray:
    """The coded (-1, 0, +1) definitive screening design on ``n_factors``.

    C, then -C, then one centre run, keeping the first ``n_factors``
    columns of the smallest conference matrix C that has enough: 2m + 1
    runs for an even number of factors m, 2m + 3 for an odd one (the
    conference matrix of order m + 1 with its last column dropped).
    """
    c = conference_matrix(smallest_order(n_factors))
    assert c is not None
    c = c[:, :n_factors]
    return np.vstack([c, -c, np.zeros((1, n_factors), dtype=int)])
