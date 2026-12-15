# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Differential tests: doehelper's statistics against independent ones (DOE-031).

hypothesis generates designs (``tests/strategies.py``) and responses; each
test computes the same quantity a second way, with statsmodels, numpy or
scipy, from the runs' raw factor values rather than doehelper's coding, and
the two must agree.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
from itertools import combinations

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm
import statsmodels.formula.api as smf
from hypothesis import assume, given, strategies as st
from scipy import stats
from statsmodels.stats.anova import anova_lm
from statsmodels.stats.power import FTestAnovaPower

from doe.analysis import _compute_anova, _compute_split_plot_anova, analyze
from doe.levels import format_level
from doe.models import DesignMatrix, ExperimentRun, Factor
from doe.power import mde_for_factor, power_for_factor
from doe.rsm import fit_rsm, compute_model_adequacy
from doe.mixture import fit_scheffe
from tests.strategies import Case, cases, make_cfg, quiet_generate, responses_values

# Some models here are rank-deficient on purpose (aliased columns).
pytestmark = pytest.mark.filterwarnings(
    "ignore::statsmodels.tools.sm_exceptions.SingularMatrixWarning")

TOL = dict(rel=1e-7, abs=1e-6)


# ---------------------------------------------------------------------------
# Independent model columns, from the raw values
# ---------------------------------------------------------------------------

def _is_numeric(case: Case, name: str) -> bool:
    factor = next(f for f in case.cfg.factors if f.name == name)
    return factor.type != "categorical"


def _anova_terms(case: Case) -> list[tuple[str, np.ndarray]]:
    """The terms doehelper's ANOVA documents (Block, main effects, the
    two-factor interactions of single-column factors, squares of factors
    run at three or more levels), built from the raw settings: natural
    units for numeric factors (less their mean, which changes no term's
    span but keeps the squares well conditioned), 0/1 dummies for
    categorical ones."""
    runs = case.runs
    n = len(runs)
    terms: list[tuple[str, np.ndarray]] = []
    blocks = sorted({r.block_id for r in runs})
    if len(blocks) > 1:
        terms.append(("Block", np.column_stack(
            [[float(r.block_id == b) for r in runs] for b in blocks[1:]])))
    single: dict[str, np.ndarray] = {}
    squares: list[tuple[str, np.ndarray]] = []
    for f in case.cfg.factors:
        raw = [r.factor_values[f.name] for r in runs]
        levels = sorted(set(raw))
        if len(levels) < 2:
            terms.append((f.name, np.zeros((n, 0))))
            continue
        if _is_numeric(case, f.name):
            x = np.array([float(v) for v in raw])
            x = x - x.mean()
            terms.append((f.name, x[:, None]))
            single[f.name] = x
            if len(levels) >= 3:
                squares.append((f"{f.name}^2", (x ** 2)[:, None]))
        else:
            dummies = np.column_stack([[float(v == lv) for v in raw] for lv in levels[1:]])
            terms.append((f.name, dummies))
            if len(levels) == 2:
                single[f.name] = dummies[:, 0]
    for a, b in combinations(single, 2):
        terms.append((f"{a}*{b}", (single[a] * single[b])[:, None]))
    terms.extend(squares)
    return terms


def _rank(X: np.ndarray) -> int:
    s = np.linalg.svd(X, compute_uv=False)
    return int(np.sum(s > 1e-9 * s[0] * len(X)))


def _rss(X: np.ndarray, y: np.ndarray) -> float:
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    r = y - X @ beta
    return float(r @ r)


def _sequential_ss(terms: list[tuple[str, np.ndarray]], y: np.ndarray
                   ) -> tuple[list[tuple[str, int, float]], np.ndarray]:
    """Type I sums of squares by refitting with numpy's lstsq, term by term:
    each term's SS is the drop in residual SS, its df the rise in rank."""
    X = np.ones((len(y), 1))
    rank, rss = 1, _rss(X, y)
    out = []
    for name, cols in terms:
        X_new = np.hstack([X, cols])
        rank_new = _rank(X_new)
        rss_new = _rss(X_new, y) if rank_new > rank else rss
        out.append((name, rank_new - rank, rss - rss_new))
        X, rank, rss = X_new, rank_new, rss_new
    return out, X


