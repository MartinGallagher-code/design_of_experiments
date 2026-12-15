# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-034: the optimize, response-surface and adaptive findings of the
adversarial review (F17-F25, F30, and three smaller faults).

Each test fails on 0.8.15. The expected values are worked out by hand in
the docstrings.
"""

from __future__ import annotations

import json
import os

import numpy as np
import pytest

from doe.adaptive import AdaptiveConfig, plan_next_batch
from doe.config import load_config
from doe.design import augment_design, generate_design
from doe.mixture import fit_scheffe
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.optimize import mixture_optimum, multi_objective, recommend
from doe.report import _mixture_optimization_html, _mixture_record
from doe.rsm import RSMModel, characterize_stationary_point, fit_rsm, steepest_ascent


def _cfg(factors, operation, responses=None, out="", constraints=()):
    return DOEConfig(
        factors=factors, fixed_factors={},
        responses=responses or [ResponseVar("y", "maximize")],
        block_count=1, test_script="", operation=operation,
        processed_directory="", out_directory=out,
        constraints=list(constraints),
    )


def _write_results(tmp_path, runs, f):
    for run in runs:
        with open(os.path.join(tmp_path, f"run_{run.run_id}.json"), "w") as fh:
            json.dump(f({k: float(v) for k, v in run.factor_values.items()}), fh)


def _mixture(tmp_path, constraints=()):
    """The review's 3-component simplex-centroid mixture, levels 0..100."""
    factors = [Factor(n, ["0", "100"], type="continuous", dtype="float") for n in "abc"]
    return _cfg(factors, "mixture_simplex_centroid",
                responses=[ResponseVar("y", "maximize"), ResponseVar("z", "minimize")],
                out=str(tmp_path), constraints=constraints)


def _blend_y(v):
    a, b, c = v["a"] / 100, v["b"] / 100, v["c"] / 100
    return {"y": 10 * a + 12 * b + 8 * c + 20 * a * b + 5 * a * c - 10 * b * c,
            "z": 3 * a + b + 2 * c + 4 * a * b}


def _assert_blends(runs):
    for run in runs:
        values = [float(v) for v in run.factor_values.values()]
        assert min(values) >= 0
        assert sum(values) == pytest.approx(100, abs=1e-3)


# ---------------------------------------------------------------------------
# F17: augment keeps a mixture design on the simplex
# ---------------------------------------------------------------------------

class TestAugmentMixture:
    def _design(self, tmp_path):
        cfg = _mixture(tmp_path)
        return generate_design(cfg, seed=1), cfg

    def test_center_points_are_the_centroid(self, tmp_path):
        matrix, cfg = self._design(tmp_path)
        new = augment_design(matrix, cfg, "center_points")
        added = new.runs[7:]
        assert len(added) == 3
        assert all(r.factor_values == {"a": "33.3333", "b": "33.3333", "c": "33.3333"}
                   for r in added)
        assert new.metadata["warnings"] == []

    def test_star_points_are_the_axial_check_blends(self, tmp_path):
        """q = 3: the component at (q+1)/2q = 2/3, the others at 1/2q = 1/6."""
        matrix, cfg = self._design(tmp_path)
        new = augment_design(matrix, cfg, "star_points")
        added = new.runs[7:]
        _assert_blends(added)
        blends = sorted(tuple(r.factor_values.values()) for r in added)
        assert blends == sorted([
            ("66.6667", "16.6667", "16.6667"), ("16.6667", "66.6667", "16.6667"),
            ("16.6667", "16.6667", "66.6667"),
            ("33.3333", "33.3333", "33.3333"), ("33.3333", "33.3333", "33.3333")])
        assert "axial check blends" in new.metadata["notes"][0]

    def test_d_optimal_chooses_blends(self, tmp_path):
        matrix, cfg = self._design(tmp_path)
        new = augment_design(matrix, cfg, "d_optimal", seed=3)
        assert len(new.runs) == 11
        _assert_blends(new.runs[7:])

    def test_fold_over_is_refused(self, tmp_path):
        matrix, cfg = self._design(tmp_path)
        with pytest.raises(ValueError, match="fold_over is not defined for a mixture"):
            augment_design(matrix, cfg, "fold_over")


