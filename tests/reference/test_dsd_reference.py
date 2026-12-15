# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-038: doehelper's definitive screening designs against the published ones.

``daewr_dsd.json`` holds R's ``daewr::DefScreen(m)`` for 4 to 12 factors,
the designs of Jones and Nachtsheim (2011), written by
``tests/reference/r/dsd.R``. Two DSDs are the same design when one is the
other with its factors relabelled, some factors' signs switched and the runs
reordered. For 4, 6, 8 and 10 factors doehelper's design is Jones and
Nachtsheim's in that sense. Their designs for an odd number of factors and
for 12 came from a computer search and are not conference-matrix designs:
their main effects are slightly correlated; doehelper's, two runs larger for
an odd count, are orthogonal.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from doe.conference import definitive_screening_matrix

PUBLISHED = {
    int(m): np.array(d, dtype=int)
    for m, d in json.loads(
        (Path(__file__).parent / "daewr_dsd.json").read_text())["designs"].items()
}


def _half(design: np.ndarray) -> np.ndarray:
    """The m x m matrix C of a DSD [C; -C; 0]: row i is the run whose zero
    is in column i, taken with either sign."""
    m = design.shape[1]
    rows = [r for r in design if (r == 0).sum() == 1]
    return np.array([next(r for r in rows if r[i] == 0) for i in range(m)])


def _equivalent(a: np.ndarray, b: np.ndarray) -> bool:
    """True if B = E P A P^T D for a permutation P and sign matrices E, D.

    Backtracking over the permutation. E[0] can be taken as +1 (negating E
    and D together changes nothing); for each sign of D[0] the other signs
    follow from row 0 and column 0 as the permutation is built.
    """
    m = len(a)

    def extend(perm: list[int], e: list[int], d: list[int], d0: int) -> bool:
        k = len(perm)
        if k == m:
            return True
        for p in range(m):
            if p in perm:
                continue
            new = perm + [p]
            dk = d0 if k == 0 else b[0, k] * a[new[0], p]
            ek = 1 if k == 0 else b[k, 0] * d0 * a[p, new[0]]
            ee, dd = e + [ek], d + [dk]
            if all(b[i, j] == ee[i] * dd[j] * a[new[i], new[j]]
                   for i in range(k + 1) for j in range(k + 1)
                   if (i == k or j == k)):
                if extend(new, ee, dd, d0):
                    return True
        return False

    return extend([], [], [], 1) or extend([], [], [], -1)


@pytest.mark.parametrize("m", [4, 6, 8, 10])
def test_same_design_as_jones_nachtsheim(m):
    ours = definitive_screening_matrix(m)
    theirs = PUBLISHED[m]
    assert ours.shape == theirs.shape == (2 * m + 1, m)
    assert _equivalent(_half(ours), _half(theirs))


def test_equivalence_check_can_fail():
    # A conference matrix is not equivalent to a matrix with one sign wrong.
    c = _half(definitive_screening_matrix(6))
    wrong = c.copy()
    wrong[1, 2] = -wrong[1, 2]
    assert not _equivalent(c, wrong)


@pytest.mark.parametrize("m", [5, 7, 9, 11, 12])
def test_where_the_published_design_is_not_orthogonal(m):
    theirs = PUBLISHED[m].astype(float)
    ours = definitive_screening_matrix(m).astype(float)
    off = theirs.T @ theirs - np.diag(np.diag(theirs.T @ theirs))
    assert np.abs(off).max() > 0
    assert not (ours.T @ ours - np.diag(np.diag(ours.T @ ours))).any()
    assert len(ours) == len(theirs) + (2 if m % 2 else 0)