def _pure_error(case: Case, y: np.ndarray) -> tuple[float, int]:
    """Pure error by pandas: the scatter of runs at the same settings (and
    the same block, when there is more than one) about their own mean."""
    keys = [r.factor_values[f.name] for r in case.runs for f in case.cfg.factors]
    k = len(case.cfg.factors)
    df = pd.DataFrame([keys[i * k:(i + 1) * k] for i in range(len(case.runs))])
    if len({r.block_id for r in case.runs}) > 1:
        df["block"] = [r.block_id for r in case.runs]
    df["y"] = y
    group_cols = [c for c in df.columns if c != "y"]
    g = df.groupby(group_cols)["y"]
    ss = float(((df["y"] - g.transform("mean")) ** 2).sum())
    dof = int((g.transform("count") > 0).sum() - g.ngroups)
    return ss, dof


def _y(case: Case) -> np.ndarray:
    return np.array([case.responses[r.run_id] for r in case.runs])


# ---------------------------------------------------------------------------
# ANOVA
# ---------------------------------------------------------------------------

@given(cases())
def test_anova_matches_independent_sequential_fit(case: Case) -> None:
    """Every ANOVA row's df and SS, the aliased terms, the residual (or
    pure error and lack of fit) and the total agree with a sequential
    least-squares fit done with numpy and a pure error done with pandas."""
    names = [f.name for f in case.cfg.factors]
    assume(len(case.runs) > len(names))
    y = _y(case)
    table = _compute_anova(case.runs, case.responses, names, case.cfg.factors)

    expected, X = _sequential_ss(_anova_terms(case), y)
    got = {row.source: row for row in table.rows}
    for name, dof, ss in expected:
        if dof == 0:
            assert name in table.aliased_terms
            continue
        assert got[name].df == dof, name
        assert got[name].ss == pytest.approx(ss, **TOL), name
    assert len(table.rows) == sum(1 for _, d, _ in expected if d > 0)

    sst = float(np.sum((y - y.mean()) ** 2))
    assert table.total_row.ss == pytest.approx(sst, **TOL)
    assert table.total_row.df == len(y) - 1
    rss = _rss(X, y)
    df_resid = len(y) - _rank(X)
    pe_ss, pe_df = _pure_error(case, y)
    if pe_df > 0:
        assert table.error_method == "replicates"
        assert table.pure_error_row.df == pe_df
        assert table.pure_error_row.ss == pytest.approx(pe_ss, **TOL)
        if df_resid > pe_df:
            lof = table.lack_of_fit_row
            assert lof.df == df_resid - pe_df
            assert lof.ss == pytest.approx(rss - pe_ss, **TOL)
            if pe_ss > 1e-9 * sst:
                f = (lof.ss / lof.df) / (pe_ss / pe_df)
                assert lof.f_value == pytest.approx(f, rel=1e-6)
                assert lof.p_value == pytest.approx(
                    stats.f.sf(f, lof.df, pe_df), rel=1e-6, abs=1e-9)
        else:
            assert table.lack_of_fit_row is None
    elif df_resid > 0:
        assert table.error_method == "pooled"
        assert table.error_row.df == df_resid
        assert table.error_row.ss == pytest.approx(rss, **TOL)
    else:
        assert table.error_method == "lenth"


