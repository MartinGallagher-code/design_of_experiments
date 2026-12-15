# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Property tests of the designs doehelper generates (DOE-031).

hypothesis draws the factors, ranges, options and seeds; each test states
something that must hold for every one of them: coded and natural values
round-trip, a fractional factorial reaches its resolution in the fewest
runs, a seeded randomisation repeats, and every run lies within the
factors' ranges and the constraints.
"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pytest
from hypothesis import assume, given, strategies as st

from doe.aliasing import compute_alias_structure
from doe.constraints import evaluate_constraint, parse_constraint
from doe.design import _decode_coded_value
from doe.levels import format_level, is_whole_number
from doe.models import Factor
from doe.rsm import _decode_categorical, _decode_factor_value, _encode_factor_value
from tests.strategies import LETTERS, make_cfg, numeric_factor, quiet_generate

finite = st.floats(-1e6, 1e6, allow_nan=False, allow_infinity=False)


# ---------------------------------------------------------------------------
# Coded <-> natural
# ---------------------------------------------------------------------------

@given(st.lists(finite, min_size=2, max_size=5, unique=True), st.floats(-2, 2))
def test_coded_natural_round_trip(levels: list[float], coded: float) -> None:
    """Decoding a coded value and encoding it again gives it back, and the
    lowest and highest levels are -1 and +1, whatever order they are in."""
    assume(max(levels) - min(levels) > 1e-3)
    factor = Factor(name="A", levels=[repr(v) for v in levels], type="continuous")
    natural = _decode_factor_value(coded, factor)
    assert _encode_factor_value(repr(natural), factor) == pytest.approx(coded, abs=1e-9)
    assert _encode_factor_value(repr(min(levels)), factor) == pytest.approx(-1.0)
    assert _encode_factor_value(repr(max(levels)), factor) == pytest.approx(1.0)
    for v in levels:
        x = _encode_factor_value(repr(v), factor)
        assert -1.0 - 1e-12 <= x <= 1.0 + 1e-12
        assert _decode_factor_value(x, factor) == pytest.approx(v, rel=1e-9, abs=1e-6)


@given(st.lists(st.text("abcxyz", min_size=1, max_size=3), min_size=2, max_size=5, unique=True))
def test_categorical_code_round_trip(levels: list[str]) -> None:
    """A categorical level's code decodes to the same level."""
    factor = Factor(name="C", levels=levels)
    for lv in levels:
        assert _decode_categorical(_encode_factor_value(lv, factor), factor) == lv


@given(numeric_factor("A", 2), st.sampled_from([-1.0, 0.0, 1.0]))
def test_design_coded_values_decode_into_range(factor: Factor, code: float) -> None:
    """The -1/0/+1 of a CCD or Box-Behnken decode to the low level, the
    middle and the high level, and encode back to the same code."""
    value = float(_decode_coded_value(code, factor))
    lo, hi = sorted(float(v) for v in factor.levels)
    assert lo <= value <= hi
    assert _encode_factor_value(f"{value:g}", factor) == pytest.approx(code, abs=1e-5)


@given(st.integers(-100, 100), st.integers(2, 50), st.floats(-200, 200))
def test_whole_number_format_stays_in_range(low: int, width: int, value: float) -> None:
    """A whole-number factor's computed setting is a whole number within
    its levels (``format_level`` clamps it)."""
    factor = Factor(name="N", levels=[str(low), str(low + width)], type="continuous")
    assert is_whole_number(factor)
    out = format_level(factor, value)
    assert float(out).is_integer()
    assert low <= int(out) <= low + width


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def _resolution(coded: np.ndarray) -> int | None:
    """The length of the shortest set of columns whose product is constant,
    by trying every set: the design's resolution (None with no such set)."""
    k = coded.shape[1]
    for size in range(1, k + 1):
        for cols in combinations(range(k), size):
            prod = np.prod(coded[:, cols], axis=1)
            if np.all(prod == prod[0]):
                return size
    return None


# The fewest runs of a two-level regular fraction holding k factors at
# resolution R (textbook maxima: N - 1 factors at III, N/2 at IV, and
# 5, 6, 8 factors in 16, 32, 64 runs at V; a full factorial counts too).
_MAX_FACTORS = {3: lambda n: n - 1, 4: lambda n: n // 2,
                5: lambda n: {4: 2, 8: 3, 16: 5, 32: 6, 64: 8, 128: 11}.get(n, 0)}


def _fewest_runs(k: int, res: int) -> int:
    n = 4
    while _MAX_FACTORS[res](n) < k:
        n *= 2
    return n


@given(st.integers(3, 8), st.sampled_from([3, 4, 5]))
def test_fractional_factorial_reaches_its_resolution_in_fewest_runs(k: int, res: int) -> None:
    """A fractional factorial pinned at resolution R has resolution R or
    more (computed by brute force), in the fewest runs any regular fraction
    of that resolution needs; the alias report states the resolution the
    design has. It can exceed R: the smallest fraction at R may hold more
    (five factors in 16 runs are Resolution V), and that is the design."""
    factors = [Factor(name=LETTERS[i], levels=["-1", "1"], type="continuous") for i in range(k)]
    cfg = make_cfg(factors, "fractional_factorial", min_resolution=res)
    matrix = quiet_generate(cfg)
    coded = np.array([[float(r.factor_values[f.name]) for f in factors] for r in matrix.runs])
    actual = _resolution(coded)
    assert len(matrix.runs) == _fewest_runs(k, res)
    if actual is None:
        # A full factorial: no defining word at all.
        assert len(matrix.runs) == 2 ** k
        return
    assert actual >= res
    alias = compute_alias_structure(matrix)
    assert alias is not None
    assert alias.resolution == actual