# ---------------------------------------------------------------------------
# F18: next-batch proposes blends for a mixture design
# ---------------------------------------------------------------------------

class TestNextBatchMixture:
    def _study(self, tmp_path, constraints=()):
        cfg = _mixture(tmp_path, constraints)
        matrix = generate_design(cfg, seed=1)
        _write_results(tmp_path, matrix.runs, _blend_y)
        return matrix, cfg

    @pytest.mark.parametrize("strategy", ["refine", "explore", "balanced",
                                          "model_guided", "bayesian"])
    def test_every_strategy_proposes_blends(self, tmp_path, strategy):
        matrix, cfg = self._study(tmp_path)
        acfg = AdaptiveConfig(strategy=strategy, batch_size=3, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=2)
        assert [r.run_id for r in new.runs] == [8, 9, 10]
        _assert_blends(new.runs)

    def test_model_guided_starts_at_the_scheffe_optimum(self, tmp_path):
        """y along a + b = 1 (c = 0) is 12 - 2a + 20a(1 - a): its maximum is
        at a = 18/40 = 0.45, b = 0.55."""
        matrix, cfg = self._study(tmp_path)
        acfg = AdaptiveConfig(strategy="model_guided", batch_size=2, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=2)
        assert new.runs[0].factor_values == {"a": "45", "b": "55", "c": "0"}

    def test_refine_stays_near_the_best_blend_and_within_constraints(self, tmp_path):
        matrix, cfg = self._study(tmp_path, constraints=["a <= 60"])
        acfg = AdaptiveConfig(strategy="refine", batch_size=4, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=5)
        _assert_blends(new.runs)
        assert all(float(r.factor_values["a"]) <= 60 for r in new.runs)

    def test_explore_honours_a_constraint(self, tmp_path):
        matrix, cfg = self._study(tmp_path, constraints=["c <= 20"])
        acfg = AdaptiveConfig(strategy="explore", batch_size=3, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=5)
        assert all(float(r.factor_values["c"]) <= 20 for r in new.runs)

    def test_multi_objective_is_refused(self, tmp_path):
        matrix, cfg = self._study(tmp_path)
        acfg = AdaptiveConfig(strategy="multi_objective", batch_size=2,
                              stopping_max_phases=0)
        with pytest.raises(ValueError, match="not available for a mixture design"):
            plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=2)

    def test_model_guided_without_a_full_model_explores_and_says_so(self, tmp_path, capsys):
        """Only the a = 0 edge is run, so a is not estimable."""
        cfg = _mixture(tmp_path)
        runs = [ExperimentRun(i, 1, {"a": "0", "b": b, "c": c}) for i, (b, c) in
                enumerate([("100", "0"), ("50", "50"), ("0", "100"), ("25", "75")], 1)]
        _write_results(tmp_path, runs, _blend_y)
        matrix = DesignMatrix(runs, ["a", "b", "c"], "mixture_simplex_centroid")
        acfg = AdaptiveConfig(strategy="model_guided", batch_size=2, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=2)
        _assert_blends(new.runs)
        assert "explore strategy instead" in capsys.readouterr().out

    def test_model_guided_tops_up_from_explore(self, tmp_path):
        """A batch larger than the spaced high-variance blends available is
        filled by explore."""
        matrix, cfg = self._study(tmp_path)
        acfg = AdaptiveConfig(strategy="model_guided", batch_size=40, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=2)
        assert len(new.runs) == 40
        assert [r.run_id for r in new.runs] == list(range(8, 48))
        _assert_blends(new.runs)

    def test_bayesian_falls_back_to_explore_and_says_so(self, tmp_path, capsys, monkeypatch):
        import doe.bo

        def boom(*args, **kwargs):
            raise RuntimeError("no fit")
        monkeypatch.setattr(doe.bo, "fit_gp", boom)
        matrix, cfg = self._study(tmp_path)
        acfg = AdaptiveConfig(strategy="bayesian", batch_size=2, stopping_max_phases=0)
        new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=2)
        _assert_blends(new.runs)
        assert "bayesian could not fit" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# F19: --multi does not search a surface whose squares are pooled
