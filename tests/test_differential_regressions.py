# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Regression tests for the faults the differential tests found (DOE-031).

1. ``fit_rsm``'s adjusted R² and Model Adequacy's parameter count used the
   number of model columns, not the number the runs estimate: aliased
   two-factor interactions of a Resolution IV fraction, and the squared
   terms a two-level design with centre points pools into one curvature
   term, were each counted as a parameter.
2. The split-plot ANOVA's subplot terms were sums of squares of level
   means about the grand mean, which are right only when every whole plot
   holds every subplot combination; with a run missing, the rows no longer
   added up to the total and Subplot Error was clamped at zero.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm
import statsmodels.formula.api as smf
from statsmodels.stats.anova import anova_lm

from doe.analysis import _compute_model_adequacy_and_stationary, _compute_split_plot_anova
from doe.models import ExperimentRun, Factor
from doe.rsm import compute_model_adequacy, fit_rsm

# Some models here are rank-deficient on purpose (aliased columns).
pytestmark = pytest.mark.filterwarnings(
    "ignore::statsmodels.tools.sm_exceptions.SingularMatrixWarning")



def _runs(rows: list[tuple[float, ...]], names: str) -> list[ExperimentRun]:
    return [ExperimentRun(run_id=i + 1, block_id=1,
                          factor_values={n: f"{v:g}" for n, v in zip(names, row)})
            for i, row in enumerate(rows)]


Y12 = [3.1, 4.7, 2.2, 5.9, 4.4, 1.8, 6.3, 3.5, 4.0, 4.6, 3.8, 4.2]


def test_centre_points_curvature_is_one_parameter() -> None:
    """2^3 with four centre points, quadratic: the runs estimate the
    intercept, three main effects, three interactions and one curvature
    term, 8 parameters (statsmodels' rank), not the 10 coefficients, so
    MSE has 12 - 8 = 4 df."""
    corners = [(a, b, c) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)]
    runs = _runs(corners + [(0, 0, 0)] * 4, "ABC")
    factors = [Factor(name=n, levels=["-1", "1"], type="continuous") for n in "ABC"]
    responses = {r.run_id: y for r, y in zip(runs, Y12)}
    adequacy, _ = _compute_model_adequacy_and_stationary(runs, responses, list("ABC"), factors)
    assert adequacy is not None
    assert adequacy.model_type == "quadratic"
    assert adequacy.n_parameters == 8
    X = np.array([[1, a, b, c, a * b, a * c, b * c, a * a + b * b + c * c]
                  for a, b, c in corners + [(0, 0, 0)] * 4], dtype=float)
    ols = sm.OLS(np.array(Y12), X).fit()
    assert adequacy.adj_r_squared == pytest.approx(ols.rsquared_adj)
    assert adequacy.leverage_threshold == pytest.approx(2 * 8 / 12)


def test_aliased_interactions_are_not_parameters() -> None:
    """2^(4-1), I = ABCD, with four centre points, quadratic: AB = CD,
    AC = BD and AD = BC, so the six interaction columns estimate three
    parameters. The adjusted R² is statsmodels' (which uses the rank) and
    Model Adequacy reports 9 parameters; before, the eleven predictor
    columns left no df and the adjusted R² was just R²."""
    half = [(a, b, c, a * b * c) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)]
    rows = half + [(0, 0, 0, 0)] * 4
    runs = _runs(rows, "ABCD")
    factors = [Factor(name=n, levels=["-1", "1"], type="continuous") for n in "ABCD"]
    responses = {r.run_id: y for r, y in zip(runs, Y12)}
    model = fit_rsm(runs, responses, list("ABCD"), factors, model_type="quadratic")
    X = np.array([[1, a, b, c, d, a * b, a * c, a * d, b * c, b * d, c * d,
                   a * a + b * b + c * c + d * d] for a, b, c, d in rows], dtype=float)
    ols = sm.OLS(np.array(Y12), X).fit()
    assert ols.df_model == 8
    assert model.r_squared == pytest.approx(ols.rsquared)
    assert model.adj_r_squared == pytest.approx(ols.rsquared_adj)
    assert model.adj_r_squared < model.r_squared
    adequacy = compute_model_adequacy(model)
    assert adequacy is not None
    assert adequacy.n_parameters == 9


def test_split_plot_with_a_missing_run_adds_up() -> None:
    """A split plot (W hard to change, two whole plots per level, S within)
    with one run missing: the subplot SS is S's extra SS after the whole
    plots (statsmodels' Type I ANOVA of ``C(plot) + C(S)``), and the rows
    plus Subplot Error add up to the total."""
    rows = []
    plot = 0
    for w in ("1", "2"):
        for _ in range(2):
            plot += 1
            for s in ("lo", "hi"):
                rows.append((w, s, plot))
    runs = [ExperimentRun(run_id=i + 1, block_id=1, whole_plot_id=p,
                          factor_values={"W": w, "S": s})
            for i, (w, s, p) in enumerate(rows)]
    y = [5.0, 7.5, 4.2, 6.1, 8.3, 9.9, 7.7, 10.4]
    del runs[3], y[3]  # plot 2's "hi" run is missing
    responses = {r.run_id: v for r, v in zip(runs, y)}
    factors = [Factor(name="W", levels=["1", "2"], type="continuous", role="whole_plot"),
               Factor(name="S", levels=["lo", "hi"])]
    table = _compute_split_plot_anova(runs, responses, ["W", "S"], factors)
    got = {r.source: r for r in table.rows}

    df = pd.DataFrame({"y": y, "S": [r.factor_values["S"] for r in runs],
                       "W": [r.factor_values["W"] for r in runs],
                       "plot": [str(r.whole_plot_id) for r in runs]})
    sm_table = anova_lm(smf.ols("y ~ C(plot) + C(S)", data=df).fit(), typ=1)
    assert got["S"].ss == pytest.approx(float(sm_table.loc["C(S)", "sum_sq"]))
    full = smf.ols("y ~ C(plot) + C(S) + C(W):C(S)", data=df).fit()
    assert table.error_row.ss == pytest.approx(full.ssr, abs=1e-9)
    assert table.error_row.df == int(round(full.df_resid))
    total = sum(r.ss for r in table.rows) + table.error_row.ss
    assert total == pytest.approx(table.total_row.ss)