@given(cases())
def test_anova_matches_statsmodels_anova_lm(case: Case) -> None:
    """Where the model has full rank, statsmodels' Type I ``anova_lm`` on a
    formula over the raw columns gives the same rows, residual and F tests."""
    names = [f.name for f in case.cfg.factors]
    terms = [(t, c) for t, c in _anova_terms(case) if c.shape[1] > 0]
    X = np.hstack([np.ones((len(case.runs), 1))] + [c for _, c in terms])
    assume(_rank(X) == X.shape[1] < len(case.runs))
    y = _y(case)
    data = {"y": y}
    formula_terms = []
    for i, (name, cols) in enumerate(terms):
        parts = []
        for j in range(cols.shape[1]):
            data[f"t{i}_{j}"] = cols[:, j]
            parts.append(f"t{i}_{j}")
        formula_terms.append((name, parts))
    # A term of several columns is one row: put its columns in one matrix.
    df = pd.DataFrame(data)
    rhs = " + ".join(
        p[0] if len(p) == 1 else "np.column_stack([" + ", ".join(p) + "])"
        for _, p in formula_terms)
    fit = smf.ols(f"y ~ {rhs}", data=df).fit()
    table_sm = anova_lm(fit, typ=1)
    table = _compute_anova(case.runs, case.responses, names, case.cfg.factors)
    for row, (name, _) in zip(table.rows, formula_terms):
        assert row.source == name
    sm_rows = table_sm.iloc[:-1]
    for row, (_, sm_row) in zip(table.rows, sm_rows.iterrows()):
        assert row.df == int(sm_row["df"])
        assert row.ss == pytest.approx(float(sm_row["sum_sq"]), **TOL)
    if table.error_method == "pooled":
        assert table.error_row.ss == pytest.approx(fit.ssr, **TOL)
        assert table.error_row.df == int(fit.df_resid)
        if fit.ssr > 1e-9 * fit.centered_tss:
            for row, (_, sm_row) in zip(table.rows, sm_rows.iterrows()):
                assert row.f_value == pytest.approx(float(sm_row["F"]), rel=1e-6)
                assert row.p_value == pytest.approx(float(sm_row["PR(>F)"]), rel=1e-6, abs=1e-12)


@given(cases())
def test_anova_sums_of_squares_add_to_total(case: Case) -> None:
    """The model rows plus the residual are the total, for any design: with
    replicates the residual is lack of fit plus pure error."""
    names = [f.name for f in case.cfg.factors]
    assume(len(case.runs) > len(names))
    table = _compute_anova(case.runs, case.responses, names, case.cfg.factors)
    model_ss = sum(r.ss for r in table.rows)
    model_df = sum(r.df for r in table.rows)
    resid_ss = table.error_row.ss
    resid_df = table.error_row.df
    if table.lack_of_fit_row is not None:
        resid_ss += table.lack_of_fit_row.ss
        resid_df += table.lack_of_fit_row.df
    if table.error_method == "lenth":
        resid_df = table.total_row.df - model_df
    assert model_ss + resid_ss == pytest.approx(table.total_row.ss, rel=1e-7, abs=1e-6)
    assert model_df + resid_df == table.total_row.df


# ---------------------------------------------------------------------------
# Response-surface fit
# ---------------------------------------------------------------------------

def _rsm_matrix(case: Case, model_type: str) -> np.ndarray:
    """The response-surface model in raw units: intercept, factors (dummies
    for categorical ones), and for a quadratic the products of every two
    factors' columns and the squares of the numeric factors; then block
    dummies."""
    runs = case.runs
    n = len(runs)
    groups: list[np.ndarray] = []
    numeric: list[np.ndarray] = []
    for f in case.cfg.factors:
        raw = [r.factor_values[f.name] for r in runs]
        if _is_numeric(case, f.name):
            x = np.array([float(v) for v in raw])[:, None]
            x = x - x.mean()
            numeric.append(x)
        else:
            levels = sorted(set(f.levels))
            x = np.column_stack([[float(v == lv) for v in raw] for lv in levels[1:]])
        groups.append(x)
    cols = [np.ones((n, 1))] + groups
    if model_type == "quadratic":
        for a, b in combinations(groups, 2):
            cols.append(np.column_stack([a[:, i] * b[:, j] for i in range(a.shape[1])
                                         for j in range(b.shape[1])]))
        cols.extend(x ** 2 for x in numeric)
    blocks = sorted({r.block_id for r in runs})
    if len(blocks) > 1:
        cols.append(np.column_stack([[float(r.block_id == b) for r in runs] for b in blocks[1:]]))
    return np.hstack(cols)


