# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Categorical factors are coded as effect (indicator) columns (DOE-014).

``rsm._encode_factor_value`` coded a categorical factor with more than two
levels as one number, its index in sorted order scaled to -1..+1. So the
D-optimal design, which maximises det(X'X) for that one column, never chose
the middle level of a three-level factor (scheduler ``[mq-deadline, none,
bfq]``: mq-deadline never appeared in the 10-run design), and the quadratic
RSM squared the index, as if the alphabetical order of the levels meant
something.

Now a factor coded by its levels with k > 2 levels has k - 1 effect-coded
columns (``name[level]`` for every level but the first; since the DOE-034
follow-up, the first the config lists rather than the first sorted), no squared
term, and an interaction column with each column of every other factor. A
two-level one keeps its single -1/+1 column, now without the square that
was the intercept again.

Deterministic (seeded) and hermetic (all IO under tmp_path).
"""

from __future__ import annotations

import json
import os
from collections import Counter
from itertools import product

import numpy as np
import pytest

from doe.adaptive import AdaptiveConfig, plan_next_batch
from doe.design import evaluate_design, generate_design
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.rsm import (
    RSMModel, _build_design_matrix, _encode_columns, _factor_columns, _is_indicator_coded,
    characterize_stationary_point, compute_cross_validation, fit_rsm, optimize_surface,
    predict_runs, steepest_ascent,
)

SCHEDULER = ["mq-deadline", "none", "bfq"]


def _factor(name, levels, type="categorical", dtype=""):
    return Factor(name=name, levels=list(levels), type=type, dtype=dtype)


def _cfg(operation, factors, out_directory="", lhs_samples=0):
    return DOEConfig(factors=factors, fixed_factors={},
                     responses=[ResponseVar("y", optimize="maximize")],
                     block_count=1, test_script="", operation=operation,
                     processed_directory="", out_directory=out_directory,
                     lhs_samples=lhs_samples)


def _runs(factor_names, rows):
    return [ExperimentRun(run_id=i + 1, block_id=1, factor_values=dict(zip(factor_names, row)))
            for i, row in enumerate(rows)]


def _model(coefficients):
    return RSMModel(response_name="y", coefficients=dict(coefficients),
                    r_squared=1.0, adj_r_squared=1.0, predicted_optimum={},
                    predicted_value=0.0)


# ---------------------------------------------------------------------------
# The coding
# ---------------------------------------------------------------------------

def test_three_levels_are_two_effect_coded_columns():
    f = _factor("sched", SCHEDULER)
    assert _is_indicator_coded(f)
    # In the config's order: mq-deadline, none, bfq. mq-deadline, the
    # first, has no column (DOE-034 follow-up; it was bfq, first sorted).
    assert _factor_columns(f) == ["sched[none]", "sched[bfq]"]
    assert _encode_columns("mq-deadline", f) == [-1.0, -1.0]
    assert _encode_columns("none", f) == [1.0, 0.0]
    assert _encode_columns("bfq", f) == [0.0, 1.0]
    # Each column sums to zero over the levels; a value that is no level is
    # the average of them.
    assert np.sum([_encode_columns(lv, f) for lv in SCHEDULER], axis=0).tolist() == [0.0, 0.0]
    assert _encode_columns("kyber", f) == [0.0, 0.0]


def test_numeric_and_two_level_factors_keep_one_column():
    two = _factor("rw", ["write", "read"])
    assert not _is_indicator_coded(two)
    assert _factor_columns(two) == ["rw"]
    # The first level the config lists is -1.
    assert _encode_columns("write", two) == [-1.0]
    assert _encode_columns("read", two) == [1.0]
    x = _factor("x", ["10", "20", "30"], type="continuous", dtype="float")
    assert _factor_columns(x) == ["x"] and _encode_columns("30", x) == [1.0]
    # Numbers a categorical factor is given are still labels.
    assert _is_indicator_coded(_factor("n", ["1", "2", "4"]))
    # A continuous factor whose levels are not numbers is coded by them.
    assert _is_indicator_coded(_factor("c", ["lo", "mid", "hi"], type="continuous"))


def test_quadratic_matrix_has_indicator_interactions_and_no_categorical_square():
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER), _factor("rw", ["read", "write"])]
    names = [f.name for f in factors]
    runs = _runs(names, [("10", "none", "write"), ("0", "bfq", "read")])
    X, cols = _build_design_matrix(runs, names, factors, "quadratic")
    assert cols == [
        "intercept", "x", "sched[none]", "sched[bfq]", "rw",
        "x*sched[none]", "x*sched[bfq]", "x*rw",
        "sched[none]*rw", "sched[bfq]*rw",
        "x^2",
    ]
    assert X[0].tolist() == [1, 1, 1, 0, 1, 1, 0, 1, 1, 0, 1]
    assert X[1].tolist() == [1, -1, 0, 1, -1, 0, -1, 1, 0, -1, 1]


# ---------------------------------------------------------------------------
# D-optimal
# ---------------------------------------------------------------------------

def test_d_optimal_over_a_three_level_categorical_uses_every_level():
    """The book's case: mq-deadline, the middle of the sorted levels, was
    never chosen in the 10-run design."""
    factors = [_factor("scheduler", SCHEDULER),
               _factor("read_ahead", ["128", "4096"], type="continuous", dtype="int"),
               _factor("nr_requests", ["64", "1024"], type="continuous", dtype="int")]
    matrix = generate_design(_cfg("d_optimal", factors, lhs_samples=10), seed=1)
    counts = Counter(r.factor_values["scheduler"] for r in matrix.runs)
    assert len(matrix.runs) == 10
    assert set(counts) == set(SCHEDULER), counts
    # Balanced as the D-criterion wants it: no level gets fewer than 3 of 10.
    assert min(counts.values()) >= 3, counts
    assert evaluate_design(matrix, _cfg("d_optimal", factors))["d_efficiency"] > 0


def test_d_optimal_default_size_counts_the_indicator_columns():
    """Two four-level factors: 7 terms with the intercept, so the default
    size is 2 x 6 columns = 12 runs, not 2 x 2 factors = 4 (fewer runs than
    terms, so det(X'X) was 0 for every design)."""
    factors = [_factor("a", ["p", "q", "r", "s"]), _factor("b", ["w", "x", "y", "z"])]
    matrix = generate_design(_cfg("d_optimal", factors), seed=1)
    assert len(matrix.runs) == 12
    for f in factors:
        assert set(r.factor_values[f.name] for r in matrix.runs) == set(f.levels)


# ---------------------------------------------------------------------------
# The RSM fit
# ---------------------------------------------------------------------------

def _surface(x, level):
    """A response with a different curve at each scheduler level."""
    shift = {"mq-deadline": 5.0, "none": -3.0, "bfq": 1.0}[level]
    slope = {"mq-deadline": 2.0, "none": -1.0, "bfq": 0.5}[level]
    return 50.0 + shift + slope * x - 0.3 * x * x


def _fit_with_names(rename, model_type):
    """Fit on the same runs with the scheduler's levels renamed by *rename*."""
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", [rename[lv] for lv in SCHEDULER])]
    names = ["x", "sched"]
    rows = [(str(x), lv) for x, lv in product([0, 5, 10], SCHEDULER)]
    runs = _runs(names, [(x, rename[lv]) for x, lv in rows])
    responses = {r.run_id: _surface(float(x), lv) + 0.1 * ((i * 7) % 5 - 2)
                 for i, (r, (x, lv)) in enumerate(zip(runs, rows))}
    model = fit_rsm(runs, responses, names, factors, model_type=model_type)
    grid = _runs(names, [(str(x), rename[lv]) for x, lv in product([0, 2.5, 7, 10], SCHEDULER)])
    return model, predict_runs(model.coefficients, grid, names, factors, model_type)


ORDERS = [
    {"mq-deadline": "mq-deadline", "none": "none", "bfq": "bfq"},
    {"mq-deadline": "a", "none": "b", "bfq": "c"},      # the middle level first
    {"mq-deadline": "z", "none": "a", "bfq": "m"},      # and last
]


@pytest.mark.parametrize("model_type", ["linear", "quadratic"])
def test_rsm_prediction_does_not_depend_on_the_levels_alphabetical_order(model_type):
    reference_model, reference = _fit_with_names(ORDERS[0], model_type)
    for rename in ORDERS[1:]:
        model, predicted = _fit_with_names(rename, model_type)
        np.testing.assert_allclose(predicted, reference, rtol=0, atol=1e-9)
        assert model.r_squared == pytest.approx(reference_model.r_squared, abs=1e-12)
        assert model.adj_r_squared == pytest.approx(reference_model.adj_r_squared, abs=1e-12)


def test_quadratic_fit_recovers_a_curve_per_level():
    """With the interactions, each level's own slope is fitted exactly."""
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    names = ["x", "sched"]
    runs = _runs(names, [(str(x), lv) for x, lv in product([0, 5, 10], SCHEDULER)])
    responses = {r.run_id: _surface(float(r.factor_values["x"]), r.factor_values["sched"])
                 for r in runs}
    model = fit_rsm(runs, responses, names, factors, model_type="quadratic")
    assert model.r_squared == pytest.approx(1.0)
    assert "sched^2" not in model.coefficients
    assert set(model.coefficients) >= {"sched[none]", "sched[bfq]",
                                       "x*sched[none]", "x*sched[bfq]", "x^2"}
    cv = compute_cross_validation(runs, responses, names, factors, "quadratic", k_folds=9)
    assert cv is not None and cv.rmse == pytest.approx(0.0, abs=1e-8)


# ---------------------------------------------------------------------------
# What reads the fit: optimum, stationary point, steepest ascent, next-batch
# ---------------------------------------------------------------------------

def test_optimum_picks_the_best_level_and_the_best_setting_there():
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    names = ["x", "sched"]
    runs = _runs(names, [(str(x), lv) for x, lv in product([0, 5, 10], SCHEDULER)])
    responses = {r.run_id: _surface(float(r.factor_values["x"]), r.factor_values["sched"])
                 for r in runs}
    model = fit_rsm(runs, responses, names, factors, model_type="quadratic")

    best = optimize_surface(model, names, factors, direction="maximize")
    # By hand: mq-deadline, 55 + 2x - 0.3x^2, peaks at x = 10/3 with 58.333.
    assert best["accepted"] is True
    assert best["optimal_settings"]["sched"] == "mq-deadline"
    assert float(best["optimal_settings"]["x"]) == pytest.approx(10 / 3, rel=1e-4)
    assert best["predicted_value"] == pytest.approx(55 + 100 / 30, rel=1e-6)
    assert "3 combinations of the levels of sched" in best["reason"]
    assert list(best["optimal_settings"]) == names

    worst = optimize_surface(model, names, factors, direction="minimize")
    # none: 47 - x - 0.3x^2 is lowest at x = 10, 7.
    assert worst["optimal_settings"] == {"x": "10", "sched": "none"}
    assert worst["predicted_value"] == pytest.approx(7.0, abs=1e-6)


def test_optimum_keeps_the_interactions_between_the_other_factors():
    """Two numeric factors and a categorical: the optimum agrees with a
    brute-force search of the surface over a fine grid at every level."""
    factors = [_factor("x", ["-1", "1"], type="continuous", dtype="float"),
               _factor("z", ["-1", "1"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    names = ["x", "z", "sched"]
    coefs = {"intercept": 1.0, "x": 0.2, "z": -0.1, "x*z": 0.8, "x^2": -1.0, "z^2": -1.0,
             "sched[mq-deadline]": 0.3, "sched[none]": -0.2,
             "x*sched[mq-deadline]": 0.5, "z*sched[none]": 0.4}
    best = optimize_surface(_model(coefs), names, factors)
    grid = np.linspace(-1, 1, 81)
    rows = [(f"{x:.3f}", f"{z:.3f}", lv) for x, z, lv in product(grid, grid, SCHEDULER)]
    values = predict_runs(coefs, _runs(names, rows), names, factors, "quadratic")
    i = int(np.argmax(values))
    assert best["optimal_settings"]["sched"] == rows[i][2]
    assert best["predicted_value"] == pytest.approx(values[i], abs=1e-3)
    assert best["predicted_value"] >= values[i] - 1e-9


def test_optimum_with_only_categorical_factors_is_the_best_combination():
    factors = [_factor("sched", SCHEDULER), _factor("fs", ["ext4", "xfs", "btrfs"])]
    model = _model({"intercept": 10.0, "sched[none]": -0.5, "sched[bfq]": -1.5,
                    "fs[xfs]": 3.0, "fs[btrfs]": -3.5})
    best = optimize_surface(model, ["sched", "fs"], factors)
    # By hand: sched effects bfq -1.5, mq-deadline 2, none -0.5; fs effects
    # btrfs -3.5, ext4 0.5, xfs 3. Best: mq-deadline and xfs, 10 + 2 + 3.
    assert best["optimal_settings"] == {"sched": "mq-deadline", "fs": "xfs"}
    assert best["predicted_value"] == pytest.approx(15.0)
    assert best["accepted"] is True and best["converged"] is True
    assert best["reason"].startswith("every factor is set by its levels")


def test_optimum_reports_no_point_when_no_restart_returns_one(monkeypatch):
    import scipy.optimize

    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(scipy.optimize, "minimize", fail)
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    model = _model({"intercept": 1.0, "x": 1.0, "sched[none]": 1.0})
    result = optimize_surface(model, ["x", "sched"], factors)
    assert result["optimal_settings"] == {}
    assert result["accepted"] is False
    assert "RuntimeError: boom" in result["reason"]


def test_stationary_point_leaves_out_a_multi_level_categorical():
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    model = _model({"intercept": 0.0, "x": 1.0, "x^2": -1.0, "sched[none]": 4.0,
                    "x*sched[none]": 0.5})
    sp = characterize_stationary_point(model, ["x", "sched"], factors)
    assert sp is not None
    assert sp.factor_order == ["x"]
    assert sp.nature == "maximum"
    assert sp.coded_location == {"x": pytest.approx(0.5)}


@pytest.mark.parametrize("direction, level", [("maximize", "none"), ("minimize", "bfq")])
def test_steepest_ascent_holds_a_multi_level_categorical_at_its_best_level(direction, level):
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    # Effects: bfq -2.5, none 2, mq-deadline -(2 - 2.5) = 0.5.
    model = _model({"intercept": 1.0, "x": 1.0, "sched[none]": 2.0, "sched[bfq]": -2.5})
    path = steepest_ascent(model, ["x", "sched"], factors, direction=direction, n_steps=2)
    assert {step["settings"]["sched"] for step in path} == {level}
    effect = {"none": 2.0, "bfq": -2.5}[level]
    assert path[0]["predicted_value"] == pytest.approx(1.0 + effect)


def test_model_guided_next_batch_with_a_multi_level_categorical(tmp_path):
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    out = tmp_path / "results"
    out.mkdir()
    cfg = _cfg("full_factorial", factors, out_directory=str(out))
    names = ["x", "sched"]
    rows = [(str(x), lv) for x, lv in product([0, 5, 10], SCHEDULER)]
    matrix = DesignMatrix(runs=_runs(names, rows), factor_names=names,
                          operation="full_factorial")
    for run in matrix.runs:
        y = _surface(float(run.factor_values["x"]), run.factor_values["sched"])
        with open(os.path.join(out, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"y": y}, fh)
    new, _state = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="model_guided",
                                                             batch_size=4),
                                  results_dir=str(out), seed=3)
    assert len(new.runs) == 4
    # The model's optimum comes first: mq-deadline near x = 10/3.
    first = new.runs[0].factor_values
    assert first["sched"] == "mq-deadline"
    assert float(first["x"]) == pytest.approx(10 / 3, rel=1e-3)
    assert all(r.factor_values["sched"] in SCHEDULER for r in new.runs)


def test_predict_runs_matches_the_fit():
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    names = ["x", "sched"]
    runs = _runs(names, [(str(x), lv) for x, lv in product([0, 10], SCHEDULER)])
    responses = {r.run_id: float(r.run_id) ** 1.5 for r in runs}
    model = fit_rsm(runs, responses, names, factors, model_type="linear")
    assert model.diagnostics is not None
    np.testing.assert_allclose(predict_runs(model.coefficients, runs, names, factors, "linear"),
                               model.diagnostics.fitted_values)


# ---------------------------------------------------------------------------
# Where this meets DOE-023's column count and DOE-011's ANOVA
# ---------------------------------------------------------------------------

def test_quadratic_column_count_counts_the_indicator_columns():
    from doe.optimize import quadratic_column_count, quadratic_term_count
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("z", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    names = [f.name for f in factors]
    runs = _runs(names, [("0", "0", "bfq")])
    # 1 + mains (1 + 1 + 2) + interactions (x*z, 2 x*sched, 2 z*sched)
    # + squares (x^2, z^2): two more than three numeric factors would have.
    assert quadratic_column_count(runs, names, factors) == 12
    assert quadratic_term_count(3) == 10
    # A two-level categorical has one column and no square.
    factors[2] = _factor("mode", ["a", "b"])
    names = [f.name for f in factors]
    runs = _runs(names, [("0", "0", "a")])
    assert quadratic_column_count(runs, names, factors) == 9


def test_anova_and_rsm_code_a_multi_level_categorical_alike():
    # The additive ANOVA (DOE-011) gives a three-level categorical k - 1 = 2
    # df, as the fit gives it 2 effect-coded columns: the same model space,
    # so the ANOVA's model SS is the linear fit's regression SS.
    from doe.analysis import _compute_anova
    factors = [_factor("x", ["0", "10"], type="continuous", dtype="float"),
               _factor("sched", SCHEDULER)]
    names = ["x", "sched"]
    runs = _runs(names, [(x, s) for x in ("0", "10") for s in SCHEDULER] * 2)
    rng = np.random.default_rng(14)
    effect = {"mq-deadline": 3.0, "none": -1.0, "bfq": 5.0}
    responses = {r.run_id: 0.2 * float(r.factor_values["x"])
                 + effect[r.factor_values["sched"]] + float(rng.normal(0, 0.3))
                 for r in runs}
    table = _compute_anova(runs, responses, names, factors)
    by_source = {row.source: row for row in table.rows}
    assert set(by_source) == {"x", "sched"}
    assert by_source["sched"].df == len(_factor_columns(factors[1])) == 2
    model = fit_rsm(runs, responses, names, factors, model_type="linear")
    y = np.array([responses[r.run_id] for r in runs])
    ss_total = float(np.sum((y - y.mean()) ** 2))
    assert sum(row.ss for row in table.rows) == pytest.approx(model.r_squared * ss_total,
                                                              rel=1e-9)