# ---------------------------------------------------------------------------
# Randomisation
# ---------------------------------------------------------------------------

@st.composite
def generated_cfgs(draw: st.DrawFn):  # type: ignore[no-untyped-def]
    operation = draw(st.sampled_from([
        "full_factorial", "fractional_factorial", "central_composite", "box_behnken",
        "latin_hypercube", "d_optimal", "definitive_screening", "plackett_burman",
        "mixture_simplex_lattice", "mixture_simplex_centroid", "split_plot",
    ]))
    k = draw(st.integers(3, 4))
    factors = [draw(numeric_factor(LETTERS[i])) for i in range(k)]
    if draw(st.booleans()):
        # Levels written high first: the design must still stay inside them.
        for f in factors:
            f.levels = f.levels[::-1]
    if operation == "split_plot":
        factors[0].role = "whole_plot"
    blocks = draw(st.integers(1, 2)) if operation in (
        "full_factorial", "fractional_factorial", "central_composite", "box_behnken",
        "split_plot") else 1
    return make_cfg(factors, operation, block_count=blocks,
                    replicate_center=draw(st.integers(0, 2)) if operation in (
                        "full_factorial", "fractional_factorial") else 0)


def _rows(matrix):  # type: ignore[no-untyped-def]
    return [(r.run_id, r.block_id, r.whole_plot_id, tuple(sorted(r.factor_values.items())))
            for r in matrix.runs]


@given(generated_cfgs(), st.integers(0, 2**31 - 1))
def test_seeded_randomisation_repeats(cfg, seed: int) -> None:  # type: ignore[no-untyped-def]
    """The same configuration and seed give the same runs in the same
    order, and every seed gives the same set of runs, only reordered
    (blocks stay in order)."""
    first = quiet_generate(cfg, seed=seed)
    again = quiet_generate(cfg, seed=seed)
    assert _rows(first) == _rows(again)
    if cfg.operation != "latin_hypercube":
        other = quiet_generate(cfg, seed=seed + 1)
        assert sorted(r[1:] for r in _rows(first)) == sorted(r[1:] for r in _rows(other))
    assert [r.run_id for r in first.runs] == list(range(1, len(first.runs) + 1))
    blocks = [r.block_id for r in first.runs]
    assert blocks == sorted(blocks)


# ---------------------------------------------------------------------------
# Bounds and constraints
# ---------------------------------------------------------------------------

@given(generated_cfgs(), st.integers(0, 2**16))
def test_every_run_within_factor_ranges(cfg, seed: int) -> None:  # type: ignore[no-untyped-def]
    """Every generated run sets every factor within its lowest and highest
    level; a mixture's proportions are within 0..1 and add to 1, up to the
    six significant digits every computed setting is written with (a
    convention: ``%.6g``, as ``format_level`` writes them), which is
    5e-6 of the value, relative to the component's range."""
    matrix = quiet_generate(cfg, seed=seed)
    mixture = cfg.operation.startswith("mixture")
    for run in matrix.runs:
        for f in cfg.factors:
            value = float(run.factor_values[f.name])
            lo, hi = sorted(float(v) for v in f.levels)
            assert lo - 1e-9 <= value <= hi + 1e-9, (f.name, value, f.levels)
        if mixture:
            values = [float(run.factor_values[f.name]) for f in cfg.factors]
            spans = [float(f.levels[1]) - float(f.levels[0]) for f in cfg.factors]
            props = [(v - float(f.levels[0])) / s
                     for v, s, f in zip(values, spans, cfg.factors)]
            rounding = sum(5e-6 * abs(v) / abs(s) for v, s in zip(values, spans))
            assert abs(sum(props) - 1.0) <= rounding + 1e-12


@given(generated_cfgs(), st.integers(0, 2**16), st.floats(0.2, 0.8),
       st.sampled_from(["<=", ">="]))
def test_every_run_satisfies_constraints(cfg, seed: int, frac: float, op: str) -> None:  # type: ignore[no-untyped-def]
    """With a linear constraint on two factors, every run kept satisfies
    it; a run the constraint would drop is never in the design."""
    a, b = cfg.factors[0], cfg.factors[1]
    mid = [sorted(float(v) for v in f.levels) for f in (a, b)]
    bound = sum(lo + frac * (hi - lo) for lo, hi in mid)
    expr = f"{a.name} + {b.name} {op} {bound:.6g}"
    unconstrained = quiet_generate(cfg, seed=seed)
    tree = parse_constraint(expr)
    feasible = [r for r in unconstrained.runs
                if evaluate_constraint(tree, r.factor_values)]
    assume(feasible)
    cfg.constraints = [expr]
    matrix = quiet_generate(cfg, seed=seed)
    for run in matrix.runs:
        assert evaluate_constraint(tree, run.factor_values), (expr, run.factor_values)
    if cfg.operation != "latin_hypercube":
        # Filtering keeps exactly the feasible runs of the same design.
        assert len(matrix.runs) == len(feasible)