@given(cases(), st.sampled_from(["linear", "quadratic"]))
def test_fit_rsm_matches_statsmodels_ols(case: Case, model_type: str) -> None:
    """Fitted values, residuals, R², adjusted R², leverages and PRESS from
    ``fit_rsm`` agree with statsmodels OLS on the same model in raw units,
    whenever that model has full rank."""
    names = [f.name for f in case.cfg.factors]
    X = _rsm_matrix(case, model_type)
    assume(_rank(X) == X.shape[1] < len(case.runs))
    y = _y(case)
    assume(np.ptp(y) > 1e-6)
    model = fit_rsm(case.runs, case.responses, names, case.cfg.factors, model_type=model_type)
    assume(not model.pooled_squares)
    ols = sm.OLS(y, X).fit()
    assert model.diagnostics is not None
    np.testing.assert_allclose(model.diagnostics.fitted_values, ols.fittedvalues,
                               rtol=1e-7, atol=1e-6)
    np.testing.assert_allclose(model.diagnostics.residuals, ols.resid, rtol=1e-7, atol=1e-6)
    n, p = X.shape
    assert model.adj_r_squared == pytest.approx(
        1 - (ols.ssr / (n - p)) / (ols.centered_tss / (n - 1)), rel=1e-7, abs=1e-9)
    infl = ols.get_influence()
    h = infl.hat_matrix_diag
    np.testing.assert_allclose(model.diagnostics.hat_matrix_diag, h, rtol=1e-7, atol=1e-9)
    if np.all(h < 1 - 1e-6):
        press = float(np.sum((ols.resid / (1 - h)) ** 2))
        assert model.diagnostics.press == pytest.approx(press, rel=1e-6)
    adequacy = compute_model_adequacy(model)
    if adequacy is not None:
        assert adequacy.n_parameters == X.shape[1]


@given(cases(), st.sampled_from(["linear", "quadratic"]))
def test_fit_rsm_matches_numpy_lstsq_always(case: Case, model_type: str) -> None:
    """Rank-deficient or not, the fitted values are the projection of y on
    the model's columns (numpy's lstsq), and R² is 1 - RSS/SST."""
    names = [f.name for f in case.cfg.factors]
    X = _rsm_matrix(case, model_type)
    y = _y(case)
    assume(np.ptp(y) > 1e-6)
    model = fit_rsm(case.runs, case.responses, names, case.cfg.factors, model_type=model_type)
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    fitted = X @ beta
    np.testing.assert_allclose(model.diagnostics.fitted_values, fitted, rtol=1e-6, atol=1e-5)
    sst = float(np.sum((y - y.mean()) ** 2))
    rss = float(np.sum((y - fitted) ** 2))
    assert model.r_squared == pytest.approx(1 - rss / sst, rel=1e-6, abs=1e-8)
    rank = _rank(X)
    n = len(y)
    if n - rank > 0:
        expected = 1 - (rss / (n - rank)) / (sst / (n - 1))
        assert model.adj_r_squared == pytest.approx(expected, rel=1e-6, abs=1e-8)
    adequacy = compute_model_adequacy(model)
    if n > rank:
        assert adequacy is not None
        assert adequacy.n_parameters == rank


# ---------------------------------------------------------------------------
# Mixture (Scheffé) fit
# ---------------------------------------------------------------------------

@given(
    st.sampled_from(["mixture_simplex_lattice", "mixture_simplex_centroid"]),
    st.integers(3, 4),
    st.sampled_from(["linear", "quadratic"]),
    st.data(),
)
def test_scheffe_matches_statsmodels(operation: str, q: int, form: str, data: st.DataObject) -> None:
    """The Scheffé fit (no intercept) agrees with statsmodels OLS on the
    same columns. R² is the centred one (the components add to 1, so the
    model holds a constant). That is doehelper's convention, always:
    statsmodels centres only when it detects the constant in the columns,
    and the simplex centroid's thirds, written 0.333333, add to 0.999999,
    so there it reports the uncentred R² (1 - SSR / sum of y²). The test
    checks the convention, ``1 - SSR / centred TSS``."""
    names = list("ABCD"[:q])
    factors = [Factor(name=n, levels=["0", "1"], type="continuous") for n in names]
    cfg = make_cfg(factors, operation)
    matrix = quiet_generate(cfg)
    runs = list(matrix.runs)
    # Replicate every run once so the quadratic form has residual df.
    next_id = len(runs) + 1
    for r in list(runs):
        runs.append(ExperimentRun(run_id=next_id, block_id=1, factor_values=dict(r.factor_values)))
        next_id += 1
    ys = data.draw(st.lists(responses_values, min_size=len(runs), max_size=len(runs)))
    y = np.array(ys)
    assume(np.ptp(y) > 1e-6)
    responses = {r.run_id: v for r, v in zip(runs, ys)}
    model = fit_scheffe(runs, responses, names, model_form=form)
    assert model is not None
    x = np.array([[float(r.factor_values[n]) for n in names] for r in runs])
    cols = [x[:, i] for i in range(q)]
    if form == "quadratic":
        cols += [x[:, i] * x[:, j] for i, j in combinations(range(q), 2)]
    X = np.column_stack(cols)
    ols = sm.OLS(y, X).fit()
    np.testing.assert_allclose([t.coefficient for t in model.terms], ols.params,
                               rtol=1e-6, atol=1e-6)
    np.testing.assert_allclose([t.std_error for t in model.terms], ols.bse, rtol=1e-6, atol=1e-6)
    assert model.residual_ms == pytest.approx(ols.mse_resid, rel=1e-7, abs=1e-9)
    assert model.r_squared == pytest.approx(1 - ols.ssr / ols.centered_tss, rel=1e-7, abs=1e-9)
    n, p = X.shape
    assert model.adj_r_squared == pytest.approx(
        1 - (ols.ssr / (n - p)) / (ols.centered_tss / (n - 1)), rel=1e-7, abs=1e-9)
    if ols.ssr > 1e-9 * ols.centered_tss:
        np.testing.assert_allclose([t.p_value for t in model.terms], ols.pvalues,
                                   rtol=1e-5, atol=1e-10)


