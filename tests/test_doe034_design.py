# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Design-generation and aliasing faults from the DOE-034 adversarial review.

One test (or a few) per finding, each failing on 0.8.15: mixture centre
points off the simplex (F8), an invented level for a categorical factor
(F9), the alias report after constraints (F10, and Resolution II for
identical columns), the 100,000-run limit for fractional_factorial (F11),
mixture design metrics (F12), centre points for a factor with three levels
(F13), central_composite with one factor (F15), alias names (F16) and
G-efficiency above 100% (F38). The CCD run-count docs (F14, F55) are
checked against what is built.
"""

from __future__ import annotations

import json
import re
import sys
from itertools import combinations
from pathlib import Path

import numpy as np
import pytest

from doe import design as design_mod
from doe.aliasing import compute_alias_structure, fracfact_alias_map
from doe.cli import main
from doe.config import load_config
from doe.design import MAX_RUNS, evaluate_design, generate_design
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar

ROOT = Path(__file__).resolve().parent.parent


def _cfg(operation, factors, **kw):
    cfg = DOEConfig(factors=factors, fixed_factors={},
                    responses=[ResponseVar("y", optimize="maximize")],
                    block_count=1, test_script="", operation=operation,
                    processed_directory="", out_directory="")
    for key, value in kw.items():
        setattr(cfg, key, value)
    return cfg


def _cont(name, levels):
    return Factor(name=name, levels=list(levels), type="continuous")


def _mixture(names="ABC", levels=("0", "1")):
    return [_cont(n, levels) for n in names]


def _write(tmp_path, raw):
    path = tmp_path / "c.json"
    path.write_text(json.dumps(raw))
    return str(path)


# ---------------------------------------------------------------- F8


def test_f8_mixture_centre_points_are_the_centroid():
    cfg = _cfg("mixture_simplex_lattice", _mixture(), replicate_center=2)
    matrix = generate_design(cfg, seed=1)
    assert len(matrix.runs) == 8
    for run in matrix.runs:
        total = sum(float(v) for v in run.factor_values.values())
        assert total == pytest.approx(1.0, abs=1e-5)
    centres = [r for r in matrix.runs
               if all(v == "0.333333" for v in r.factor_values.values())]
    assert len(centres) == 2


def test_f8_mixture_centroid_in_the_factors_units():
    # Levels 0..100 make percentages: the centroid of 4 components is 25 each.
    cfg = _cfg("mixture_simplex_centroid", _mixture("ABCD", ("0", "100")),
               replicate_center=1)
    matrix = generate_design(cfg, seed=1)
    assert len(matrix.runs) == 16
    for run in matrix.runs:
        assert sum(float(v) for v in run.factor_values.values()) == pytest.approx(100, abs=1e-3)
    assert sum(all(v == "25" for v in r.factor_values.values()) for r in matrix.runs) == 2


# ---------------------------------------------------------------- F9


def test_f9a_centre_points_hold_a_categorical_factor_at_a_real_level():
    cfg = _cfg("full_factorial",
               [_cont("T", ["100", "200"]),
                Factor(name="cat", levels=["1", "2"], type="categorical")],
               replicate_center=2)
    matrix = generate_design(cfg, seed=1)
    assert {r.factor_values["cat"] for r in matrix.runs} == {"1", "2"}
    centres = [r for r in matrix.runs if r.factor_values["T"] == "150"]
    assert [r.factor_values["cat"] for r in centres] == ["1", "1"]


def test_f9b_definitive_screening_keeps_a_categorical_factor_at_its_levels():
    factors = [_cont("A", ["0", "10"]), _cont("B", ["0", "10"]),
               Factor(name="cat", levels=["1", "2"], type="categorical")]
    matrix = generate_design(_cfg("definitive_screening", factors), seed=1)
    cats = [r.factor_values["cat"] for r in matrix.runs]
    assert set(cats) == {"1", "2"}
    assert cats.count("1") == cats.count("2")
    # One more run than the 9 of a 3-factor DSD: the centre run is split.
    assert len(matrix.runs) == 10
    centres = [r for r in matrix.runs
               if r.factor_values["A"] == "5" and r.factor_values["B"] == "5"]
    assert sorted(r.factor_values["cat"] for r in centres) == ["1", "2"]


@pytest.mark.parametrize("m", [3, 4, 5, 6, 8])
def test_f9b_categorical_dsd_keeps_the_foldover(m):
    from doe.conference import definitive_screening_matrix
    X = design_mod._dsd_with_categorical(definitive_screening_matrix(m), [m - 1])
    assert len(X) == len(definitive_screening_matrix(m)) + 1
    assert set(np.unique(X[:, m - 1])) == {-1.0, 1.0}
    assert X.sum(axis=0) == pytest.approx(np.zeros(m))
    two_fi = np.column_stack([X[:, a] * X[:, b] for a, b in combinations(range(m), 2)])
    assert np.abs(X.T @ two_fi).max() == pytest.approx(0)
    squares = X[:, :m - 1] ** 2
    assert np.abs(X.T @ (squares - squares.mean(axis=0))).max() == pytest.approx(0)


# ---------------------------------------------------------------- F10


def _constrained_fraction():
    cfg = _cfg("fractional_factorial", [_cont(n, ["0", "10"]) for n in "ABCDE"],
               min_resolution=5, constraints=["A + B < 20"])
    return generate_design(cfg, seed=1)


def test_f10_alias_report_after_constraints_is_not_resolution_v():
    matrix = _constrained_fraction()
    assert len(matrix.runs) == 12
    alias = compute_alias_structure(matrix)
    assert alias is not None
    assert alias.resolution is None
    text = " ".join(alias.notes)
    assert "Resolution V" not in text
    assert "Not a regular fraction" in text and "0.33" in text
    assert "cannot estimate" in text and "16 terms, rank 12" in text


def test_f10_info_alias_lines_describe_the_runs_left():
    lines = [str(x) for x in _constrained_fraction().metadata["alias_structure"]]
    assert lines[0].startswith("Constraints removed 4 of 16 runs")
    assert "a = bcde" not in lines and "A = B*C*D*E" not in lines
    assert any(line.startswith("A ~ B (0.33)") for line in lines)


def test_f10_constrained_fraction_with_a_factor_left_at_one_level():
    cfg = _cfg("fractional_factorial", [_cont(n, ["0", "10"]) for n in "ABCD"],
               constraints=["A < 5"])
    lines = [str(x) for x in generate_design(cfg, seed=1).metadata["alias_structure"]]
    assert lines[0].startswith("Constraints removed 4 of 8 runs")
    assert "no alias structure" in lines[1]


def test_f10_regular_fraction_keeps_its_resolution():
    cfg = _cfg("fractional_factorial", [_cont(n, ["0", "10"]) for n in "ABCDE"],
               min_resolution=5)
    alias = compute_alias_structure(generate_design(cfg, seed=1))
    assert alias is not None and alias.resolution == 5


def test_identical_columns_are_resolution_ii():
    rows = [("0", "0", "0"), ("1", "1", "0"), ("0", "0", "1"), ("1", "1", "1")]
    runs = [ExperimentRun(run_id=i + 1, block_id=1, factor_values=dict(zip("ABC", r)))
            for i, r in enumerate(rows)]
    matrix = DesignMatrix(runs=runs, factor_names=list("ABC"),
                          operation="fractional_factorial", metadata={})
    alias = compute_alias_structure(matrix)
    assert alias is not None and alias.resolution == 2
    assert "or higher" not in alias.notes[0]
    assert alias.notes[0].startswith("Resolution II")


# ---------------------------------------------------------------- F11


def test_f11_unreachable_resolution_is_refused_before_building(monkeypatch):
    def boom(*a, **k):  # pragma: no cover - must not be reached
        raise AssertionError("built the design")
    monkeypatch.setattr(design_mod, "_fractional_factorial_matrix", boom)
    cfg = _cfg("fractional_factorial", [_cont(f"X{i}", ["0", "1"]) for i in range(17)],
               min_resolution=18)
    with pytest.raises(ValueError, match="131,072 runs.*min_resolution"):
        generate_design(cfg)


def test_f11_resolution_equal_to_the_factor_count_is_refused_when_too_big(monkeypatch):
    monkeypatch.setattr(design_mod, "_fractional_factorial_matrix",
                        lambda *a, **k: pytest.fail("built the design"))
    cfg = _cfg("fractional_factorial", [_cont(f"X{i}", ["0", "1"]) for i in range(18)],
               min_resolution=18)
    with pytest.raises(ValueError, match="131,072 runs"):
        generate_design(cfg)


def test_f11_search_past_the_limit_is_refused(monkeypatch):
    seen = {}

    def none(n, min_res, max_runs=None):
        seen["max_runs"] = max_runs
        return None
    monkeypatch.setattr(design_mod, "_fractional_factorial_matrix", none)
    cfg = _cfg("fractional_factorial", [_cont(f"X{i}", ["0", "1"]) for i in range(6)],
               min_resolution=4)
    with pytest.raises(ValueError, match="needs more than 100,000 runs"):
        generate_design(cfg)
    assert seen["max_runs"] == MAX_RUNS


@pytest.mark.parametrize("n, res, runs", [(3, 3, 4), (4, 4, 8), (5, 5, 16), (4, 5, 16)])
def test_f11_resolution_at_or_above_the_factor_count(n, res, runs):
    from doe.design import _design_resolution, _fractional_factorial_matrix
    matrix = _fractional_factorial_matrix(n, res)
    assert matrix is not None and len(matrix) == runs
    assert _design_resolution(matrix) >= res


# ---------------------------------------------------------------- F12


def test_f12_simplex_lattice_is_d_optimal_for_the_quadratic_scheffe_model():
    cfg = _cfg("mixture_simplex_lattice", _mixture(), block_count=2)
    metrics = evaluate_design(generate_design(cfg, seed=1), cfg)
    assert metrics["scheffe_terms"] == 6
    assert metrics["d_efficiency"] == pytest.approx(100)
    assert metrics["g_efficiency"] == pytest.approx(100)
    assert "a_efficiency" not in metrics


def test_f12_mixture_metrics_are_not_zero():
    for op in ("mixture_simplex_lattice", "mixture_simplex_centroid"):
        cfg = _cfg(op, _mixture())
        metrics = evaluate_design(generate_design(cfg, seed=1), cfg)
        assert 50 < metrics["d_efficiency"] <= 100
        assert 50 < metrics["g_efficiency"] <= 100


def test_f12_lattice_under_the_linear_scheffe_model():
    # 6 runs: one too few for the quadratic form, so the linear one is
    # fitted. M = X'X/6 = [[1/4, 1/24, 1/24], ...]: |M| = (1/4 - 1/24)^2
    # (1/4 + 2/24) = (5/24)^2 (1/3), against the vertices' (1/3)^3.
    cfg = _cfg("mixture_simplex_lattice", _mixture())
    metrics = evaluate_design(generate_design(cfg, seed=1), cfg)
    expected = ((5 / 24) ** 2 * (1 / 3) / (1 / 3) ** 3) ** (1 / 3) * 100
    assert metrics["scheffe_terms"] == 3
    assert metrics["d_efficiency"] == pytest.approx(expected)


def test_f12_mixture_with_proportion_levels_and_a_singular_design():
    factors = [Factor(name=n, levels=["lo", "hi"], type="continuous") for n in "AB"]
    cfg = _cfg("mixture_simplex_lattice", factors)
    runs = [ExperimentRun(run_id=i + 1, block_id=1,
                          factor_values={"A": "0.5000", "B": "0.5000"}) for i in range(3)]
    matrix = DesignMatrix(runs=runs, factor_names=["A", "B"],
                          operation="mixture_simplex_lattice", metadata={})
    metrics = evaluate_design(matrix, cfg)
    assert metrics["d_efficiency"] == 0.0 and metrics["g_efficiency"] == 0.0


def test_f12_info_prints_the_scheffe_metrics(tmp_path, capsys, monkeypatch):
    raw = {"factors": [{"name": n, "levels": ["0", "1"], "type": "continuous"} for n in "ABC"],
           "responses": [{"name": "y"}],
           "settings": {"operation": "mixture_simplex_lattice"}}
    monkeypatch.setattr(sys, "argv",
                        ["doe", "info", "--config", _write(tmp_path, raw), "--seed", "1"])
    main()
    out = capsys.readouterr().out
    assert "3-term Scheffé model" in out
    assert "A-efficiency: n/a" in out
    assert "D-efficiency: 0.0%" not in out


# ---------------------------------------------------------------- F13


def test_f13_centre_point_of_a_three_level_factor_is_its_middle():
    cfg = _cfg("full_factorial", [_cont("A", ["0", "10"]), _cont("B", ["0", "5", "10"])],
               replicate_center=2)
    matrix = generate_design(cfg, seed=1)
    centres = [r.factor_values for r in matrix.runs if r.run_id > 0
               and r.factor_values["A"] == "5"]
    assert centres == [{"A": "5", "B": "5"}] * 2


def test_f13_uneven_three_levels_centre_on_the_whole_range():
    cfg = _cfg("full_factorial", [_cont("A", ["0", "10"]), _cont("B", ["0", "2", "10"])],
               replicate_center=1)
    centres = [r.factor_values for r in generate_design(cfg, seed=1).runs
               if r.factor_values["A"] == "5"]
    assert centres == [{"A": "5", "B": "5"}]


def test_f13_non_numeric_continuous_factor_keeps_its_first_level():
    cfg = _cfg("full_factorial",
               [_cont("A", ["0", "10"]), Factor(name="m", levels=["x", "y"], type="ordinal"),
                Factor(name="one", levels=["3"], type="continuous")],
               replicate_center=1)
    centres = [r.factor_values for r in generate_design(cfg, seed=1).runs
               if r.factor_values["A"] == "5"]
    assert centres == [{"A": "5", "m": "x", "one": "3"}]


# ---------------------------------------------------------------- F14 / F55


def _ccd_runs(k):
    cfg = _cfg("central_composite", [_cont(f"X{i}", ["150", "200"]) for i in range(k)])
    return generate_design(cfg, seed=1)


def test_f14_ccd_run_counts_match_the_fundamentals_table():
    doc = (ROOT / "docs" / "doe_fundamentals.md").read_text()
    for k, total in ((2, 16), (3, 22), (4, 32), (5, 50)):
        assert len(_ccd_runs(k).runs) == total
        assert re.search(rf"\| {k} \| {2 ** k} \| {2 * k} \| 8 \| {total} \|", doc)
    assert "face-centred CCD (α = 1)" in doc
    assert "extend beyond the factorial range" not in doc


def test_f14_ccd_star_points_stay_in_range():
    values = {float(v) for r in _ccd_runs(2).runs for v in r.factor_values.values()}
    assert values == {150.0, 175.0, 200.0}


def test_f14_box_behnken_counts_match_the_table():
    doc = (ROOT / "docs" / "doe_fundamentals.md").read_text()
    for k, total in ((3, 15), (4, 27), (5, 43)):
        cfg = _cfg("box_behnken", [_cont(f"X{i}", ["0", "1"]) for i in range(k)])
        assert len(generate_design(cfg, seed=1).runs) == total
        assert f"| 3 | {total} | {len(_ccd_runs(k).runs)} for CCD |" in doc


def test_f55_use_cases_no_longer_promise_star_points_beyond_the_range():
    offenders = []
    for readme in (ROOT / "doe" / "use_cases").glob("*/README.md"):
        config = readme.parent / "config.json"
        if not config.exists() or "central_composite" not in config.read_text():
            continue
        text = readme.read_text().lower()
        if re.search(r"beyond (the|your)[^.]*range|circumscribed star", text):
            offenders.append(readme.parent.name)
    assert offenders == []
    assert "vs. 22 for CCD" in (ROOT / "doe" / "use_cases" / "01_reactor_optimization"
                               / "README.md").read_text()


# ---------------------------------------------------------------- F15


def test_f15_central_composite_with_one_factor_is_a_clean_error(tmp_path):
    raw = {"factors": [{"name": "A", "levels": ["0", "10"], "type": "continuous"}],
           "responses": [{"name": "y"}],
           "settings": {"operation": "central_composite"}}
    with pytest.raises(ValueError, match="at least 2 factors"):
        load_config(_write(tmp_path, raw))


# ---------------------------------------------------------------- F16


def test_f16_alias_structure_uses_factor_names():
    cfg = _cfg("fractional_factorial",
               [_cont(n, ["0", "1"]) for n in ("temp", "press", "cat", "dur")])
    lines = generate_design(cfg, seed=1).metadata["alias_structure"]
    assert "temp = press*cat*dur" in lines
    assert "temp*press = cat*dur" in lines
    assert "I = temp*press*cat*dur" in lines
    assert "abcd" not in lines


def test_f16_letters_without_names_stay_pydoe3_compatible():
    import pyDOE3
    design = pyDOE3.fracfact("a b c abc")
    assert fracfact_alias_map(design)[0] == pyDOE3.fracfact_aliasing(design)[0]


# ---------------------------------------------------------------- F38


def test_f38_g_efficiency_of_a_rank_deficient_design_is_zero():
    cfg = _cfg("linear_sweep", [_cont("A", ["1", "8"]), _cont("B", ["1", "8"])],
               sweep_points=1)
    metrics = evaluate_design(generate_design(cfg, seed=1), cfg)
    assert metrics == {"d_efficiency": 0.0, "a_efficiency": 0.0, "g_efficiency": 0.0}


def test_f38_g_efficiency_never_passes_100():
    for k in (2, 3, 4):
        cfg = _cfg("full_factorial", [_cont(f"X{i}", ["0", "1"]) for i in range(k)])
        assert evaluate_design(generate_design(cfg, seed=1), cfg)["g_efficiency"] <= 100 + 1e-9
