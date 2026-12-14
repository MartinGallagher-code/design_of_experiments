# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-026: the smallest Resolution-IV/V fraction, and Plackett-Burman aliasing.

Run counts are checked against the textbook minima: 2^k runs hold at most
2^(k-1) factors at Resolution IV (the foldover bound), and at most 5, 6, 8,
11, 17 and 23 factors at Resolution V in 16, 32, 64, 128, 256 and 512 runs.
"""

import time

import numpy as np
import pyDOE3
import pytest

from doe.aliasing import compute_alias_structure, fracfact_alias_map
from doe.design import (
    _design_resolution,
    _resolution_generators,
    _resolution_v_columns,
    generate_design,
)
from doe.models import DOEConfig, Factor, ResponseVar


def _cfg(n_factors, operation, **kw):
    return DOEConfig(
        factors=[Factor(f"f{i}", ["lo", "hi"]) for i in range(n_factors)],
        fixed_factors={},
        responses=[ResponseVar(name="y")],
        block_count=1,
        test_script="test.sh",
        operation=operation,
        processed_directory="",
        out_directory="",
        **kw,
    )


def _coded(matrix):
    return np.array([[1.0 if r.factor_values[f] == "hi" else -1.0
                      for f in matrix.factor_names] for r in matrix.runs])


def _res_iv_minimum(n):
    runs = 8
    while runs // 2 < n:
        runs *= 2
    return runs


_RES_V_MINIMUM = {5: 16, 6: 32, 7: 64, 8: 64, 9: 128, 10: 128, 11: 128}
_RES_V_MINIMUM.update({n: 256 for n in range(12, 18)})
_RES_V_MINIMUM.update({n: 512 for n in range(18, 24)})


@pytest.mark.parametrize("n", range(5, 17))
def test_resolution_iv_uses_the_textbook_minimum(n):
    matrix = generate_design(_cfg(n, "fractional_factorial", min_resolution=4), seed=1)
    assert len(matrix.runs) == _res_iv_minimum(n)
    alias = compute_alias_structure(matrix)
    assert alias is not None and alias.resolution is not None
    assert alias.resolution >= 4


def test_eleven_factors_resolution_iv_in_32_runs():
    matrix = generate_design(_cfg(11, "fractional_factorial", min_resolution=4), seed=1)
    assert len(matrix.runs) == 32  # was 512 before DOE-026
    assert compute_alias_structure(matrix).resolution == 4


@pytest.mark.parametrize("n", [5, 6, 7, 8, 9, 10, 11, 12, 17, 18, 23])
def test_resolution_v_uses_the_textbook_minimum(n):
    matrix = generate_design(_cfg(n, "fractional_factorial", min_resolution=5), seed=1)
    assert len(matrix.runs) == _RES_V_MINIMUM[n]
    # At least V; since DOE-027 the exact resolution is counted, so the
    # 32-run six-factor and 64-run seven-factor fractions score VI and VII.
    assert _design_resolution(_coded(matrix)) >= 5


def test_fifteen_factor_resolution_iv_is_fast():
    start = time.perf_counter()
    matrix = generate_design(_cfg(15, "fractional_factorial", min_resolution=4), seed=1)
    assert time.perf_counter() - start < 3.0  # about 6 s before DOE-026
    assert len(matrix.runs) == 32
    assert matrix.metadata["alias_structure"]  # alias map still computed


def test_small_designs_unchanged():
    """Designs the capped search already got right keep their generators.

    The expected alias chains are what doehelper 0.6.2 built.
    """
    matrix = generate_design(_cfg(5, "fractional_factorial"), seed=1)
    assert matrix.metadata["alias_structure"][0] == "e = ab = cd = abcde"
    matrix = generate_design(_cfg(8, "fractional_factorial", min_resolution=4), seed=1)
    assert matrix.metadata["alias_structure"][0].startswith("a = bce = bdf = bgh = cdg")


def test_resolution_generators_bounds():
    base = list("abc")
    # 8 runs hold 4 factors at Resolution IV, not 5.
    assert _resolution_generators(base, 1) == ["abc"]
    assert _resolution_generators(base, 2) is None
    # 16 runs: 5 factors at Resolution V, 6-8 at Resolution IV, 9 not at all.
    base = list("abcd")
    assert _resolution_generators(base, 1) == ["abcd"]
    assert _resolution_generators(base, 4) == ["abc", "abd", "acd", "bcd"]
    assert _resolution_generators(base, 5) is None


@pytest.mark.parametrize("k, most", [(4, 1), (5, 1), (6, 2), (7, 4), (8, 9), (9, 14)])
def test_resolution_v_columns_reach_known_maxima(k, most):
    cols = _resolution_v_columns(k)
    assert len(cols) == most
    letters = [chr(ord("a") + i) for i in range(k)]
    gens = ["".join(letters[i] for i in range(k) if v >> i & 1) for v in cols]
    mat = pyDOE3.fracfact(" ".join(letters + gens))
    assert _design_resolution(mat) == 5


def test_resolution_v_columns_beyond_512_runs_still_resolution_v():
    cols = _resolution_v_columns(10)
    assert len(cols) >= 19  # greedy: 29 factors in 1024 runs (maximum 33)
    letters = [chr(ord("a") + i) for i in range(10)]
    gens = ["".join(letters[i] for i in range(10) if v >> i & 1) for v in cols[:3]]
    assert _design_resolution(pyDOE3.fracfact(" ".join(letters + gens))) == 5


@pytest.mark.parametrize("gens", [
    "a b c ab",
    "a b c abc",
    "a b c d abc abd",
    "a b c d e abcde",
    "a b c d abc abd acd bcd abcd ab",
    "a b c",
])
def test_fracfact_alias_map_matches_pydoe3(gens):
    mat = pyDOE3.fracfact(gens)
    ours, ours_vec = fracfact_alias_map(mat)
    theirs, theirs_vec = pyDOE3.fracfact_aliasing(mat)
    assert ours == theirs
    np.testing.assert_array_equal(ours_vec, theirs_vec)


def test_fracfact_alias_map_refuses_more_than_20_factors():
    with pytest.raises(ValueError, match="20 factors"):
        fracfact_alias_map(np.ones((4, 21)))


def test_fracfact_alias_map_hands_non_pm1_designs_to_pydoe3():
    mat = np.array([[0.0, 1.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]])
    ours, _ = fracfact_alias_map(mat)
    assert ours == pyDOE3.fracfact_aliasing(mat)[0]


# ---------------------------------------------------------------------------
# Plackett-Burman alias text
# ---------------------------------------------------------------------------

def _pb_note(n_factors):
    matrix = generate_design(_cfg(n_factors, "plackett_burman"), seed=1)
    alias = compute_alias_structure(matrix)
    return len(matrix.runs), alias.notes[0]


def test_pb_8_runs_fully_aliased():
    runs, note = _pb_note(5)
    assert runs == 8
    assert "fully aliased with two-factor interactions" in note
    assert "partially" not in note


def test_pb_12_runs_partially_correlated():
    runs, note = _pb_note(8)
    assert runs == 12
    assert "partially correlated with two-factor interactions" in note
    assert "fully" not in note


def test_pb_24_runs_both():
    runs, note = _pb_note(20)
    assert runs == 24
    assert "fully aliased with some" in note and "partially correlated with others" in note


def test_pb_two_factors_clear():
    runs, note = _pb_note(2)
    assert runs == 4
    assert "clear of two-factor interactions" in note