# ---------------------------------------------------------------------------

def test_multi_does_not_recommend_from_pooled_squares(tmp_path, capsys):
    """2^2 + 4 centre runs, y = 50 - 8 x1² + 0.5 x1 + 0.3 x2 (coded): the
    squares have one degree of freedom between them, so no surface optimum
    can be located and the recommendation is an observed run."""
    factors = [Factor("x1", ["0", "10"], type="continuous", dtype="float"),
               Factor("x2", ["100", "200"], type="continuous", dtype="float")]
    cfg = _cfg(factors, "full_factorial",
               [ResponseVar("y", "maximize"), ResponseVar("z", "minimize")])
    points = [(0, 100), (10, 100), (0, 200), (10, 200)] + [(5, 150)] * 4
    runs = [ExperimentRun(i, 1, {"x1": str(a), "x2": str(b)})
            for i, (a, b) in enumerate(points, 1)]

    def f(v):
        x1, x2 = (v["x1"] - 5) / 5, (v["x2"] - 150) / 50
        return {"y": 50 - 8 * x1 ** 2 + 0.5 * x1 + 0.3 * x2,
                "z": 10 + 0.2 * x1 + 0.1 * x2 + 0.01 * x1 * x2}
    _write_results(tmp_path, runs, f)
    multi_objective(DesignMatrix(runs, ["x1", "x2"], "full_factorial"), cfg,
                    results_dir=str(tmp_path))
    out = capsys.readouterr().out
    assert "from RSM model prediction" not in out
    assert "(from observed run #" in out
    assert "Note: y: The squared terms x1^2, x2^2 are not separately estimable" in out


# ---------------------------------------------------------------------------
# F20 and F22: the steepest-ascent path
# ---------------------------------------------------------------------------

def _linear_model(coefficients):
    return RSMModel(response_name="y", coefficients=coefficients, r_squared=1.0,
                    adj_r_squared=1.0, predicted_optimum={}, predicted_value=0.0)


def test_steepest_holds_a_two_level_categorical_at_its_best_level():
    """Intercept 44.7933, x1 +2.6, x2 -1.5, c +2.0 (the review's fit). c is
    held at b (its +1 level) from step 0, so step 0 predicts 46.7933 and
    step 10 (x1 coded 5, x2 coded -1.5/2.6*5 = -2.885) predicts
    44.7933 + 13 + 4.3269 + 2 = 64.1202."""
    factors = [Factor("x1", ["0", "5", "10"], type="continuous", dtype="float"),
               Factor("x2", ["100", "150", "200"], type="continuous", dtype="float"),
               Factor("c", ["a", "b"])]
    model = _linear_model({"intercept": 44.7933, "x1": 2.6, "x2": -1.5, "c": 2.0})
    path = steepest_ascent(model, ["x1", "x2", "c"], factors)
    assert [p["settings"]["c"] for p in path] == ["b"] * 11
    assert path[0]["predicted_value"] == pytest.approx(46.7933)
    assert path[10]["predicted_value"] == pytest.approx(44.7933 + 13 + 1.5 * 1.5 / 2.6 * 5 + 2)


