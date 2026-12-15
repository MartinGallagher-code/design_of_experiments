# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Definitive screening designs from conference matrices (DOE-038).

For every number of factors the main-effect columns must be orthogonal to
each other and to every squared and two-factor-interaction column, with
2m + 1 runs for an even m and 2m + 3 for an odd m (Jones and Nachtsheim
2011; Xiao, Lin and Bai 2012).
"""

from __future__ import annotations

import contextlib
import io
from itertools import combinations

import numpy as np
import pytest

from doe.conference import (
    _irreducible,
    _prime_power,
    conference_matrix,
    paley,
    smallest_order,
)
from doe.design import generate_design
from doe.models import DOEConfig, Factor, ResponseVar


def _cfg(m: int) -> DOEConfig:
    return DOEConfig(
        factors=[Factor(name=f"x{i}", levels=["-1", "1"], type="continuous")
                 for i in range(m)],
        fixed_factors={},
        responses=[ResponseVar(name="y")],
        block_count=1,
        test_script="test.sh",
        operation="definitive_screening",
        processed_directory="",
        out_directory="",
    )


def _coded(m: int, seed: int = 42) -> np.ndarray:
    with contextlib.redirect_stdout(io.StringIO()):
        dm = generate_design(_cfg(m), seed=seed)
    return np.array([[float(r.factor_values[f"x{i}"]) for i in range(m)]
                     for r in dm.runs])


def _textbook_runs(m: int) -> int:
    return 2 * m + 1 if m % 2 == 0 else 2 * m + 3


# The orders with no conference matrix doehelper builds: 22 and 34 have
# none at all; 36 and 46 exist but need constructions doehelper lacks.
GAPS = {21: 49, 22: 49, 33: 77, 34: 77, 35: 77, 36: 77, 45: 97, 46: 97}


@pytest.mark.parametrize("m", range(3, 51))
def test_main_effects_orthogonal_to_everything_second_order(m):
    x = _coded(m)
    assert x.shape == (GAPS.get(m, _textbook_runs(m)), m)
    assert set(np.unique(x)) <= {-1.0, 0.0, 1.0}
    n = len(x)
    # Each factor: one zero in each half and in the centre run.
    assert ((x == 0).sum(axis=0) == 3).all()
    assert (x == 0).all(axis=1).sum() == 1
    # Main effects mutually orthogonal and balanced.
    assert np.array_equal(x.T @ x, np.diag(np.diag(x.T @ x)))
    assert np.array_equal(x.sum(axis=0), np.zeros(m))
    assert (np.diag(x.T @ x) == n - 3).all()
    # Orthogonal to every squared column and every two-factor interaction.
    assert not (x.T @ x ** 2).any()
    inter = np.column_stack([x[:, i] * x[:, j] for i, j in combinations(range(m), 2)])
    assert not (x.T @ inter).any()


def test_design_matrix_is_c_minus_c_and_a_centre_run():
    x = _coded(6)
    # generate_design randomises the order: sort both to compare as sets.
    c = paley(5)
    expected = np.vstack([c, -c, np.zeros((1, 6))])
    assert sorted(map(tuple, x)) == sorted(map(tuple, expected))


def test_odd_factor_count_drops_the_last_column():
    x = _coded(5)
    c = paley(5)[:, :5]
    expected = np.vstack([c, -c, np.zeros((1, 5))])
    assert sorted(map(tuple, x)) == sorted(map(tuple, expected))


def test_natural_units():
    cfg = _cfg(4)
    for f in cfg.factors:
        f.levels = ["10", "30"]
    with contextlib.redirect_stdout(io.StringIO()):
        dm = generate_design(cfg, seed=1)
    assert {v for r in dm.runs for v in r.factor_values.values()} == {"10", "20", "30"}
    assert dm.metadata["n_base_runs"] == 9


@pytest.mark.parametrize("n", range(4, 101, 2))
def test_every_conference_matrix_built_is_one(n):
    c = conference_matrix(n)
    if c is None:
        assert n in {22, 34, 36, 46, 52, 58, 66, 70, 76, 78, 86, 92, 94, 100}
        return
    assert np.array_equal(np.diag(c), np.zeros(n))
    assert (np.abs(c) + np.eye(n) == 1).all()
    assert np.array_equal(c.T @ c, (n - 1) * np.eye(n))
    # Symmetric for n = 2 (mod 4), antisymmetric for n = 0 (mod 4).
    assert np.array_equal(c, c.T if n % 4 == 2 else -c.T)


def test_constructions_used():
    # Paley over prime fields, over GF(9), GF(25), GF(27), GF(49) and GF(81),
    # and doubling (16 from 8, 40 from 20; 92 would need 46, which is missing).
    for n in (10, 26, 28, 50, 82, 16, 40):
        assert conference_matrix(n) is not None
    assert conference_matrix(92) is None
    assert smallest_order(3) == smallest_order(4) == 4
    assert smallest_order(21) == 24
    assert smallest_order(33) == 38


def test_finite_field_helpers():
    assert _prime_power(27) == (3, 3)
    assert _prime_power(15) is None
    assert _irreducible(3, 2) == [1, 0, 1]   # x^2 + 1 over GF(3)
    assert _irreducible(3, 4)[-1] == 1