# ---------------------------------------------------------------------------
# Power
# ---------------------------------------------------------------------------

@given(
    st.integers(2, 5),        # levels
    st.integers(2, 8),        # runs per level
    st.floats(0.1, 5.0),      # delta / sigma
    st.sampled_from([0.01, 0.05, 0.1]),
)
def test_power_matches_statsmodels_anova_power(k: int, r: int, d: float, alpha: float) -> None:
    """``power_for_factor`` with the one-way error df (n - k) is statsmodels'
    ``FTestAnovaPower``: its effect size f has f² n = the non-centrality,
    here r δ² / (2σ²), so f² = δ² / (2kσ²)."""
    n = k * r
    ours = power_for_factor(n, k, n - k, delta=d, sigma=1.0, alpha=alpha)
    f = d / np.sqrt(2.0 * k)
    theirs = FTestAnovaPower().power(effect_size=f, nobs=n, alpha=alpha, k_groups=k)
    # statsmodels 0.14 (the last release for Python 3.9) evaluates the
    # noncentral F with scipy.special.ncfdtr, which with scipy 1.13 is off
    # in the fourth or fifth digit for small powers: k = r = 2, δ = σ,
    # α = 0.01 gives 0.0198025 against 0.0198017 from the Poisson mixture
    # of beta tails, which doehelper matches to 1e-6 (the test below).
    assert ours == pytest.approx(theirs, rel=1e-3, abs=1e-9)


@given(st.integers(2, 5), st.integers(2, 8), st.integers(1, 30), st.floats(0.1, 4.0),
       st.sampled_from([0.01, 0.05, 0.1]))
def test_power_matches_poisson_mixture(k: int, r: int, df_error: int, d: float,
                                       alpha: float) -> None:
    """The noncentral F's tail written out: a Poisson(λ/2) mixture of
    central tails, each a regularised incomplete beta function."""
    from scipy import special
    ours = power_for_factor(k * r, k, df_error, delta=d, sigma=1.0, alpha=alpha)
    d1, d2 = k - 1, df_error
    crit = stats.f.isf(alpha, d1, d2)
    x = d1 * crit / (d1 * crit + d2)
    half_nc = r * d ** 2 / 4.0
    js = np.arange(0, 400)
    cdf = float(np.sum(stats.poisson.pmf(js, half_nc) * special.betainc(d1 / 2 + js, d2 / 2, x)))
    assert ours == pytest.approx(1.0 - cdf, rel=1e-6, abs=1e-9)


@given(st.integers(2, 4), st.integers(2, 8), st.integers(1, 30), st.floats(0.2, 4.0),
       st.sampled_from([0.01, 0.05]))
def test_power_matches_scipy_noncentral_f(k: int, r: int, df_error: int, d: float,
                                          alpha: float) -> None:
    """With any error df, the power is the noncentral F's tail beyond the
    central F's critical value, with non-centrality r δ²/(2σ²)."""
    sigma = 1.7
    ours = power_for_factor(k * r, k, df_error, delta=d * sigma, sigma=sigma, alpha=alpha)
    crit = stats.f.isf(alpha, k - 1, df_error)
    theirs = stats.ncf.sf(crit, k - 1, df_error, r * d ** 2 / 2.0)
    assert ours == pytest.approx(theirs, rel=1e-6, abs=1e-9)