def test_steepest_categorical_with_the_largest_coefficient_does_not_shrink_the_steps():
    """c +9 is the largest coefficient; the numeric step is still 0.5 coded."""
    factors = [Factor("x1", ["0", "10"], type="continuous", dtype="float"),
               Factor("c", ["a", "b"])]
    model = _linear_model({"intercept": 0.0, "x1": 1.0, "c": -9.0})
    path = steepest_ascent(model, ["x1", "c"], factors)
    assert path[1]["settings"] == {"x1": "7.5", "c": "a"}
    assert path[1]["predicted_value"] == pytest.approx(0.5 + 9.0)


def test_steepest_predicts_at_the_rounded_setting():
    """y = 10n + x2 over n 1..4 (whole numbers) and x2 0..1. Step 0 shows
    n = 2 (2.5 rounded), x2 = 0.5, so it predicts 20.5, not 25.5; steps 4
    and 5 both show n = 6 and predict alike to within the x2 change."""
    factors = [Factor("n", ["1", "4"], type="continuous"),
               Factor("x2", ["0", "1"], type="continuous", dtype="float")]
    runs = [ExperimentRun(i, 1, {"n": n, "x2": x}) for i, (n, x) in
            enumerate([("4", "1"), ("1", "0"), ("4", "0"), ("1", "1")], 1)]
    y = {1: 41.0, 2: 10.0, 3: 40.0, 4: 11.0}
    model = fit_rsm(runs, y, ["n", "x2"], factors, model_type="linear")
    path = steepest_ascent(model, ["n", "x2"], factors)
    assert path[0]["settings"] == {"n": "2", "x2": "0.5"}
    assert path[0]["predicted_value"] == pytest.approx(20.5)
    assert path[4]["settings"]["n"] == path[5]["settings"]["n"] == "6"
    assert path[5]["predicted_value"] - path[4]["predicted_value"] == pytest.approx(
        1 / 120, abs=1e-6)


# ---------------------------------------------------------------------------
# F21 and F24: the stationary point of a ridge system
# ---------------------------------------------------------------------------

def _quadratic(coefficients):
    return _linear_model(coefficients)


_TWO = [Factor("x1", ["0", "10"], type="continuous", dtype="float"),
        Factor("x2", ["100", "200"], type="continuous", dtype="float")]


def test_a_rounding_zero_eigenvalue_is_not_inverted():
    """y = 50 - 8 x1² + 0.5 x1 + 0.3 x2 with x2² fitted as 1e-14: along x1
    the stationary point is 0.5/16 = 0.03125 (x1 = 5.15625), y = 50.0078;
    along x2 the response keeps rising, so it is a rising ridge."""
    model = _quadratic({"intercept": 50.0, "x1": 0.5, "x2": 0.3, "x1*x2": 0.0,
                        "x1^2": -8.0, "x2^2": 1e-14})
    sp = characterize_stationary_point(model, ["x1", "x2"], _TWO)
    assert sp.nature == "rising_ridge"
    assert sp.coded_location == pytest.approx({"x1": 0.03125, "x2": 0.0}, abs=1e-9)
    assert sp.natural_location == {"x1": "5.15625", "x2": "150"}
    assert sp.predicted_value == pytest.approx(50 + 0.5 ** 2 / 32)
    assert sp.inside_design_region is False
    assert "keeps rising" in sp.notes[-1]


def test_a_falling_ridge_for_a_minimum():
    model = _quadratic({"intercept": 0.0, "x1": 0.0, "x2": 0.4, "x1*x2": 0.0,
                        "x1^2": 2.0, "x2^2": 0.0})
    sp = characterize_stationary_point(model, ["x1", "x2"], _TWO)
    assert sp.nature == "falling_ridge"
    assert "keeps falling" in sp.notes[-1]


