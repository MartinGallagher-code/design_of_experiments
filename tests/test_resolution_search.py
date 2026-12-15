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


def test_small_designs():
    """The 5-factor, 8-run fraction is Montgomery's 2^(5-2)_III with
    D = AB, E = AC (DOE-037; doehelper 0.6.2 to 0.8.9 used D = ABC, E = AB,
    the same word-length pattern). The 8-factor Resolution IV fraction
    keeps the alias chains doehelper 0.6.2 built.
    """
    matrix = generate_design(_cfg(5, "fractional_factorial"), seed=1)
    assert matrix.metadata["alias_structure"][0] == "f0 = f1*f3 = f2*f4 = f0*f1*f2*f3*f4"
    matrix = generate_design(_cfg(8, "fractional_factorial", min_resolution=4), seed=1)
    assert matrix.metadata["alias_structure"][0].startswith(
        "f0 = f1*f2*f4 = f1*f3*f5 = f1*f6*f7 = f2*f3*f6")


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


# ---------------------------------------------------------------------------
# DOE-037: minimum aberration from FrF2's catalogue, and the fallback
# ---------------------------------------------------------------------------

def test_catalogue_generators_match_montgomery_table_8_14():
    """Montgomery's Table 8.14: 2^(5-2)_III is D = AB, E = AC, and the
    minimum-aberration 2^(9-4)_IV in 32 runs is F = ABC, G = ABD, H = ABE,
    J = ACDE (FrF2's catalogue)."""
    from doe.design import _catalogue_generators
    assert _catalogue_generators(list("abc"), 5) == ["ab", "ac"]
    assert _catalogue_generators(list("abcde"), 9) == ["abc", "abd", "abe", "acde"]


def test_catalogue_generators_none_outside_the_catalogue():
    from doe.design import _catalogue_generators
    # 100 factors in 256 runs: the catalogue keeps 256-run designs only to 80.
    assert _catalogue_generators(list("abcdefgh"), 100) is None


def test_fraction_falls_back_to_the_construction_without_a_catalogue_entry(monkeypatch):
    """Where the catalogue has no design for the runs and factors, the
    DOE-026/029 search and constructions still reach the resolution."""
    import doe.design as design
    monkeypatch.setattr(design, "_catalogue_generators", lambda base, n: None)
    m = design._fractional_factorial_matrix(11, 4)
    assert m.shape == (32, 11) and _design_resolution(m) == 4
    m = design._fractional_factorial_matrix(6, 6)
    assert m.shape == (32, 6) and _design_resolution(m) == 6


def test_minimum_aberration_reduces_aliased_2fi_pairs():
    """9 factors at Resolution IV in 32 runs: 6 words of length four (FrF2),
    not the 10 the earlier choice had, so fewer 2FI pairs are aliased."""
    from itertools import combinations
    from doe.design import _fractional_factorial_matrix
    z = _fractional_factorial_matrix(9, 4)
    words4 = sum(1 for s in combinations(range(9), 4)
                 if abs(np.prod(z[:, list(s)], axis=1).sum()) == len(z))
    assert len(z) == 32 and words4 == 6


def test_best_generator_choice_small_pool():
    """A pool no bigger than the factors to add is taken whole."""
    from doe.design import _best_generator_choice
    assert _best_generator_choice(list("ab"), ["ab"], 1, list("abc")) == ["ab"]
