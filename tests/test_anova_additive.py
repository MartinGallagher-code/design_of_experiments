# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-011: the ANOVA is a sequential least-squares decomposition.

Its sums of squares add up to the total for any design, lack of fit is
tested honestly against pure error, a saturated design is judged by Lenth's
method on its effects, and the main-effects Std Error is each effect's own
standard error.
"""

import json
import math
import os
import random
import sys
from itertools import product

import pytest

from doe.analysis import (
    _compute_anova, _compute_main_effects, analyze, lenth_analysis,
)
from doe.cli import _print_report
from doe.design import generate_design
from doe.models import (
    AnalysisReport, AnovaRow, AnovaTable, DesignMatrix, DOEConfig, EffectResult,
    ExperimentRun, Factor, LenthAnalysis, LenthEffect, ResponseAnalysis,
    ResponseVar, RunnerConfig,
)
from doe.report import _build_results, _lenth_html


def _cfg(factors, operation="full_factorial"):
    return DOEConfig(
        factors=factors, fixed_factors={}, responses=[ResponseVar(name="y")],
        block_count=1, test_script="", operation=operation,
        processed_directory="", out_directory="", runner=RunnerConfig(),
    )


def _continuous(k):
    return [Factor(name=n, levels=["10", "20"], type="continuous") for n in "ABCDEFG"[:k]]


def _coded(run, factors):
    return [(float(run.factor_values[f.name]) - 15.0) / 5.0 for f in factors]


def _run(run_id, block_id=1, **values):
    return ExperimentRun(run_id=run_id, block_id=block_id,
                         factor_values={k: str(v) for k, v in values.items()})


def _parts_sum(table):
    """SS of every printed component that should add up to the Total."""
    s = sum(r.ss for r in table.rows)
    if table.error_method == "replicates":
        s += table.pure_error_row.ss
        if table.lack_of_fit_row:
            s += table.lack_of_fit_row.ss
    else:
        s += table.error_row.ss
    return s


def _df_sum(table):
    d = sum(r.df for r in table.rows)
    if table.error_method == "replicates":
        d += table.pure_error_row.df
        if table.lack_of_fit_row:
            d += table.lack_of_fit_row.df
    else:
        d += table.error_row.df
    return d


def _design(operation, k, fn, seed=1, noise=0.3):
    factors = _continuous(k)
    cfg = _cfg(factors, operation)
    matrix = generate_design(cfg, seed=seed)
    rng = random.Random(seed)
    responses = {r.run_id: fn(_coded(r, factors)) + rng.gauss(0, noise) for r in matrix.runs}
    return factors, matrix, responses


def _quadratic(x):
    return 50 + 3 * x[0] - 2 * x[1] + 4 * x[0] ** 2 + 1.5 * x[1] ** 2 + x[0] * x[1]


# ---------------------------------------------------------------------------
# Sums of squares add up (the book's CCD had factor SS 31.1 M against 19.5 M)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("operation", ["central_composite", "box_behnken"])
def test_ss_add_up_to_total_with_centre_points(operation):
    factors, matrix, responses = _design(operation, 3, _quadratic)
    # Both designs have replicated centre points.
    centre = [r for r in matrix.runs if all(v == "15" for v in r.factor_values.values())]
    assert len(centre) >= 2
    table = _compute_anova(matrix.runs, responses, matrix.factor_names, factors)
    assert table.error_method == "replicates"
    assert _parts_sum(table) == pytest.approx(table.total_row.ss, rel=1e-9)
    assert _df_sum(table) == table.total_row.df
    # Every term of the full quadratic is there, each with one df.
    sources = [r.source for r in table.rows]
    assert sources == ["A", "B", "C", "A*B", "A*C", "B*C", "A^2", "B^2", "C^2"]
    assert all(r.ss <= table.total_row.ss for r in table.rows)


def test_quadratic_response_has_no_lack_of_fit_on_ccd():
    factors, matrix, responses = _design("central_composite", 3, _quadratic)
    table = _compute_anova(matrix.runs, responses, matrix.factor_names, factors)
    lof = table.lack_of_fit_row
    assert lof is not None and lof.df > 0
    assert lof.ss > 0  # never clamped to 0
    assert lof.p_value is not None and lof.p_value > 0.05


def test_curved_response_shows_lack_of_fit_on_ccd():
    # A three-factor interaction is outside the quadratic model: the
    # residual carries it and lack of fit must flag it.
    def curved(x):
        return _quadratic(x) + 3 * x[0] * x[1] * x[2]

    factors, matrix, responses = _design("central_composite", 3, curved)
    table = _compute_anova(matrix.runs, responses, matrix.factor_names, factors)
    lof = table.lack_of_fit_row
    assert lof is not None
    assert lof.p_value is not None and lof.p_value < 0.01
    assert _parts_sum(table) == pytest.approx(table.total_row.ss, rel=1e-9)


def test_lof_against_pure_error_by_hand():
    # 2^2 + 3 centre runs, worked by hand.
    runs = [_run(1, A=-1, B=-1), _run(2, A=1, B=-1), _run(3, A=-1, B=1),
            _run(4, A=1, B=1), _run(5, A=0, B=0), _run(6, A=0, B=0),
            _run(7, A=0, B=0)]
    ys = {1: 1.0, 2: 3.0, 3: 2.0, 4: 4.0, 5: 4.0, 6: 5.0, 7: 6.0}
    factors = [Factor(name="A", levels=["-1", "1"]), Factor(name="B", levels=["-1", "1"])]
    t = _compute_anova(runs, ys, ["A", "B"], factors)
    # Centre runs: mean 5, pure error SS 2 on 2 df.
    assert t.pure_error_row.ss == pytest.approx(2.0)
    assert t.pure_error_row.df == 2
    # Terms A, B, A*B, A^2 use all 4 df between the 5 distinct settings,
    # so there is no lack-of-fit row at all.
    assert [r.source for r in t.rows] == ["A", "B", "A*B", "A^2"]
    assert t.lack_of_fit_row is None
    # A^2 (curvature): factorial mean 2.5, centre mean 5 ->
    # SS = nF*nC*(diff)^2/(nF+nC) = 4*3*6.25/7.
    assert t.rows[3].ss == pytest.approx(4 * 3 * 6.25 / 7)
    assert _parts_sum(t) == pytest.approx(t.total_row.ss)


def test_lof_without_variation_in_replicates_has_no_f():
    # Identical replicates -> pure error 0 -> no F for lack of fit.
    runs = [_run(i + 1, A=a) for i, a in enumerate(["0", "1", "2", "3", "0", "0"])]
    ys = {1: 1.0, 2: 3.0, 3: 2.0, 4: 7.0, 5: 1.0, 6: 1.0}
    factors = [Factor(name="A", levels=["0", "1", "2", "3"], type="continuous")]
    t = _compute_anova(runs, ys, ["A"], factors)
    lof = t.lack_of_fit_row
    assert lof is not None and lof.df == 1  # cubic left over
    assert lof.f_value is None and lof.p_value is None


def test_lof_without_scipy(monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    factors, matrix, responses = _design("central_composite", 2, _quadratic)
    t = _compute_anova(matrix.runs, responses, matrix.factor_names, factors)
    assert t.lack_of_fit_row is not None
    assert t.lack_of_fit_row.f_value is not None
    assert t.lack_of_fit_row.p_value is None


# ---------------------------------------------------------------------------
# Saturated designs: Lenth on the effects, no F tests, no aliased rows
# ---------------------------------------------------------------------------

# 2^(7-4) with D=AB, E=AC, F=BC, G=ABC: 7 factors in 8 runs, saturated.
_EFFECTS_8 = {"A": 10.0, "B": -6.0, "C": 1.5, "D": 0.5, "E": -1.0, "F": 2.0, "G": -0.8}


def _saturated_8():
    runs, ys = [], {}
    for i, (a, b, c) in enumerate(product([-1, 1], repeat=3), start=1):
        x = {"A": a, "B": b, "C": c, "D": a * b, "E": a * c, "F": b * c, "G": a * b * c}
        runs.append(_run(i, **x))
        ys[i] = 20.0 + sum(_EFFECTS_8[f] / 2 * x[f] for f in x)
    factors = [Factor(name=f, levels=["-1", "1"], type="continuous") for f in _EFFECTS_8]
    return runs, ys, factors


def test_saturated_8_run_lenth_textbook_values():
    runs, ys, factors = _saturated_8()
    t = _compute_anova(runs, ys, list(_EFFECTS_8), factors)
    assert t.error_method == "lenth"
    # Seven rows, one per factor; never more df than the 7 there are.
    assert [r.source for r in t.rows] == list(_EFFECTS_8)
    assert _df_sum(t) == t.total_row.df == 7
    assert t.error_row.df == 0
    assert all(r.f_value is None and r.p_value is None for r in t.rows)
    # All 21 two-factor interactions are aliased with main effects.
    assert len(t.aliased_terms) == 21
    assert _parts_sum(t) == pytest.approx(t.total_row.ss)

    le = t.lenth
    assert le is not None and le.n_effects == 7
    got = {e.term: e.effect for e in le.effects}
    for f, eff in _EFFECTS_8.items():
        assert got[f] == pytest.approx(eff)
    # By hand: |c| = .5 .8 1 1.5 2 6 10, s0 = 1.5*1.5 = 2.25, keep |c| < 5.625
    # -> median(.5 .8 1 1.5 2) = 1, PSE = 1.5.  d = 7/3.  Lenth (1989)
    # Table 1, m = 7: t(.975, d) = 3.76, t(gamma, d) = 9.01.
    assert le.pse == pytest.approx(1.5)
    assert le.df == pytest.approx(7 / 3)
    assert le.margin_of_error == pytest.approx(3.76 * 1.5, rel=2e-3)
    assert le.simultaneous_margin == pytest.approx(9.01 * 1.5, rel=2e-3)
    active = {e.term for e in le.effects if e.active}
    assert active == {"A", "B"}
    assert {e.term for e in le.effects if e.simultaneously_active} == set()
    a = next(e for e in le.effects if e.term == "A")
    assert a.t_ratio == pytest.approx(10.0 / 1.5)
    assert 0 < a.p_value < 0.05


def test_lenth_montgomery_filtration_example():
    # Montgomery, Design and Analysis of Experiments, Example 6.2 (2^4
    # filtration rate): PSE = 2.625, ME = 6.75, SME = 13.70.
    effects = {
        "A": 21.625, "B": 3.125, "C": 9.875, "D": 14.625, "AB": 0.125,
        "AC": -18.125, "AD": 16.625, "BC": 2.375, "BD": -0.375, "CD": -1.125,
        "ABC": 1.875, "ABD": 4.125, "ACD": -1.625, "BCD": -2.625, "ABCD": 1.375,
    }
    le = lenth_analysis(list(effects.items()))
    assert le.pse == pytest.approx(2.625)
    assert le.df == pytest.approx(5.0)
    assert le.margin_of_error == pytest.approx(6.75, abs=0.01)
    assert le.simultaneous_margin == pytest.approx(13.70, abs=0.01)
    assert {e.term for e in le.effects if e.active} == {"A", "C", "D", "AC", "AD"}


def test_lenth_edge_cases(monkeypatch):
    assert lenth_analysis([]) is None
    # Contrasts from multi-df terms count towards m and the PSE only.
    le = lenth_analysis([("A", 4.0)], [1.0, 1.0])
    assert le.n_effects == 3 and len(le.effects) == 1
    assert le.pse == pytest.approx(1.5)
    # Every effect zero -> s0 = 0, nothing below 2.5*s0, PSE = s0 = 0 -> no t.
    zero = lenth_analysis([("A", 0.0), ("B", 0.0), ("C", 0.0)])
    assert zero.pse == 0.0
    assert zero.effects[0].t_ratio is None and zero.effects[0].p_value is None
    # One effect: s0 = 7.5 and it is kept, PSE = 1.5 * 5.
    lone = lenth_analysis([("A", 5.0)])
    assert lone.pse == pytest.approx(7.5)
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    bare = lenth_analysis([("A", 4.0), ("B", 1.0), ("C", 0.5)])
    assert bare.margin_of_error is None and bare.simultaneous_margin is None
    assert bare.effects[0].t_ratio is not None and bare.effects[0].p_value is None
    assert not bare.effects[0].active


def test_saturated_with_multi_df_term_and_blocks():
    # 3-level categorical (2 df) + 2-level categorical (1 df) + Block (1 df)
    # in 5 runs: saturated.  Block contrasts are not judged by Lenth.
    runs = [_run(1, 1, A="x", B="lo"), _run(2, 1, A="y", B="hi"),
            _run(3, 2, A="z", B="lo"), _run(4, 2, A="x", B="hi"),
            _run(5, 2, A="y", B="lo")]
    ys = {1: 3.0, 2: 9.0, 3: 4.0, 4: 6.5, 5: 5.0}
    factors = [Factor(name="A", levels=["x", "y", "z"], type="categorical"),
               Factor(name="B", levels=["lo", "hi"], type="categorical")]
    t = _compute_anova(runs, ys, ["A", "B"], factors)
    assert t.error_method == "lenth"
    assert [(r.source, r.df) for r in t.rows] == [("Block", 1), ("A", 2), ("B", 1)]
    assert t.lenth.n_effects == 3  # A's 2 contrasts + B
    assert [e.term for e in t.lenth.effects] == ["B"]
    assert _parts_sum(t) == pytest.approx(t.total_row.ss)


def test_model_terms_categorical_and_degenerate_factors():
    # Multi-level categorical -> indicator columns, no interactions with it;
    # 2-level categorical interacts; a numeric-typed factor with text levels
    # falls back to categorical; a one-level factor estimates nothing.
    rng = random.Random(3)
    runs, ys = [], {}
    rid = 0
    for a, b, c in product(["r", "g", "b"], ["lo", "hi"], ["p", "q"]):
        for _ in range(2):
            rid += 1
            runs.append(_run(rid, A=a, B=b, C=c, D="5"))
            ys[rid] = {"r": 1.0, "g": 2.0, "b": 4.0}[a] + (b == "hi") * 2 + rng.gauss(0, 0.2)
    factors = [Factor(name="A", levels=["r", "g", "b"], type="categorical"),
               Factor(name="B", levels=["lo", "hi"], type="categorical"),
               Factor(name="C", levels=["p", "q"], type="continuous"),
               Factor(name="D", levels=["5"], type="continuous")]
    t = _compute_anova(runs, ys, ["A", "B", "C", "D"], factors)
    assert [(r.source, r.df) for r in t.rows] == [("A", 2), ("B", 1), ("C", 1), ("B*C", 1)]
    assert t.aliased_terms == ["D"]
    assert t.error_method == "replicates"
    assert _parts_sum(t) == pytest.approx(t.total_row.ss)


def test_unknown_factor_definition_is_treated_as_numeric():
    runs = [_run(i + 1, A=a) for i, a in enumerate([1, 2, 3, 1, 2, 3])]
    ys = {1: 1.0, 2: 4.0, 3: 9.0, 4: 1.2, 5: 4.1, 6: 8.7}
    t = _compute_anova(runs, ys, ["A"], [])
    assert [r.source for r in t.rows] == ["A", "A^2"]


def test_pb12_saturated_screen():
    def fn(x):
        return 100 + 5 * x[0] - 3 * x[3]

    factors, matrix, responses = _design("plackett_burman", 7, fn, noise=0.5)
    t = _compute_anova(matrix.runs, responses, matrix.factor_names, factors)
    n = len(matrix.runs)
    assert sum(r.df for r in t.rows) <= n - 1
    assert _parts_sum(t) == pytest.approx(t.total_row.ss)
    if t.error_method == "lenth":
        assert t.lenth.df == pytest.approx(t.lenth.n_effects / 3)
        assert t.lenth.df < n


# ---------------------------------------------------------------------------
# Std Error column
# ---------------------------------------------------------------------------

def test_std_error_is_the_effects_standard_error():
    runs = [_run(1, A=0, B=0), _run(2, A=0, B=1), _run(3, A=1, B=0),
            _run(4, A=1, B=1), _run(5, A=0, B=0), _run(6, A=1, B=1)]
    ys = {1: 10.0, 2: 12.0, 3: 15.0, 4: 20.0, 5: 11.0, 6: 19.0}
    effects = {e.factor_name: e for e in _compute_main_effects(runs, ys, ["A", "B"])}
    # A: low {10, 12, 11} mean 11 var 1; high {15, 20, 19} mean 18 var 7.
    # pooled var = (2*1 + 2*7)/4 = 4 -> SE = 2*sqrt(1/3 + 1/3).
    assert effects["A"].main_effect == pytest.approx(7.0)
    assert effects["A"].std_error == pytest.approx(2 * math.sqrt(2 / 3))
    lo, hi = effects["A"].ci_low, effects["A"].ci_high
    assert (hi - lo) / 2 == pytest.approx(2.776445 * 2 * math.sqrt(2 / 3), rel=1e-5)
    # Not the same number on every row any more.
    assert effects["A"].std_error != pytest.approx(effects["B"].std_error)


def test_std_error_none_without_a_two_level_difference():
    runs = [_run(1, A=0, B=0), _run(2, A=1, B=1), _run(3, A=2, B=0)]
    ys = {1: 1.0, 2: 2.0, 3: 4.0}
    effects = {e.factor_name: e for e in _compute_main_effects(runs, ys, ["A", "B"])}
    assert effects["A"].std_error is None  # 3 levels: a range, no SE
    runs2 = [_run(1, A=0), _run(2, A=1)]
    e2 = _compute_main_effects(runs2, {1: 1.0, 2: 3.0}, ["A"])
    assert e2[0].std_error is None  # no df to estimate it


def test_std_error_without_scipy(monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    runs = [_run(1, A=0), _run(2, A=0), _run(3, A=1), _run(4, A=1)]
    e = _compute_main_effects(runs, {1: 1.0, 2: 2.0, 3: 5.0, 4: 6.0}, ["A"])[0]
    assert e.std_error == pytest.approx(math.sqrt(0.5) * math.sqrt(1.0))
    assert e.ci_low == 0.0 and e.ci_high == 0.0


# ---------------------------------------------------------------------------
# Console and HTML output
# ---------------------------------------------------------------------------

def _lenth_report(margins=True):
    le = LenthAnalysis(
        pse=1.5, df=7 / 3, n_effects=7,
        margin_of_error=5.64 if margins else None,
        simultaneous_margin=13.5 if margins else None,
        effects=[
            LenthEffect("A", 20.0, 13.3, 0.003, True, True),
            LenthEffect("B", -6.0, -4.0, 0.04, True, False),
            LenthEffect("C<x>", 0.5, None, None, False, False),
        ],
    )
    table = AnovaTable(
        rows=[AnovaRow("A", 1, 800.0, 800.0)],
        error_row=AnovaRow("Residual", 0, 0.0, 0.0),
        total_row=AnovaRow("Total", 7, 900.0, 128.6),
        error_method="lenth", lenth=le, aliased_terms=["A*B", "A*C"],
    )
    ra = ResponseAnalysis(
        response_name="y",
        effects=[EffectResult("A", 20.0, None, 60.0), EffectResult("B", -6.0, 1.25, 40.0)],
        summary_stats={}, anova_table=table,
    )
    return AnalysisReport(results_by_response={"y": ra})


def test_console_prints_lenth_table_and_aliases(capsys):
    _print_report(_lenth_report())
    out = capsys.readouterr().out
    assert "no residual degrees of freedom, so no F tests" in out
    assert "Lenth's method on the 7 effects: PSE = 1.5000, df = m/3 = 2.33" in out
    assert "ME = 5.6400" in out and "SME = 13.5000" in out
    assert "active (> SME)" in out and "active (> ME)" in out
    assert "aliased with terms above): A*B, A*C" in out
    # Std Error: a dash where an effect has none.
    a_line = next(line for line in out.splitlines() if line.startswith("A ") and "60.0%" in line)
    assert "—" in a_line
    assert "Residual" in out


def test_console_lenth_without_margins(capsys):
    _print_report(_lenth_report(margins=False))
    out = capsys.readouterr().out
    assert "PSE = 1.5000" in out and "ME =" not in out


def test_console_replicates_without_lack_of_fit(capsys):
    table = AnovaTable(
        rows=[AnovaRow("A", 1, 10.0, 10.0, 20.0, 0.01)],
        pure_error_row=AnovaRow("Pure Error", 2, 1.0, 0.5),
        error_row=AnovaRow("Error", 2, 1.0, 0.5),
        total_row=AnovaRow("Total", 3, 11.0, 3.67),
        error_method="replicates",
    )
    ra = ResponseAnalysis(response_name="y", effects=[], summary_stats={}, anova_table=table)
    _print_report(AnalysisReport(results_by_response={"y": ra}))
    out = capsys.readouterr().out
    assert "No lack-of-fit test" in out
    # The Error row duplicates Pure Error and is printed once only.
    assert "Pure Error" in out
    assert not any(line.startswith("Error ") for line in out.splitlines())


def test_html_lenth_and_aliases():
    html_out = _build_results(_lenth_report(), {}, {})
    assert "Lenth&#x27;s method" in html_out or "Lenth's method" in html_out
    assert "C&lt;x&gt;" in html_out
    assert "A*B, A*C" in html_out
    assert "no residual degrees" in html_out
    assert "ME = 5.6400" in html_out
    assert "&mdash;" in html_out
    bare = _lenth_html(_lenth_report(margins=False).results_by_response["y"].anova_table.lenth)
    assert "ME =" not in bare


def test_html_replicates_shows_error_once():
    table = AnovaTable(
        rows=[AnovaRow("A", 1, 10.0, 10.0, 20.0, 0.01)],
        pure_error_row=AnovaRow("Pure Error", 2, 1.0, 0.5),
        error_row=AnovaRow("Error", 2, 1.0, 0.5),
        total_row=AnovaRow("Total", 3, 11.0, 3.67),
        error_method="replicates",
    )
    ra = ResponseAnalysis(response_name="y", effects=[], summary_stats={}, anova_table=table)
    html_out = _build_results(AnalysisReport(results_by_response={"y": ra}), {}, {})
    assert "<td>Pure Error</td>" in html_out
    assert "<td>Error</td>" not in html_out


def test_analyze_end_to_end_saturated(tmp_path):
    runs, ys, factors = _saturated_8()
    matrix = DesignMatrix(runs=runs, factor_names=list(_EFFECTS_8),
                          operation="plackett_burman")
    rd = tmp_path / "results"
    os.makedirs(rd)
    for rid, v in ys.items():
        (rd / f"run_{rid}.json").write_text(json.dumps({"y": v}))
    cfg = _cfg(factors, "plackett_burman")
    rep = analyze(matrix, cfg, results_dir=str(rd), no_plots=True, fit_rsm=False)
    t = rep.results_by_response["y"].anova_table
    assert t.lenth is not None and t.error_row.df == 0


def test_declared_categorical_numeric_levels_stay_categorical():
    # Declared categorical and run only at its declared levels: one row
    # with L-1 df, not a linear + quadratic pair.
    runs = [_run(i + 1, A=a) for i, a in enumerate(["1", "2", "3", "1", "2", "3"])]
    ys = {1: 1.0, 2: 4.0, 3: 9.0, 4: 1.2, 5: 4.1, 6: 8.7}
    factors = [Factor(name="A", levels=["1", "2", "3"], type="categorical")]
    t = _compute_anova(runs, ys, ["A"], factors)
    assert [(r.source, r.df) for r in t.rows] == [("A", 2)]


# ---------------------------------------------------------------------------
# analyze(): effect Std Error and CI from the ANOVA's error estimate
# ---------------------------------------------------------------------------

def _analyze(tmp_path, runs, ys, factors, names, operation="full_factorial"):
    matrix = DesignMatrix(runs=runs, factor_names=names, operation=operation)
    rd = tmp_path / "results"
    os.makedirs(rd, exist_ok=True)
    for rid, v in ys.items():
        (rd / f"run_{rid}.json").write_text(json.dumps({"y": v}))
    rep = analyze(matrix, _cfg(factors, operation), results_dir=str(rd),
                  no_plots=True, fit_rsm=False)
    return rep.results_by_response["y"]


def test_saturated_effect_se_is_lenth_pse(tmp_path):
    runs, ys, factors = _saturated_8()
    ra = _analyze(tmp_path, runs, ys, factors, list(_EFFECTS_8), "plackett_burman")
    le = ra.anova_table.lenth
    # 8 runs, 4 per level: SE = PSE * sqrt(8)/2 * sqrt(1/4 + 1/4) = PSE.
    for e in ra.effects:
        assert e.std_error == pytest.approx(le.pse)
        assert e.ci_high - e.main_effect == pytest.approx(le.margin_of_error)


def test_replicated_effect_se_uses_error_ms(tmp_path):
    # 2^2 run twice: model A, B, A*B; pure error on 4 df.
    runs, ys = [], {}
    vals = {(0, 0): (10.0, 11.0), (0, 1): (12.0, 14.0),
            (1, 0): (15.0, 15.5), (1, 1): (20.0, 19.0)}
    rid = 0
    for (a, b), pair in vals.items():
        for v in pair:
            rid += 1
            runs.append(_run(rid, A=a, B=b))
            ys[rid] = v
    factors = [Factor(name="A", levels=["0", "1"]), Factor(name="B", levels=["0", "1"])]
    ra = _analyze(tmp_path, runs, ys, factors, ["A", "B"])
    err = ra.anova_table.error_row
    assert ra.anova_table.error_method == "replicates" and err.df == 4
    # pure error SS = .5 + 2 + .125 + .5 = 3.125 on 4 df
    assert err.ms == pytest.approx(3.125 / 4)
    for e in ra.effects:
        assert e.std_error == pytest.approx(math.sqrt(err.ms * (1 / 4 + 1 / 4)))
        assert e.ci_high - e.main_effect == pytest.approx(2.776445 * e.std_error, rel=1e-5)


def test_effect_se_left_alone_without_error_estimate(tmp_path):
    # Perfect replicates: error MS 0 -> keep the within-level estimate.
    runs = [_run(1, A=0, B=0), _run(2, A=0, B=1), _run(3, A=1, B=0),
            _run(4, A=1, B=1), _run(5, A=0, B=0), _run(6, A=1, B=1)]
    ys = {1: 10.0, 2: 12.0, 3: 15.0, 4: 20.0, 5: 10.0, 6: 20.0}
    factors = [Factor(name="A", levels=["0", "1"]), Factor(name="B", levels=["0", "1"])]
    ra = _analyze(tmp_path, runs, ys, factors, ["A", "B"])
    expected = {e.factor_name: e.std_error for e in _compute_main_effects(runs, ys, ["A", "B"])}
    assert {e.factor_name: e.std_error for e in ra.effects} == expected


def test_effect_se_from_anova_without_scipy_and_three_levels(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    # 2^2 + centre runs: A and B have 3 levels -> no SE; C is two-level.
    runs = [_run(1, A=-1, B=-1, C=0), _run(2, A=1, B=-1, C=1), _run(3, A=-1, B=1, C=1),
            _run(4, A=1, B=1, C=0), _run(5, A=0, B=0, C=0), _run(6, A=0, B=0, C=1),
            _run(7, A=0, B=0, C=0), _run(8, A=1, B=1, C=1), _run(9, A=-1, B=-1, C=1)]
    ys = {1: 1.0, 2: 3.0, 3: 2.0, 4: 4.0, 5: 4.0, 6: 5.0, 7: 6.0, 8: 4.5, 9: 1.2}
    factors = [Factor(name=n, levels=["0", "1"] if n == "C" else ["-1", "1"]) for n in "ABC"]
    ra = _analyze(tmp_path, runs, ys, factors, ["A", "B", "C"])
    by = {e.factor_name: e for e in ra.effects}
    assert by["A"].std_error is None and by["B"].std_error is None
    assert by["C"].std_error is not None
    assert by["C"].ci_low == 0.0 and by["C"].ci_high == 0.0


def test_split_plot_effects_use_their_own_error_stratum():
    # DOE-034 F0: the whole-plot factor H against Whole-Plot Error (MS 4 on
    # 2 df), the subplot factor S against Subplot Error (MS 0.25 on 4 df).
    from scipy.stats import t as t_dist

    from doe.analysis import _effect_errors_from_anova
    h = EffectResult("H", 2.0, 0.7, 50.0)
    s_ = EffectResult("S", 1.0, 0.7, 50.0)
    table = AnovaTable(
        rows=[AnovaRow("H (whole-plot)", 1, 8.0, 8.0),
              AnovaRow("Whole-Plot Error", 2, 8.0, 4.0)],
        error_row=AnovaRow("Subplot Error", 4, 1.0, 0.25),
        error_method="split_plot")
    two = {"0": {"n": 2}, "1": {"n": 2}}
    _effect_errors_from_anova([h, s_], {"H": two, "S": two}, table)
    assert h.std_error == pytest.approx(2.0)  # sqrt(4 * (1/2 + 1/2))
    assert h.ci_high == pytest.approx(2.0 + t_dist.ppf(0.975, 2) * 2.0)
    assert s_.std_error == pytest.approx(0.5)  # sqrt(0.25 * (1/2 + 1/2))
    assert s_.ci_high == pytest.approx(1.0 + t_dist.ppf(0.975, 4) * 0.5)


def test_split_plot_without_whole_plot_error_keeps_within_level_se():
    from doe.analysis import _effect_errors_from_anova
    e = EffectResult("A", 2.0, 0.7, 100.0)
    table = AnovaTable(rows=[AnovaRow("A (whole-plot)", 1, 8.0, 8.0),
                             AnovaRow("Whole-Plot Error", 0, 0.0, 0.0)],
                       error_row=AnovaRow("Subplot Error", 4, 1.0, 0.25),
                       error_method="split_plot")
    _effect_errors_from_anova([e], {"A": {"0": {"n": 2}, "1": {"n": 2}}}, table)
    assert e.std_error == 0.7


# ---------------------------------------------------------------------------
# Achieved Power (DOE-010) takes its df and sigma from this ANOVA's Error row
# ---------------------------------------------------------------------------

def _analyze_design(tmp_path, operation, k, fn, noise=0.3):
    factors, matrix, responses = _design(operation, k, fn, noise=noise)
    rd = tmp_path / operation
    os.makedirs(rd)
    for rid, v in responses.items():
        (rd / f"run_{rid}.json").write_text(json.dumps({"y": v}))
    rep = analyze(matrix, _cfg(factors, operation), results_dir=str(rd),
                  no_plots=True, fit_rsm=False)
    return rep.results_by_response["y"]


@pytest.mark.parametrize("operation,k,method", [
    ("central_composite", 3, "replicates"),  # sigma from pure error
    ("full_factorial", 4, "pooled"),         # sigma from the model residual
])
def test_achieved_power_uses_the_anova_error_row(tmp_path, operation, k, method):
    ra = _analyze_design(tmp_path, operation, k, _quadratic)
    err = ra.anova_table.error_row
    assert ra.anova_table.error_method == method and err.df > 0
    ap = ra.achieved_power
    assert ap is not None
    assert ap.df_error == err.df
    assert ap.residual_ms == pytest.approx(err.ms)
    assert ap.sigma == pytest.approx(math.sqrt(err.ms))


def test_saturated_design_has_no_achieved_power(tmp_path):
    runs, ys, factors = _saturated_8()
    ra = _analyze(tmp_path, runs, ys, factors, list(_EFFECTS_8), "plackett_burman")
    assert ra.anova_table.error_row.df == 0
    assert ra.achieved_power is None