def test_a_flat_topped_maximum_is_a_stationary_ridge():
    """y = 50 - 4 x1² - 0.05 x2²: eigenvalues -8 and -0.1 (under 5% of 8),
    the stationary point at the centre: a stationary ridge, not rising."""
    model = _quadratic({"intercept": 50.0, "x1": 0.0, "x2": 0.0, "x1*x2": 0.0,
                        "x1^2": -4.0, "x2^2": -0.05})
    sp = characterize_stationary_point(model, ["x1", "x2"], _TWO)
    assert sp.nature == "stationary_ridge"
    assert sp.coded_location == pytest.approx({"x1": 0.0, "x2": 0.0})
    assert sp.predicted_value == pytest.approx(50.0)
    assert sp.inside_design_region is True
    assert "maximum is a ridge" in sp.notes[-1]


def test_a_ridge_whose_point_is_just_inside_is_stationary():
    """x2² = 0.01 (eigenvalue 0.02, under 5% of 4) with x2 slope 0.01: the
    point along x2 is -0.01/0.02 = -0.5, inside the region."""
    model = _quadratic({"intercept": 0.0, "x1": 0.0, "x2": 0.01, "x1*x2": 0.0,
                        "x1^2": 2.0, "x2^2": 0.01})
    sp = characterize_stationary_point(model, ["x1", "x2"], _TWO)
    assert sp.nature == "stationary_ridge"
    assert sp.coded_location == pytest.approx({"x1": 0.0, "x2": -0.5})
    assert "minimum is a ridge" in sp.notes[-1]


def test_a_ridge_whose_point_is_far_outside_is_rising():
    """x2² = -0.01 with slope 0.1: the point along x2 is at +5, outside."""
    model = _quadratic({"intercept": 0.0, "x1": 0.0, "x2": 0.1, "x1*x2": 0.0,
                        "x1^2": -2.0, "x2^2": -0.01})
    sp = characterize_stationary_point(model, ["x1", "x2"], _TWO)
    assert sp.nature == "rising_ridge"
    assert sp.coded_location == pytest.approx({"x1": 0.0, "x2": 0.0})


# ---------------------------------------------------------------------------
# F23: curvature and interaction notes do not depend on the response's units
# ---------------------------------------------------------------------------

def _ccd_study(tmp_path, scale):
    """A face-centred CCD (16 runs) of y = scale·(50 - 4(x1-.3)² - 3(x2+.2)²
    + (x1-.3)(x2+.2)) in coded units."""
    factors = [Factor("x1", ["0", "10"], type="continuous", dtype="float"),
               Factor("x2", ["100", "200"], type="continuous", dtype="float")]
    cfg = _cfg(factors, "central_composite")
    coded = [(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)] + [(0, 0)] * 7
    runs = [ExperimentRun(i, 1, {"x1": str(5 + 5 * a), "x2": str(150 + 50 * b)})
            for i, (a, b) in enumerate(coded, 1)]

    def f(v):
        x1, x2 = (v["x1"] - 5) / 5, (v["x2"] - 150) / 50
        return {"y": scale * (50 - 4 * (x1 - .3) ** 2 - 3 * (x2 + .2) ** 2
                              + (x1 - .3) * (x2 + .2))}
    _write_results(tmp_path, runs, f)
    return DesignMatrix(runs, ["x1", "x2"], "central_composite"), cfg


@pytest.mark.parametrize("scale", [1.0, 0.01])
def test_curvature_verdict_is_the_same_in_any_units(tmp_path, capsys, scale):
    matrix, cfg = _ccd_study(tmp_path, scale)
    recommend(matrix, cfg, results_dir=str(tmp_path))
    out = capsys.readouterr().out
    assert out.count("concave (has a maximum)") == 2
    assert "negligible curvature" not in out
    assert "Notable interactions:" in out
    assert "(synergistic)" in out


def test_a_constant_response_has_no_notable_term(tmp_path, capsys):
    matrix, cfg = _ccd_study(tmp_path, 0.0)
    recommend(matrix, cfg, results_dir=str(tmp_path))
    out = capsys.readouterr().out
    assert out.count("negligible curvature") == 2
    assert "Notable interactions:" not in out