@given(st.integers(2, 4), st.integers(2, 6), st.integers(2, 20), st.sampled_from([0.5, 0.8, 0.9]))
def test_mde_inverts_power(k: int, r: int, df_error: int, target: float) -> None:
    """The minimum detectable effect is where the power reaches the target,
    as statsmodels' ``solve_power`` finds it for the one-way df."""
    sigma = 2.0
    mde = mde_for_factor(k * r, k, df_error, sigma, target_power=target)
    assert power_for_factor(k * r, k, df_error, mde, sigma) == pytest.approx(target, abs=1e-5)
    anova_power = FTestAnovaPower()
    # statsmodels brackets the effect size f in (0, 1).
    if df_error == k * r - k and anova_power.power(1.0, k * r, 0.05, k) > target:
        f = anova_power.solve_power(effect_size=None, nobs=k * r, alpha=0.05,
                                    power=target, k_groups=k)
        assert mde == pytest.approx(f * np.sqrt(2.0 * k) * sigma, rel=1e-4)


# ---------------------------------------------------------------------------
# Split-plot ANOVA
# ---------------------------------------------------------------------------

@st.composite
def split_plot_cases(draw: st.DrawFn) -> Case:
    """A split-plot design (one hard-to-change factor, one or two subplot
    factors, whole plots replicated, one or two blocks), some runs
    missing, random responses."""
    n_sub = draw(st.integers(1, 2))
    wp = Factor(name="W", levels=["1", "2", "3"][:draw(st.integers(2, 3))],
                type="continuous", role="whole_plot")
    subs = [Factor(name=n, levels=["lo", "hi"]) for n in "ST"[:n_sub]]
    cfg = make_cfg([wp] + subs, "split_plot", block_count=draw(st.integers(1, 2)))
    cfg.whole_plot_replicates = draw(st.integers(2, 3))
    matrix = quiet_generate(cfg, seed=draw(st.integers(0, 2**16)))
    runs = list(matrix.runs)
    n_drop = draw(st.integers(0, 2))
    drop = set(draw(st.lists(st.sampled_from([r.run_id for r in runs]),
                             min_size=n_drop, max_size=n_drop, unique=True)))
    runs = [r for r in runs if r.run_id not in drop]
    values = draw(st.lists(responses_values, min_size=len(runs), max_size=len(runs)))
    return Case(cfg=cfg, matrix=matrix, runs=runs,
                responses={r.run_id: v for r, v in zip(runs, values)})


def _dummies(values: list[str]) -> np.ndarray:
    levels = sorted(set(values))
    return np.column_stack([[float(v == lv) for v in values] for lv in levels[1:]]) \
        if len(levels) > 1 else np.zeros((len(values), 0))


