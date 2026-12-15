# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Hand-checked values for doe.rsm's optimisers and their helpers, written
to kill the mutants that survived the DOE-032 mutation run
(docs/validation.md).

The surfaces are small polynomials whose optimum, held-level reduction
or steepest-ascent path is worked out by hand in each test's comment.
"""

import numpy as np
import pytest

from doe import rsm
from doe.models import ExperimentRun, Factor
from doe.rsm import (
    RSMModel,
    _check_surface_optimum,
    _decode_categorical,
    _feasible_optimum,
    _fix_levels,
    _optimize_coded,
    optimize_surface,
    steepest_ascent,
)


def _model(coefs):
    return RSMModel(response_name="y", coefficients=dict(coefs), r_squared=1.0,
                    adj_r_squared=1.0, predicted_optimum={}, predicted_value=0.0)


def _coded(name, **kw):
    """A continuous factor coded as it is written: -1..1, not whole-number."""
    return Factor(name, ["-1", "1"], type="continuous", dtype="float", **kw)


def _cat(name, levels):
    return Factor(name, list(levels), type="categorical")


# ---------------------------------------------------------------------------
# _optimize_coded
# ---------------------------------------------------------------------------

class TestOptimizeCoded:
    def test_a_square_without_its_linear_term(self):
        # y = B^2 (no "B", no intercept) peaks at B = +-1 with y = 1; a
        # missing linear term or intercept counts as 0, not 1.
        r = _optimize_coded({"B^2": 1.0}, ["B"], [_coded("B")])
        assert abs(float(r["optimal_settings"]["B"])) == 1.0
        assert r["predicted_value"] == pytest.approx(1.0)

    def test_a_line_without_its_square(self):
        # y = A on [-1, 1]: A = 1, y = 1 (a missing "A^2" counts as 0).
        r = _optimize_coded({"A": 1.0}, ["A"], [_coded("A")])
        assert r["optimal_settings"] == {"A": "1"}
        assert r["predicted_value"] == pytest.approx(1.0)
        assert r["converged"] is True and r["accepted"] is True

    def test_flat_surface_is_its_intercept(self):
        # Every coefficient 0: the scale falls back to 1, the solver
        # converges at once, and the value is the intercept.
        r = _optimize_coded({"intercept": 3.0, "A": 0.0}, ["A"], [_coded("A")])
        assert r["accepted"] is True
        assert r["predicted_value"] == pytest.approx(3.0)

    def test_restarts_find_the_better_end(self):
        # y = A^2 - 0.5 A has two local maxima on the box: A = 1 (0.5) and
        # A = -1 (1.5). A start above 0.25 climbs to the worse one; random
        # starts over the whole box find A = -1.
        r = _optimize_coded({"A": -0.5, "A^2": 1.0}, ["A"], [_coded("A")])
        assert r["optimal_settings"] == {"A": "-1"}
        assert r["predicted_value"] == pytest.approx(1.5)

    def test_a_raising_restart_is_skipped(self, monkeypatch):
        import scipy.optimize
        real = scipy.optimize.minimize
        calls = []

        def flaky(*args, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise FloatingPointError("first restart")
            return real(*args, **kw)

        monkeypatch.setattr(scipy.optimize, "minimize", flaky)
        r = _optimize_coded({"A": 1.0}, ["A"], [_coded("A")], n_restarts=3)
        assert len(calls) == 3
        assert r["optimal_settings"] == {"A": "1"}

    def test_no_restart_returns_zero(self, monkeypatch):
        import scipy.optimize

        def boom(*args, **kw):
            raise FloatingPointError("no")

        monkeypatch.setattr(scipy.optimize, "minimize", boom)
        r = _optimize_coded({"intercept": 5.0, "A": 1.0}, ["A"], [_coded("A")])
        assert r["optimal_settings"] == {}
        assert r["predicted_value"] == 0.0
        assert r["converged"] is False and r["accepted"] is False

    def test_ordinal_and_unreadable_factors_decode(self):
        # An ordinal factor decodes over its range like a continuous one;
        # a continuous factor whose levels are not numbers gets its coded
        # value, 4 decimals.
        f = [Factor("O", ["0", "10"], type="ordinal", dtype="float"),
             Factor("N", ["low", "high"], type="continuous")]
        r = _optimize_coded({"O": 1.0, "N": -1.0}, ["O", "N"], f)
        assert r["optimal_settings"] == {"O": "10", "N": "-1.0000"}

    def test_feasible_search_is_not_converged(self):
        # y = A + B with A + B <= 0 (coded = natural here): the best
        # feasible value is 0, found by the sampled search, so the
        # solver's own flag no longer applies.
        f = [_coded("A"), _coded("B")]
        r = _optimize_coded({"A": 1.0, "B": 1.0}, ["A", "B"], f,
                            feasible=lambda s: float(s["A"]) + float(s["B"]) <= 0)
        assert r["converged"] is False and r["accepted"] is True
        assert r["predicted_value"] == pytest.approx(0.0, abs=1e-9)
        assert r["reason"] == "the best point found that satisfies every constraint"

    def test_no_feasible_point(self):
        r = _optimize_coded({"A": 1.0}, ["A"], [_coded("A")], feasible=lambda s: False)
        assert r == {"optimal_settings": {}, "predicted_value": 0.0, "converged": False,
                     "accepted": False,
                     "reason": "no sampled point satisfies every constraint"}


# ---------------------------------------------------------------------------
# _feasible_optimum
# ---------------------------------------------------------------------------

class TestFeasibleOptimum:
    def test_slanted_boundary_inside_the_box(self):
        # Minimise (A - 1)^2 + (B - 1)^2 with A + B <= 0.5: the nearest
        # point of the line to (1, 1) is (0.25, 0.25), value 2 * 0.75^2.
        def obj(x):
            return float((x[0] - 1) ** 2 + (x[1] - 1) ** 2)

        x = _feasible_optimum(obj, 2, lambda x: x[0] + x[1] <= 0.5, np.random.default_rng(1))
        assert x == pytest.approx([0.25, 0.25], abs=2e-4)
        # The pattern search stops at steps of 1e-4: within 2e-4 of it.
        assert obj(x) == pytest.approx(1.125, abs=2e-4)

    def test_box_and_constraint_both_bind(self):
        # Minimise (A + 2)^2 + (B - 2)^2 with A + B <= -0.5 on the box:
        # A stops at -1 (the box), then B at 0.5 (the line); KKT holds with
        # multipliers 2.5 (box) and 1.5 (line). Value 1 + 2.25.
        def obj(x):
            return float((x[0] + 2) ** 2 + (x[1] - 2) ** 2)

        x = _feasible_optimum(obj, 2, lambda x: x[0] + x[1] <= -0.5, np.random.default_rng(1))
        assert x == pytest.approx([-1.0, 0.5], abs=2e-4)
        assert obj(x) == pytest.approx(3.25, abs=1e-3)

    def test_upper_box_bound(self):
        # Minimise (A - 2)^2 with A <= 3 (never binding): A stops at the
        # box, 1, not beyond it.
        x = _feasible_optimum(lambda x: float((x[0] - 2) ** 2), 1,
                              lambda x: x[0] <= 3, np.random.default_rng(1))
        assert x.tolist() == [1.0]

    def test_nothing_feasible(self):
        assert _feasible_optimum(lambda x: 0.0, 2, lambda x: False,
                                 np.random.default_rng(1)) is None


# ---------------------------------------------------------------------------
# _check_surface_optimum
# ---------------------------------------------------------------------------

class TestCheckSurfaceOptimum:
    def test_a_bound_point_is_not_checked_for_curvature(self):
        # Minimise -x - x^2 on [-1, 1]: at x = 1 the gradient -3 pushes
        # into the bound, so the projected gradient is 0, and x is at its
        # bound: the downward curvature there is no saddle.
        ok, _ = _check_surface_optimum(np.array([1.0]), np.array([-1.0]), np.array([[-2.0]]))
        assert ok is True

    def test_flat_free_direction_is_not_a_saddle(self):
        ok, _ = _check_surface_optimum(np.array([0.0]), np.array([0.0]), np.array([[0.0]]))
        assert ok is True

    def test_interior_maximum_is_a_saddle(self):
        ok, why = _check_surface_optimum(np.array([0.0]), np.array([0.0]), np.array([[-1.0]]))
        assert ok is False
        assert why == "it is a saddle point of the surface, not an optimum"


# ---------------------------------------------------------------------------
# _decode_categorical
# ---------------------------------------------------------------------------

class TestDecodeCategorical:
    # The levels in the config's order (DOE-034 follow-up), not sorted.
    def test_two_levels_zero_is_the_first(self):
        assert _decode_categorical(0.0, _cat("C", "ba")) == "b"
        assert _decode_categorical(0.1, _cat("C", "ba")) == "a"

    @pytest.mark.parametrize("coded,level", [(-0.6, "c"), (0.0, "b"), (1.0, "a"), (-1.0, "d")])
    def test_four_levels(self, coded, level):
        # index = round(1.5 + 1.5 coded) into d, c, b, a: -0.6 -> 0.6 -> 1;
        # 0 -> 1.5 -> 2 (half to even); 1 -> 3; -1 -> 0.
        assert _decode_categorical(coded, _cat("C", "dcba")) == level


# ---------------------------------------------------------------------------
# _fix_levels and _optimize_levels
# ---------------------------------------------------------------------------

class TestFixLevels:
    def test_held_levels_fold_into_the_intercept(self):
        # C = b codes as C[b] = 1, C[c] = 0; D = x (its first level) as
        # D[y] = D[z] = -1. Intercept 1 + 3*1 + (-1)*0 + 0.5*(-1) + 0*(-1)
        # (no D[z] term) = 3.5, plus C[b]*D[y]: 2 * 1 * (-1) = -2 -> 1.5.
        # A: 2 + A*C[b] 0.5 * 1 = 2.5. B has no linear term: 0.
        factor_map = {"C": _cat("C", "abc"), "D": _cat("D", "xyz")}
        coefs = {"intercept": 1.0, "A": 2.0, "C[b]": 3.0, "C[c]": -1.0, "D[y]": 0.5,
                 "C[b]*D[y]": 2.0, "A*C[b]": 0.5, "A^2": -1.0, "B^2": 1.0}
        reduced = _fix_levels(coefs, {"C": "b", "D": "x"}, ["A", "B"], factor_map)
        assert reduced == pytest.approx({"intercept": 1.5, "A": 2.5, "A^2": -1.0,
                                         "B": 0.0, "B^2": 1.0, "A*B": 0.0})

    def test_no_intercept_counts_as_zero(self):
        reduced = _fix_levels({"C[b]": 3.0}, {"C": "b"}, [], {"C": _cat("C", "abc")})
        assert reduced == {"intercept": 3.0}


class TestOptimizeLevels:
    def test_exact_tie_keeps_the_first_level(self):
        # C[b] = C[c] = 1: a scores -2, b and c 1 each; b comes first.
        f = [_cat("C", "abc"), _coded("A")]
        r = optimize_surface(_model({"intercept": 0.0, "C[b]": 1.0, "C[c]": 1.0, "A": 1.0}),
                             ["C", "A"], f)
        assert r["optimal_settings"] == {"C": "b", "A": "1"}
        assert r["predicted_value"] == pytest.approx(2.0)

    def test_infeasible_first_level_with_a_free_factor(self):
        # C[b] = C[c] = -1, so a scores +2 and b and c -1 each. The
        # constraint forbids a, so the search must go on past it to b (the
        # first of the tie), with A = 1: y = -1 + 1 = 0.
        f = [_cat("C", "abc"), _coded("A")]
        r = optimize_surface(_model({"C[b]": -1.0, "C[c]": -1.0, "A": 1.0}), ["C", "A"], f,
                             constraints=["C != 'a'"])
        assert r["optimal_settings"]["C"] == "b"
        assert float(r["optimal_settings"]["A"]) == pytest.approx(1.0, abs=1e-3)
        assert r["predicted_value"] == pytest.approx(0.0, abs=1e-3)

    def test_infeasible_first_level_without_a_free_factor(self):
        f = [_cat("C", "abc")]
        r = optimize_surface(_model({"C[b]": -1.0, "C[c]": -1.0}), ["C"], f,
                             constraints=["C != 'a'"])
        assert r["optimal_settings"] == {"C": "b"}
        assert r["predicted_value"] == pytest.approx(-1.0)

    def test_no_level_is_feasible(self):
        f = [_cat("C", "abc")]
        r = rsm._optimize_levels(_model({"C[b]": 1.0}), ["C"], f, "maximize", 10,
                                 feasible=lambda s: False)
        assert r == {"optimal_settings": {}, "predicted_value": 0.0, "converged": False,
                     "accepted": False,
                     "reason": "no combination of levels satisfies every constraint"}


# ---------------------------------------------------------------------------
# steepest_ascent
# ---------------------------------------------------------------------------

class TestSteepestAscent:
    def test_two_held_factors_and_missing_terms(self):
        # Gradient (A, B) = (2, 0): steps of 0.5 coded along A. B has no
        # linear term, so it stays at 0. C (abc) is held at its best level
        # for maximising: a = -(1 + 1) = -2, b = 1, c = 1 -> b (first of
        # the tie), effect 1; D (xyz): x = -(-3) = 3 is best, effect 3.
        # No intercept. y at step s = 1 + 3 + 2 * 0.5 s.
        f = [_coded("A"), _coded("B"), _cat("C", "abc"), _cat("D", "xyz")]
        coefs = {"A": 2.0, "C[b]": 1.0, "C[c]": 1.0, "D[y]": -3.0}
        path = steepest_ascent(_model(coefs), ["A", "B", "C", "D"], f, n_steps=2)
        assert [p["predicted_value"] for p in path] == pytest.approx([4.0, 5.0, 6.0])
        assert [p["settings"] for p in path] == [
            {"A": "0", "B": "0", "C": "b", "D": "x"},
            {"A": "0.5", "B": "0", "C": "b", "D": "x"},
            {"A": "1", "B": "0", "C": "b", "D": "x"},
        ]

    def test_ordinal_and_unreadable_factors(self):
        f = [Factor("O", ["0", "10"], type="ordinal", dtype="float"),
             Factor("N", ["low", "high"], type="continuous")]
        path = steepest_ascent(_model({"O": 1.0, "N": 1.0}), ["O", "N"], f, n_steps=1)
        # N's levels are not numbers: it is held at its better level, "high"
        # (coded +1, the second the config lists), not stepped as a
        # coordinate (DOE-034 F20).
        assert path[1]["settings"] == {"O": "7.5", "N": "high"}
        assert path[1]["predicted_value"] == pytest.approx(0.5 + 1.0)

    def test_default_direction_is_maximize(self):
        path = steepest_ascent(_model({"A": -1.0}), ["A"], [_coded("A")], n_steps=1)
        assert path[1]["settings"] == {"A": "-0.5"}
        assert path[1]["predicted_value"] == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# compute_model_adequacy, on residuals and leverages set by hand
# ---------------------------------------------------------------------------

def _diag_model(resid, lev, coefs=("intercept", "A"), run_ids=None, r2=0.9, pred_r2=0.5):
    from doe.rsm import ModelDiagnostics
    m = _model({c: 1.0 for c in coefs})
    m.r_squared = r2
    m.diagnostics = ModelDiagnostics(
        residuals=list(resid), fitted_values=[0.0] * len(resid),
        hat_matrix_diag=list(lev), press=12.5, predicted_r_squared=pred_r2,
        run_ids=list(run_ids or []))
    return m


class TestModelAdequacy:
    def test_by_hand(self):
        # p = 2, n = 6. e = 1, -1, 2, -2, 0.5, -0.5: SSE 10.5, MSE 10.5/4.
        # In run order (reversed): -0.5, 0.5, -2, 2, -1, 1; differences 1,
        # -2.5, 4, -3, 2: DW = 36.25 / 10.5 = 3.452 (> 3: a note).
        # Leverage threshold 2p/n = 2/3: runs 11 (0.9) and 16 (0.7).
        # Cook's D = e^2 / (p MSE) * h / (1 - h)^2, p MSE = 5.25:
        # run 11: 1/5.25 * 0.9/0.01 = 17.14 (influential), run 13: 4/5.25
        # * 0.2/0.64 = 0.2381; threshold F(0.5; 2, 4).
        from scipy import stats

        from doe.rsm import compute_model_adequacy
        e = [1.0, -1.0, 2.0, -2.0, 0.5, -0.5]
        h = [0.9, 0.2, 0.2, 0.2, 0.2, 0.7]
        ids = [11, 12, 13, 14, 15, 16]
        a = compute_model_adequacy(_diag_model(e, h, run_ids=ids), run_ids_in_order=ids[::-1])
        assert (a.model_type, a.n_observations, a.n_parameters) == ("linear", 6, 2)
        assert (a.r_squared, a.predicted_r_squared, a.press) == (0.9, 0.5, 12.5)
        assert a.durbin_watson == pytest.approx(36.25 / 10.5)
        drift = stats.linregress(range(6), e[::-1])
        assert a.runorder_drift_slope == pytest.approx(drift.slope)
        assert a.runorder_drift_p == pytest.approx(drift.pvalue)
        w, wp = stats.shapiro(e)
        assert (a.shapiro_w, a.shapiro_p) == (pytest.approx(w), pytest.approx(wp))
        assert a.leverage_threshold == pytest.approx(2 / 3)
        assert a.high_leverage_run_ids == [11, 16]
        assert a.max_leverage == 0.9
        assert a.max_cooks_distance == pytest.approx(1 / 5.25 * 0.9 / 0.01)
        assert a.cooks_threshold == pytest.approx(stats.f.ppf(0.5, 2, 4))
        assert a.high_influence_run_ids == [11]
        assert drift.pvalue > 0.05 and wp > 0.05
        assert a.notes == [
            f"Durbin-Watson {36.25 / 10.5:.2f} is far from 2.0; check for run-order "
            "autocorrelation.",
            "Predicted R² is much lower than R² — model may be over-fit.",
        ]

    def test_order_ignored_unless_it_names_every_run(self):
        from doe.rsm import compute_model_adequacy
        e = [1.0, 2.0, -1.0, -2.0, 0.5, -0.5]
        h = [0.3] * 6
        ids = [11, 12, 13, 14, 15, 16]
        a = compute_model_adequacy(_diag_model(e, h, run_ids=ids), run_ids_in_order=[16, 15])
        # Diagnostic order: differences 1, -3, -1, 2.5, -1: 18.25 / 10.5.
        assert a.durbin_watson == pytest.approx(18.25 / 10.5)

    def test_no_run_ids_flags_positions(self):
        from doe.rsm import compute_model_adequacy
        # p = trace(H) = 1, n = 4: threshold 2p/n = 0.5; the second run
        # (position 1) is over.
        a = compute_model_adequacy(_diag_model([1.0, -1.0, 0.5, -0.5], [0.1, 0.7, 0.1, 0.1],
                                               coefs=("intercept",), pred_r2=0.85))
        assert a.high_leverage_run_ids == [1]
        assert a.notes == []

    def test_smallest_samples(self):
        # n = 2, p = 1: DW is computed (n >= 2), Cook's threshold is
        # F(0.5; 1, 1) = 1 on one residual df; no drift (n < 4), no
        # Shapiro (n < 3).
        from doe.rsm import compute_model_adequacy
        a = compute_model_adequacy(_diag_model([1.0, -1.0], [0.5, 0.5], coefs=("intercept",)))
        assert a.durbin_watson == pytest.approx(4 / 2)
        assert a.cooks_threshold == pytest.approx(1.0)
        assert a.runorder_drift_p is None and a.shapiro_p is None
        # n = 3: Shapiro-Wilk runs; n = 4: the drift regression too.
        a3 = compute_model_adequacy(_diag_model([1.0, -2.0, 1.5], [0.3] * 3,
                                                coefs=("intercept",)))
        assert a3.shapiro_p is not None and a3.runorder_drift_p is None
        a4 = compute_model_adequacy(_diag_model([1.0, -2.0, 1.5, -0.5], [0.3] * 4,
                                                coefs=("intercept",)))
        assert a4.runorder_drift_p is not None

    def test_as_many_parameters_as_runs(self):
        from doe.rsm import compute_model_adequacy
        assert compute_model_adequacy(_diag_model([0.0, 0.0], [1.0, 1.0])) is None

    def test_zero_residuals_and_full_leverage(self):
        from doe.rsm import compute_model_adequacy
        a = compute_model_adequacy(_diag_model([0.0, 0.0, 0.0], [0.5, 0.5, 1.0]))
        assert a.durbin_watson is None
        assert a.max_cooks_distance == 0.0
        assert a.notes[0] == "Residual MS is zero; Cook's distance not meaningful."
        b = compute_model_adequacy(_diag_model([0.5, -0.5, 0.0], [0.5, 0.5, 1.0]))
        assert b.max_cooks_distance == float("inf")

    @pytest.mark.parametrize("coefs,kind", [
        (("intercept", "A", "B"), "linear"),
        (("intercept", "A", "B", "A*B"), "quadratic"),
        (("intercept", "A", "A^2"), "quadratic"),
    ])
    def test_model_type(self, coefs, kind):
        from doe.rsm import compute_model_adequacy
        a = compute_model_adequacy(_diag_model([1.0, -1.0, 0.5, -0.5, 0.2], [0.5] * 5,
                                               coefs=coefs))
        assert a.model_type == kind


# ---------------------------------------------------------------------------
# characterize_stationary_point
# ---------------------------------------------------------------------------

def _stationary(coefs, factors, names=None, **kw):
    from doe.rsm import characterize_stationary_point
    names = names or [f.name for f in factors]
    return characterize_stationary_point(_model(coefs), names, factors, **kw)


class TestStationaryPoint:
    def test_three_factor_maximum_by_hand(self):
        # H = [[-2, 0.5, 0], [0.5, -4, 0], [0, 0, -1]] (the cross term
        # named "B*A"; no A*C or B*C), b = (2, -1, 0) (C has no linear term).
        # H x = -b: a = 1 + b/4 and a/2 - 4b = 1 give b = -4/31, a = 30/31,
        # c = 0. y* = 10 + b.x*/2 = 10 + 32/31. Eigenvalues -3 -+ sqrt(1.25)
        # and -1: all negative, a maximum, inside the box.
        f = [_coded("A"), _coded("B"), _coded("C")]
        sp = _stationary({"intercept": 10.0, "A": 2.0, "B": -1.0, "A^2": -1.0, "B^2": -2.0,
                          "B*A": 0.5, "C^2": -0.5}, f)
        assert sp.nature == "maximum"
        assert sp.coded_location == pytest.approx({"A": 30 / 31, "B": -4 / 31, "C": 0.0})
        assert sp.predicted_value == pytest.approx(10 + 32 / 31)
        assert sp.eigenvalues == pytest.approx([-3 - 1.25 ** 0.5, -3 + 1.25 ** 0.5, -1.0])
        assert sp.factor_order == ["A", "B", "C"]
        assert sp.inside_design_region is True
        assert sp.ridge_direction is None
        assert sp.natural_location == {"A": f"{30 / 31:.6g}", "B": f"{-4 / 31:.6g}", "C": "0"}
        # Row i of the eigenvectors belongs to eigenvalue i: H v = lambda v.
        H = np.array([[-2, 0.5, 0], [0.5, -4, 0], [0, 0, -1]])
        for lam, v in zip(sp.eigenvalues, sp.eigenvectors):
            assert H @ np.array(v) == pytest.approx(lam * np.array(v))

    def test_on_and_beyond_the_box(self):
        # y = 2A - A^2: x* = 1, on the edge (inside); y = 3A - A^2: x* = 1.5.
        assert _stationary({"A": 2.0, "A^2": -1.0}, [_coded("A")]).inside_design_region is True
        out = _stationary({"A": 3.0, "A^2": -1.0}, [_coded("A")])
        assert out.inside_design_region is False
        assert out.coded_location == pytest.approx({"A": 1.5})

    @pytest.mark.parametrize("sq,nature", [
        ((0.25, 0.5), "minimum"),          # eigenvalues 0.5 and 1, both below 1
        ((1.0, -1.0), "saddle"),
        ((1.0, 0.0), "stationary_ridge"),   # no slope along the flat axis
        ((-1.0, 0.0), "stationary_ridge"),
        ((100.0, 2.0), "stationary_ridge"),  # 4 is under 5% of 200
    ])
    def test_nature(self, sq, nature):
        f = [_coded("A"), _coded("B")]
        sp = _stationary({"A^2": sq[0], "B^2": sq[1]}, f)
        assert sp.nature == nature
        if "ridge" in nature:
            assert abs(sp.ridge_direction["B"]) == pytest.approx(1.0)

    def test_saddle_with_a_ridge(self):
        f = [_coded("A"), _coded("B"), _coded("C")]
        assert _stationary({"A^2": 1.0, "B^2": -1.0, "C^2": 0.0}, f).nature == "saddle"

    def test_flat(self):
        f = [Factor("A", ["0", "10"], type="ordinal", dtype="float"), _coded("B")]
        sp = _stationary({"intercept": 4.0, "A^2": 0.0, "B^2": 0.0}, f)
        assert sp.nature == "flat"
        assert sp.coded_location == {"A": 0.0, "B": 0.0}
        assert sp.natural_location == {"A": "5", "B": "0"}
        assert sp.eigenvalues == [0.0, 0.0]
        assert sp.predicted_value == 4.0
        assert sp.inside_design_region is True
        assert sp.factor_order == ["A", "B"]
        assert sp.notes == [] and sp.ridge_direction is None

    def test_pooled_squares_are_not_determined(self):
        m = _model({"A": 1.0, "A^2": 1.0})
        m.pooled_squares, m.curvature_df = ["A^2"], 1
        from doe.rsm import characterize_stationary_point
        sp = characterize_stationary_point(m, ["A"], [_coded("A")])
        assert (sp.nature, sp.coded_location, sp.natural_location) == ("not determined", {}, {})
        assert (sp.eigenvalues, sp.eigenvectors, sp.factor_order) == ([], [], [])
        assert sp.inside_design_region is False
        assert np.isnan(sp.predicted_value)
        assert sp.notes == [m.curvature_note() + "."]

    def test_ordinal_location_is_decoded(self):
        f = [Factor("A", ["0", "10"], type="ordinal", dtype="float")]
        sp = _stationary({"A": 1.0, "A^2": -1.0}, f)
        # x* = 0.5 coded: 7.5 on 0..10.
        assert sp.natural_location == {"A": "7.5"}


# ---------------------------------------------------------------------------
# compute_cross_validation
# ---------------------------------------------------------------------------

def _line_runs(ys):
    runs = [ExperimentRun(i, 1, {"x": str(i - 1)}) for i in range(1, len(ys) + 1)]
    return runs, {i: float(v) for i, v in enumerate(ys, start=1)}


_X = [Factor("x", ["0", "3"], type="continuous", dtype="float")]


class TestCrossValidation:
    def test_leave_one_out_line_by_hand(self):
        # y = 0, 1, 2, 4 at x = 0..3; four runs give k = 4 (one out each).
        # Left out x=0: line through (1,1),(2,2),(3,4) is 1.5x - 2/3, error
        # 2/3. x=1: slope 6/(42/9) = 9/7, intercept -1/7: predicts 8/7,
        # error 1/7. x=2: slope 57/42, intercept -1/7: 18/7, error 4/7.
        # x=3: y = x predicts 3, error 1.
        from doe.rsm import compute_cross_validation
        runs, y = _line_runs([0, 1, 2, 4])
        cv = compute_cross_validation(runs, y, ["x"], _X)
        errs = [2 / 3, 1 / 7, 4 / 7, 1.0]
        assert (cv.k, cv.n_observations, cv.model_type) == (4, 4, "linear")
        assert cv.rmse == pytest.approx((sum(e * e for e in errs) / 4) ** 0.5)
        assert cv.mae == pytest.approx(sum(errs) / 4)
        # SS total about 1.75: 8.75.
        assert cv.r_squared_cv == pytest.approx(1 - sum(e * e for e in errs) / 8.75)
        assert [f.fold_index for f in cv.folds] == [0, 1, 2, 3]
        assert sorted(i for f in cv.folds for i in f.held_out_run_ids) == [1, 2, 3, 4]
        for f in cv.folds:
            assert f.actuals == [y[f.held_out_run_ids[0]]]

    def test_folds(self):
        from doe.rsm import compute_cross_validation
        runs, y = _line_runs([0, 1, 2, 4, 3, 5])
        assert compute_cross_validation(runs, y, ["x"], _X).k == 5    # min(n, 5)
        assert compute_cross_validation(runs, y, ["x"], _X, k_folds=2).k == 2
        assert compute_cross_validation(runs[:3], y, ["x"], _X) is None   # n < 4

    @pytest.mark.parametrize("n,loo", [(4, True), (5, True), (7, False)])
    def test_training_folds_too_small(self, n, loo):
        # Two folds, a line (2 parameters): the smaller training set has
        # n - ceil(n/2) runs: 2, 2, 3. Two runs cannot test a 2-parameter
        # fit, so 4 and 5 runs fall back to leave-one-out (n folds).
        from doe.rsm import compute_cross_validation
        runs, y = _line_runs([0, 1, 2, 4, 3, 5, 6][:n])
        cv = compute_cross_validation(runs, y, ["x"], _X, k_folds=2)
        assert not np.isnan(cv.rmse)
        assert (cv.n_observations, cv.model_type) == (n, "linear")
        if loo:
            assert cv.k == n and len(cv.folds) == n
            assert cv.notes == [f"2 folds leave 2 training runs for 2 parameters: "
                                f"used leave-one-out ({n} folds) instead."]
        else:
            assert cv.k == 2 and len(cv.folds) == 2 and cv.notes == []