def test_a_failed_quadratic_fit_is_reported(tmp_path, capsys, monkeypatch):
    """recommend's quadratic block no longer swallows every exception: a
    failed fit is said, and only the fit is guarded."""
    import doe.optimize
    real = doe.optimize.fit_rsm

    def fit(*args, **kwargs):
        if kwargs.get("model_type") == "quadratic":
            raise np.linalg.LinAlgError("singular")
        return real(*args, **kwargs)
    monkeypatch.setattr(doe.optimize, "fit_rsm", fit)
    matrix, cfg = _ccd_study(tmp_path, 1.0)
    recommend(matrix, cfg, results_dir=str(tmp_path))
    out = capsys.readouterr().out
    assert "Note: the quadratic model could not be fitted (singular)" in out
    assert "Curvature analysis" not in out


# ---------------------------------------------------------------------------
# F25: a mixture term the runs cannot estimate
# ---------------------------------------------------------------------------

def _edge_runs():
    """a <= 30 left only a = 0 blends: (0,0,100), (0,50,50), (0,100,0)."""
    return [ExperimentRun(i, 1, {"a": "0", "b": b, "c": c}) for i, (b, c) in
            enumerate([("0", "100"), ("50", "50"), ("100", "0")], 1)]


def test_a_component_no_run_contains_is_not_estimable():
    runs = _edge_runs()
    y = {r.run_id: _blend_y({k: float(v) for k, v in r.factor_values.items()})["y"]
         for r in runs}
    model = fit_scheffe(runs, y, ["a", "b", "c"], model_form="linear")
    assert model.not_estimable == ["a"]
    # Rank 2 with 3 runs: one residual degree of freedom, not saturated.
    assert (model.n_observations, model.n_parameters) == (3, 2)
    assert model.terms[0].std_error is None
    assert "a: not estimable" in model.notes[0]


def test_a_saturated_fit_also_names_what_it_cannot_estimate():
    runs = _edge_runs()[:2]
    model = fit_scheffe(runs, {1: 8.0, 2: 7.5}, ["a", "b", "c"], model_form="linear")
    assert model.not_estimable == ["a"]
    assert any("a: not estimable" in n for n in model.notes)


def test_no_mixture_optimum_from_a_term_that_is_not_estimable(tmp_path, capsys):
    cfg = _mixture(tmp_path, constraints=["a <= 30"])
    runs = _edge_runs()
    _write_results(tmp_path, runs, _blend_y)
    matrix = DesignMatrix(runs, ["a", "b", "c"], "mixture_simplex_centroid")
    recommend(matrix, cfg, results_dir=str(tmp_path), response_name="y")
    out = capsys.readouterr().out
    assert "a                              not estimable" in out
    assert "Mixture optimum not found" in out
    assert "Mixture optimum (" not in out

    model, opt = mixture_optimum(runs, {1: 8.0, 2: 7.5, 3: 12.0}, ["a", "b", "c"],
                                 cfg.factors, "y", "maximize")
    assert opt is None
    record = _mixture_record(runs, {1: 8.0, 2: 7.5, 3: 12.0}, matrix, cfg, "y",
                             "maximize")
    assert record["not_estimable"] == ["a"]
    assert "a cannot be estimated" in _mixture_optimization_html(record)

    multi_objective(matrix, cfg, results_dir=str(tmp_path))
    out = capsys.readouterr().out
    assert "Warning: response 'y': a cannot be estimated" in out
    assert "Not enough responses" in out


# ---------------------------------------------------------------------------
# F30: desirability weights and bounds
# ---------------------------------------------------------------------------

def _config_file(tmp_path, response):
    raw = {"factors": [{"name": "A", "type": "continuous", "levels": ["0", "10"]}],
           "responses": [{"name": "y"}, response],
           "settings": {"operation": "full_factorial"}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw))
    return str(path)


