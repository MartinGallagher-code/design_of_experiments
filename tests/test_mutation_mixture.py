# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-032: assertions that kill mutmut's surviving mutants in ``doe/mixture.py``.

The Scheffé fit is checked against a two-component example worked by hand:
the linear form ``y = b1 x1 + b2 x2`` on a line ``x1 + x2 = 1`` is a straight
line in ``x2``, so the coefficients, R², the standard errors and t values
come from the simple-regression formulas.  docs/validation.md lists the
mutants left as equivalent.
"""

import math

import pytest
from scipy.stats import t as t_dist

from doe.mixture import (
    ScheffeModel, ScheffeTerm, component_span, fit_scheffe, optimize_on_simplex,
    proportions, scheffe_labels,
)
from doe.models import ExperimentRun, Factor


def _runs(points):
    return [ExperimentRun(i + 1, 1, {"A": str(a), "B": str(b)})
            for i, (a, b) in enumerate(points)]


# x2 = 0, 0, 1, 1, 0.5 with y = 10, 12, 20, 22, 16.  As a line in x2: mean x2
# 0.5, mean y 16, Sxx = 1, Sxy = 10, so slope 10 and y = 11 at x2 = 0:
# b1 = 11 (pure A), b2 = 21 (pure B).  Residuals -1, 1, -1, 1, 0: SSE = 4,
# df 3, MSE 4/3.  SST = 36 + 16 + 16 + 36 = 104.  X'X = [[2.25, .25],
# [.25, 2.25]], det 5, so diag((X'X)^-1) = 0.45 and each SE = sqrt(0.6).
_POINTS = [(1, 0), (1, 0), (0, 1), (0, 1), (0.5, 0.5)]
_Y = [10.0, 12.0, 20.0, 22.0, 16.0]


def _fit(scale=1.0, **kw):
    runs = _runs(_POINTS)
    return fit_scheffe(runs, {r.run_id: y * scale for r, y in zip(runs, _Y)},
                       ["A", "B"], model_form="linear", **kw)


class TestFitScheffe:
    def test_hand_worked_linear_fit(self):
        m = _fit(response_name="yield")
        assert m.response_name == "yield"
        assert [t.label for t in m.terms] == ["A", "B"]
        assert [t.coefficient for t in m.terms] == pytest.approx([11.0, 21.0])
        assert m.residual_ms == pytest.approx(4.0 / 3.0)
        assert m.r_squared == pytest.approx(1.0 - 4.0 / 104.0)
        # adj R^2 = 1 - (SSE/df) / (SST/(n-1)) = 1 - (4/3) / 26.
        assert m.adj_r_squared == pytest.approx(1.0 - (4.0 / 3.0) / 26.0)
        se = math.sqrt(0.6)
        for term, b in zip(m.terms, (11.0, 21.0)):
            assert term.std_error == pytest.approx(se)
            assert term.t_value == pytest.approx(b / se)
            assert term.p_value == pytest.approx(2.0 * t_dist.sf(b / se, 3))

    def test_response_name_defaults_to_empty(self):
        assert _fit().response_name == ""

    def test_small_responses_keep_their_r_squared(self):
        """SST = 0.0104 < 1: R² is still 1 - SSE/SST (kills `sst > 1`)."""
        m = _fit(scale=0.01)
        assert m.r_squared == pytest.approx(1.0 - 4.0 / 104.0)
        assert m.adj_r_squared == pytest.approx(1.0 - (4.0 / 3.0) / 26.0)
        se = math.sqrt(0.6) * 0.01
        assert m.terms[0].std_error == pytest.approx(se)
        assert m.terms[0].t_value == pytest.approx(0.11 / se)

    def test_constant_response_has_r_squared_zero(self):
        """No spread to explain: R² is reported as 0, not 1."""
        runs = _runs(_POINTS)
        m = fit_scheffe(runs, {r.run_id: 5.0 for r in runs}, ["A", "B"], model_form="linear")
        assert m.r_squared == 0.0

    def test_one_error_df_still_has_p_values(self):
        """n = 3, p = 2: df 1 (kills `df_error > 1` for adj R² and p)."""
        runs = _runs([(1, 0), (0, 1), (0.5, 0.5)])
        m = fit_scheffe(runs, {1: 10.0, 2: 20.0, 3: 16.0}, ["A", "B"], model_form="linear")
        # Line through x2 = 0, 1, 0.5 with y 10, 20, 16: mean 46/3, slope 10,
        # residuals -1/3, -1/3, 2/3: SSE = 2/3; SST = 50 + 2/9 ... by formula.
        ys = [10.0, 20.0, 16.0]
        mean = sum(ys) / 3
        sst = sum((y - mean) ** 2 for y in ys)
        sse = 2.0 / 3.0
        assert m.adj_r_squared == pytest.approx(1.0 - (sse / 1) / (sst / 2))
        assert all(t.p_value is not None for t in m.terms)

    def test_saturated_fit(self):
        """n = p: coefficients only, every statistic NaN, the note says why."""
        runs = [ExperimentRun(i + 1, 1, {"A": a, "B": b, "C": c}) for i, (a, b, c) in enumerate(
            [(1, 0, 0), (0, 1, 0), (0, 0, 1), (.5, .5, 0), (.5, 0, .5), (0, .5, .5)])]
        ys = {1: 1.0, 2: 2.0, 3: 3.0, 4: 2.5, 5: 2.0, 6: 2.5}
        m = fit_scheffe(runs, ys, ["A", "B", "C"], response_name="r")
        assert m.response_name == "r"
        assert [t.label for t in m.terms] == ["A", "B", "C", "A*B", "A*C", "B*C"]
        # Pure blends: b_i = y_i; b_ij = 4 (y_ij - (y_i + y_j) / 2).
        assert [t.coefficient for t in m.terms] == pytest.approx([1, 2, 3, 4, 0, 0])
        assert math.isnan(m.r_squared)
        assert math.isnan(m.adj_r_squared)
        assert math.isnan(m.residual_ms)
        assert m.notes == ["Saturated fit (n=6 <= p=6); coefficients reported without t-tests."]

    def test_unknown_form_is_refused_with_its_name(self):
        with pytest.raises(ValueError, match=r"model_form must be 'linear' or 'quadratic', got 'cubic'"):
            fit_scheffe(_runs(_POINTS), {1: 1.0}, ["A", "B"], model_form="cubic")


class TestUnits:
    def test_span_and_proportions_with_a_non_zero_low(self):
        """Levels 10 and 30: span 20; 25 is 3/4 of the way (kills `+ lows`)."""
        fs = [Factor("A", ["10", "30"], type="continuous"),
              Factor("B", ["0", "100"], type="continuous")]
        lows, spans = component_span(fs)
        assert list(lows) == [10.0, 0.0]
        assert list(spans) == [20.0, 100.0]
        assert list(proportions([25.0, 50.0], fs)) == pytest.approx([0.75, 0.5])


def _model(form, names, coefs):
    labels = scheffe_labels(names, form)
    return ScheffeModel("y", form, list(names), 0, len(labels), 0.0, 0.0, 0.0,
                        terms=[ScheffeTerm(lab, c) for lab, c in zip(labels, coefs)])


class TestOptimizeOnSimplex:
    def test_quadratic_in_units_with_a_non_zero_low(self):
        """y = x_A x_B in units, A and B on [1, 3]: the constant and gradient.

        With x = 1 + 2p the proportions give x_A = 1 + 2a, x_B = 3 - 2a; their
        product 3 + 4a - 4a² is largest at a = 1/2: x = (2, 2), y = 4.
        Kills the constant term's sign and half, and the gradient's sign.
        """
        fs = [Factor("A", ["1", "3"], type="continuous"),
              Factor("B", ["1", "3"], type="continuous")]
        opt = optimize_on_simplex(_model("quadratic", ["A", "B"], [0.0, 0.0, 1.0]), fs)
        assert opt.proportions == pytest.approx([0.5, 0.5])
        assert opt.settings == pytest.approx({"A": 2.0, "B": 2.0})
        assert opt.predicted_value == pytest.approx(4.0)

    def test_a_flat_edge_does_not_end_the_search(self):
        """Edge A-B is flat (b_AB = 0); the optimum is on edge A-C.

        y = 4 x_A x_C is largest at A = C = 1/2, y = 1 (kills `continue` ->
        `break` on a singular face).
        """
        fs = [Factor(n, ["0", "1"], type="continuous") for n in "ABC"]
        opt = optimize_on_simplex(
            _model("quadratic", ["A", "B", "C"], [0, 0, 0, 0, 4, 0]), fs)
        assert opt.proportions == pytest.approx([0.5, 0.0, 0.5])
        assert opt.predicted_value == pytest.approx(1.0)

    def test_ties_go_to_the_first_face(self):
        """A and B pure both give 10: the first vertex is kept (kills `>=`)."""
        fs = [Factor(n, ["0", "1"], type="continuous") for n in "ABC"]
        opt = optimize_on_simplex(_model("linear", ["A", "B", "C"], [10, 10, 0]), fs)
        assert opt.proportions == [1.0, 0.0, 0.0]
        assert opt.predicted_value == 10.0