def _products(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    cols = [a[:, i] * b[:, j] for i in range(a.shape[1]) for j in range(b.shape[1])]
    return np.column_stack(cols) if cols else np.zeros((len(a), 0))


@given(split_plot_cases())
def test_split_plot_anova_matches_sequential_fit(case: Case) -> None:
    """The split-plot ANOVA is the Type I (sequential) ANOVA of
    ``Block + W + plot + subplot mains + W×subplot + subplot×subplot``: the
    blocks, the whole-plot factor, then the whole plots within them
    (Whole-Plot Error),
    then the subplot stratum's terms after the whole plots, and the residual
    (Subplot Error), as numpy's lstsq refits give them, missing runs or
    not."""
    names = [f.name for f in case.cfg.factors]
    subs = names[1:]
    y = _y(case)
    cols = {n: _dummies([r.factor_values[n] for r in case.runs]) for n in names}
    plots = _dummies([f"{r.block_id}-{r.whole_plot_id}" for r in case.runs])
    blocks = _dummies([str(r.block_id) for r in case.runs])
    terms = [("Block", blocks), ("W (whole-plot)", cols["W"]), ("Whole-Plot Error", plots)]
    terms += [(s, cols[s]) for s in subs]
    terms += [(f"W*{s}", _products(cols["W"], cols[s])) for s in subs]
    terms += [(f"{a}*{b}", _products(cols[a], cols[b])) for a, b in combinations(subs, 2)]
    expected, X = _sequential_ss(terms, y)
    df_resid = len(y) - _rank(X)
    assume(df_resid > 0)
    table = _compute_split_plot_anova(case.runs, case.responses, names, case.cfg.factors)
    rows = {r.source: r for r in table.rows}
    for name, dof, ss in expected:
        if dof == 0 and name not in rows:
            continue
        assert rows[name].df == dof, name
        assert rows[name].ss == pytest.approx(ss, **TOL), name
    assert table.error_row.ss == pytest.approx(_rss(X, y), **TOL)
    assert table.error_row.df == df_resid
    # The strata add up to the total.
    assert sum(r.ss for r in table.rows) + table.error_row.ss == pytest.approx(
        table.total_row.ss, **TOL)


# ---------------------------------------------------------------------------
# End to end: doe analyze's report
# ---------------------------------------------------------------------------

@given(cases(min_spare=3))
def test_analyze_report_matches_statsmodels(case: Case) -> None:
    """``analyze`` on result files: its ANOVA total, its Model Adequacy
    (R², adjusted R², parameters, on the model it chose) and its achieved
    power agree with statsmodels and scipy computed from the same runs."""
    names = [f.name for f in case.cfg.factors]
    matrix = DesignMatrix(runs=case.runs, factor_names=names, operation=case.cfg.operation)
    y = _y(case)
    assume(np.ptp(y) > 1e-6)
    with tempfile.TemporaryDirectory() as tmp:
        for r in case.runs:
            with open(os.path.join(tmp, f"run_{r.run_id}.json"), "w") as fh:
                json.dump({"y": case.responses[r.run_id]}, fh)
        with contextlib.redirect_stdout(io.StringIO()):
            report = analyze(matrix, case.cfg, results_dir=tmp, no_plots=True)
    result = report.results_by_response["y"]
    sst = float(np.sum((y - y.mean()) ** 2))
    if result.anova_table is not None:
        assert result.anova_table.total_row.ss == pytest.approx(sst, **TOL)
    adequacy = result.model_adequacy
    if adequacy is not None:
        X = _rsm_matrix(case, adequacy.model_type)
        beta = np.linalg.lstsq(X, y, rcond=None)[0]
        rss = float(np.sum((y - X @ beta) ** 2))
        rank = _rank(X)
        n = len(y)
        assert adequacy.n_parameters == rank
        assert adequacy.r_squared == pytest.approx(1 - rss / sst, rel=1e-6, abs=1e-8)
        assert adequacy.adj_r_squared == pytest.approx(
            1 - (rss / (n - rank)) / (sst / (n - 1)), rel=1e-6, abs=1e-8)
        if rank == X.shape[1]:
            ols = sm.OLS(y, X).fit()
            assert adequacy.adj_r_squared == pytest.approx(ols.rsquared_adj, rel=1e-6, abs=1e-8)
    power = result.achieved_power
    if power is not None and power.residual_ms > 0:
        sigma = float(np.sqrt(power.residual_ms))
        # The convention (DOE-029): centre runs, those with every numeric
        # factor whose middle is not one of its levels at that middle (as
        # doehelper writes a computed setting), add to the error, not to a
        # factor's levels, so they are left out of the level counts.
        centres = {}
        for f in case.cfg.factors:
            if _is_numeric(case, f.name):
                lo, hi = min(map(float, f.levels)), max(map(float, f.levels))
                mid = format_level(f, (lo + hi) / 2)
                if float(mid) not in [float(v) for v in f.levels]:
                    centres[f.name] = float(mid)
        factorial = [r for r in case.runs if not centres or any(
            float(r.factor_values[n]) != c for n, c in centres.items())]
        for entry in power.per_factor:
            values = [r.factor_values[entry.factor_name] for r in factorial]
            counts = [values.count(v) for v in sorted(set(values))]
            assert len(counts) == entry.n_levels
            k, r = entry.n_levels, min(counts)
            crit = stats.f.isf(power.alpha, k - 1, power.df_error)
            expected = stats.ncf.sf(crit, k - 1, power.df_error,
                                    r * power.delta ** 2 / (2 * sigma ** 2))
            assert entry.power_at_delta == pytest.approx(expected, rel=1e-6, abs=1e-9)