@pytest.mark.parametrize("response,message", [
    ({"name": "z", "weight": -1}, "'weight' must be a number above 0"),
    ({"name": "z", "weight": 0}, "'weight' must be a number above 0"),
    ({"name": "z", "bounds": [20, 0]}, "low below high"),
    ({"name": "z", "bounds": [5, 5]}, "low below high"),
])
def test_bad_weight_or_bounds_are_refused(tmp_path, response, message):
    with pytest.raises(ValueError, match=message):
        load_config(_config_file(tmp_path, response))


def test_good_weight_and_bounds_load(tmp_path):
    cfg = load_config(_config_file(tmp_path, {"name": "z", "weight": 0.5,
                                              "bounds": [0, 20]}))
    assert (cfg.responses[1].weight, cfg.responses[1].bounds) == (0.5, [0, 20])


# ---------------------------------------------------------------------------
# model_guided says when it falls back
# ---------------------------------------------------------------------------

def _square(tmp_path):
    factors = [Factor("A", ["0", "10"], type="continuous", dtype="float"),
               Factor("B", ["0", "10"], type="continuous", dtype="float")]
    cfg = _cfg(factors, "full_factorial", out=str(tmp_path))
    runs = [ExperimentRun(i, 1, {"A": a, "B": b}) for i, (a, b) in
            enumerate([("0", "0"), ("10", "0"), ("0", "10"), ("10", "10")], 1)]
    _write_results(tmp_path, runs, lambda v: {"y": v["A"] + v["B"]})
    return DesignMatrix(runs, ["A", "B"], "full_factorial"), cfg


def test_model_guided_says_when_it_pads_with_explore(tmp_path, capsys, monkeypatch):
    def boom(m):
        raise np.linalg.LinAlgError("no inverse")
    monkeypatch.setattr("doe.adaptive._safe_pinv", boom)
    matrix, cfg = _square(tmp_path)
    acfg = AdaptiveConfig(strategy="model_guided", batch_size=3, stopping_max_phases=0)
    new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=1)
    assert len(new.runs) == 3
    assert "the rest come from the explore strategy" in capsys.readouterr().out


def test_model_guided_says_when_its_fit_fails(tmp_path, capsys, monkeypatch):
    def boom(*args, **kwargs):
        raise ValueError("cannot fit")
    monkeypatch.setattr("doe.rsm.fit_rsm", boom)
    matrix, cfg = _square(tmp_path)
    acfg = AdaptiveConfig(strategy="model_guided", batch_size=2, stopping_max_phases=0)
    new, _ = plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path), seed=1)
    assert len(new.runs) == 2
    assert ("model_guided could not fit a linear model (cannot fit); these runs "
            "come from the refine strategy instead.") in capsys.readouterr().out


def test_steepest_with_no_numeric_factor_says_there_is_no_path(tmp_path, capsys,
                                                               monkeypatch):
    """F20: only numeric factors move along a path; with none there is none."""
    import sys

    import doe.cli
    out = tmp_path / "out"
    raw = {"factors": [{"name": "c", "type": "categorical", "levels": ["a", "b"]}],
           "responses": [{"name": "y"}],
           "settings": {"operation": "full_factorial", "out_directory": str(out)}}
    config = tmp_path / "config.json"
    config.write_text(json.dumps(raw))
    matrix = generate_design(load_config(str(config)), seed=1)
    os.makedirs(out)
    doe.cli._save_matrix(matrix, str(out))
    for run in matrix.runs:
        value = 2.0 if run.factor_values["c"] == "b" else 1.0
        (out / f"run_{run.run_id}.json").write_text(json.dumps({"y": value}))
    monkeypatch.setattr(sys, "argv", ["doe", "optimize", "--config", str(config),
                                      "--steepest"])
    doe.cli.main()
    assert "No path: the linear model has no slope in any numeric factor." in \
        capsys.readouterr().out
