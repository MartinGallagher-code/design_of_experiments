# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-034, statistics/analysis slice: the adversarial review's findings.

Each test names its finding (F0 ... F59) and fails on 0.8.15.
"""

import csv
import json
import math
import os
import random

import numpy as np
import pytest
from scipy.stats import f as f_dist
from scipy.stats import t as t_dist

from doe.analysis import (
    _compute_interaction_effects, _compute_main_effects, _compute_ordinal_trends,
    _compute_summary_stats, _level_order, analyze, export_csv,
)
from doe.compare import compare_sessions, runs_by_key
from doe.design import generate_design
from doe.models import (
    DOEConfig, ExperimentRun, Factor, ResponseVar, RunnerConfig,
)
from doe.power import mde_for_factor, power_for_factor
from doe.rsm import compute_cross_validation, compute_model_adequacy, fit_rsm, is_exact_fit
from doe.trend import trend_sessions


def _cfg(factors, operation="full_factorial", **kw):
    return DOEConfig(
        factors=factors, fixed_factors={}, responses=[ResponseVar(name="y")],
        block_count=kw.pop("block_count", 1), test_script="", operation=operation,
        processed_directory="", out_directory="", runner=RunnerConfig(), **kw,
    )


def _write(rdir, values):
    os.makedirs(rdir, exist_ok=True)
    for rid, y in values.items():
        with open(os.path.join(rdir, f"run_{rid}.json"), "w") as fh:
            json.dump({"y": y}, fh)


def _run(rid, **values):
    return ExperimentRun(run_id=rid, block_id=1,
                         factor_values={k: str(v) for k, v in values.items()})


# ---------------------------------------------------------------------------
# F0 / F1: split-plot effects and ordinal trends use their own error stratum
# ---------------------------------------------------------------------------

def _split_plot(tmp_path, h_factor, subplot, seed=7):
    cfg = _cfg([h_factor, *subplot], "split_plot", whole_plot_replicates=3)
    matrix = generate_design(cfg, seed=seed)
    rng = random.Random(seed)
    plot_shift = {}
    ys = {}
    for r in matrix.runs:
        key = (r.block_id, r.whole_plot_id)
        if key not in plot_shift:
            plot_shift[key] = rng.gauss(0, 3)
        ys[r.run_id] = 10 + plot_shift[key] + rng.gauss(0, 0.3)
    rdir = str(tmp_path / "r")
    _write(rdir, ys)
    report = analyze(matrix, cfg, results_dir=rdir, no_plots=True, fit_rsm=False)
    return report.results_by_response["y"]


def test_f0_split_plot_effect_errors_follow_the_strata(tmp_path):
    ra = _split_plot(tmp_path, Factor("H", ["-1", "1"], role="whole_plot"),
                     [Factor("S", ["-1", "1"]), Factor("T", ["-1", "1"])])
    rows = {r.source: r for r in ra.anova_table.rows}
    wp = rows["Whole-Plot Error"]
    sp = ra.anova_table.error_row
    eff = {e.factor_name: e for e in ra.effects}
    # 24 runs, 12 at each level: SE = sqrt(MS * (1/12 + 1/12)) = sqrt(MS / 6).
    assert eff["H"].std_error == pytest.approx(math.sqrt(wp.ms / 6))
    half = t_dist.ppf(0.975, wp.df) * eff["H"].std_error
    assert eff["H"].ci_low == pytest.approx(eff["H"].main_effect - half)
    for name in ("S", "T"):
        assert eff[name].std_error == pytest.approx(math.sqrt(sp.ms / 6))
        half = t_dist.ppf(0.975, sp.df) * eff[name].std_error
        assert eff[name].ci_high == pytest.approx(eff[name].main_effect + half)
    # The whole-plot CI agrees with the ANOVA's F test (t^2 = F on 1 df).
    h_row = rows["H (whole-plot)"]
    assert (eff["H"].main_effect / eff["H"].std_error) ** 2 == pytest.approx(h_row.f_value)


def test_f1_whole_plot_ordinal_trend_uses_whole_plot_error(tmp_path):
    ra = _split_plot(tmp_path, Factor("H", ["1", "2", "3"], type="ordinal", role="whole_plot"),
                     [Factor("S", ["-1", "1"])])
    wp = next(r for r in ra.anova_table.rows if r.source == "Whole-Plot Error")
    (t,) = ra.ordinal_trends
    assert t.linear_f_value == pytest.approx(t.linear_ss / wp.ms)
    assert t.linear_p_value == pytest.approx(f_dist.sf(t.linear_ss / wp.ms, 1, wp.df))
    assert t.quadratic_f_value == pytest.approx(t.quadratic_ss / wp.ms)


def test_f1_other_ordinal_factors_keep_the_residual():
    runs = [_run(i, H=h, T=t) for i, (h, t) in enumerate(
        [(h, t) for h in "ab" for t in "123" for _ in range(2)], 1)]
    y = {r.run_id: float(r.factor_values["T"]) ** 2 + r.run_id % 2 for r in runs}
    f = [Factor("H", ["a", "b"], role="whole_plot"), Factor("T", ["1", "2", "3"], type="ordinal")]
    (t,) = _compute_ordinal_trends(runs, y, f, ["H", "T"], "y", ms_error=2.0, df_error=5,
                                   whole_plot=("H", 50.0, 2))
    assert t.linear_f_value == pytest.approx(t.linear_ss / 2.0)


# ---------------------------------------------------------------------------
# F2 / F53: levels in the config's order, not alphabetical
# ---------------------------------------------------------------------------

def test_f2_ordinal_text_levels_in_declared_order():
    effort = Factor("effort", ["low", "medium", "high"], type="ordinal")
    tfac = Factor("T", ["1", "2"])
    base = {"low": 0, "medium": 10, "high": 20}
    runs = [_run(i, effort=e, T=t) for i, (e, t) in enumerate(
        [(e, t) for e in base for t in "12"], 1)]
    y = {r.run_id: base[r.factor_values["effort"]] + float(r.factor_values["T"]) for r in runs}
    (t,) = _compute_ordinal_trends(runs, y, [effort, tfac], ["effort", "T"], "y")
    # Means 1.5, 11.5, 21.5: exactly linear, +10 per step.
    assert t.linear_ss == pytest.approx(400.0)
    assert t.linear_coefficient == pytest.approx(10.0)
    assert t.quadratic_ss == pytest.approx(0.0, abs=1e-9)


def test_f2_f53_two_level_effect_and_interaction_sign():
    mode = Factor("Mode", ["low", "high"], type="ordinal")
    temp = Factor("temperature", ["low", "high"])
    runs = [_run(i, Mode=m, temperature=t) for i, (m, t) in enumerate(
        [(m, t) for m in ("low", "high") for t in ("low", "high")], 1)]
    y = {r.run_id: 10.0 * (r.factor_values["Mode"] == "high")
         + 3.0 * (r.factor_values["temperature"] == "high")
         + 2.0 * (r.factor_values["Mode"] == "high") * (r.factor_values["temperature"] == "high")
         for r in runs}
    eff = {e.factor_name: e.main_effect
           for e in _compute_main_effects(runs, y, ["Mode", "temperature"], [mode, temp])}
    assert eff == {"Mode": pytest.approx(11.0), "temperature": pytest.approx(4.0)}
    (ix,) = _compute_interaction_effects(runs, y, ["Mode", "temperature"], [mode, temp])
    assert ix.interaction_effect == pytest.approx(1.0)
    stats = _compute_summary_stats(runs, y, ["Mode"], [mode])
    assert list(stats["Mode"]) == ["low", "high"]


def test_level_order_rules():
    cat = Factor("C", ["yes", "no"], type="categorical")
    assert _level_order({"no", "yes"}, cat) == ["yes", "no"]
    # Numbers stay numeric; a level the config does not list goes last.
    assert _level_order({"10", "2"}, Factor("N", ["10", "2"], type="ordinal")) == ["2", "10"]
    assert _level_order({"b", "z", "a"}, Factor("C", ["b", "a"])) == ["b", "a", "z"]
    assert _level_order({"b", "a"}, Factor("X", ["1", "2"], type="continuous")) == ["a", "b"]
    assert _level_order({"b", "a"}) == ["a", "b"]


def test_f53_readme_example_sign(tmp_path):
    factors = [Factor("temperature", ["low", "high"], type="categorical"),
               Factor("pressure", ["low", "high"], type="categorical")]
    cfg = _cfg(factors)
    matrix = generate_design(cfg, seed=1)
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: 50 + 10 * (r.factor_values["temperature"] == "high")
                  for r in matrix.runs})
    ra = analyze(matrix, cfg, results_dir=rdir, no_plots=True).results_by_response["y"]
    eff = {e.factor_name: e.main_effect for e in ra.effects}
    assert eff["temperature"] == pytest.approx(10.0)


# ---------------------------------------------------------------------------
# F3: achieved power counts only the runs analysed
# ---------------------------------------------------------------------------

def test_f3_achieved_power_uses_runs_with_results(tmp_path):
    factors = [Factor("A", ["-1", "1"]), Factor("B", ["p", "q", "r", "s"], type="categorical"),
               Factor("C", ["x", "y", "z"], type="categorical")]
    cfg = _cfg(factors)
    matrix = generate_design(cfg, seed=3)
    rng = random.Random(3)
    high = [r for r in matrix.runs if r.factor_values["A"] == "1"]
    keep = {r.run_id for r in matrix.runs if r.factor_values["A"] == "-1"}
    keep |= {r.run_id for r in high[:2]}
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: 10 + float(r.factor_values["A"]) + rng.gauss(0, 1)
                  for r in matrix.runs if r.run_id in keep})
    ra = analyze(matrix, cfg, results_dir=rdir, no_plots=True, partial=True,
                 fit_rsm=False).results_by_response["y"]
    ap = ra.achieved_power
    assert ap.n_runs == 14
    a = next(e for e in ap.per_factor if e.factor_name == "A")
    # The smallest level has 2 runs: per_level = 2 * 2 = 4.
    assert a.power_at_delta == pytest.approx(
        power_for_factor(4, 2, ap.df_error, ap.delta, ap.sigma))


# ---------------------------------------------------------------------------
# F4: cross-validation counts the model's rank, not its columns
# ---------------------------------------------------------------------------

def test_f4_cv_runs_on_a_two_level_2_to_the_4():
    factors = [Factor(n, ["-1", "1"], type="continuous") for n in "ABCD"]
    matrix = generate_design(_cfg(factors), seed=1)
    rng = random.Random(1)
    y = {r.run_id: 10 + 3 * float(r.factor_values["A"]) + 2 * float(r.factor_values["B"])
         + rng.gauss(0, 1) for r in matrix.runs}
    model = fit_rsm(matrix.runs, y, list("ABCD"), factors, model_type="quadratic")
    assert len(model.coefficients) == 15  # with A^2..D^2, which are columns of ones
    cv = compute_cross_validation(matrix.runs, y, list("ABCD"), factors,
                                  model_type="quadratic", k_folds=16)
    assert not any("Skipped" in n for n in cv.notes)
    # Leave-one-out R^2_cv is the PRESS-based predicted R^2.
    assert cv.r_squared_cv == pytest.approx(model.diagnostics.predicted_r_squared, abs=1e-6)


# ---------------------------------------------------------------------------
# F5: an exact fit's rounding residuals are not error
# ---------------------------------------------------------------------------

def test_f5_exact_fit_has_no_f_tests_or_warnings(tmp_path):
    factors = [Factor("effort", ["low", "medium", "high"], type="ordinal"),
               Factor("T", ["1", "2"])]
    cfg = _cfg(factors)
    matrix = generate_design(cfg, seed=1)
    base = {"low": 0, "medium": 10, "high": 20}
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: base[r.factor_values["effort"]] + float(r.factor_values["T"]) * 0.1
                  for r in matrix.runs})
    ra = analyze(matrix, cfg, results_dir=rdir, no_plots=True).results_by_response["y"]
    assert ra.anova_table.error_row.ss == 0.0
    assert all(r.f_value is None for r in ra.anova_table.rows)
    assert all(t.linear_f_value is None for t in ra.ordinal_trends)
    ma = ra.model_adequacy
    assert ma.durbin_watson is None and ma.runorder_drift_p is None and ma.shapiro_p is None
    assert ma.high_influence_run_ids == []
    assert "Residual MS is zero; Cook's distance not meaningful." in ma.notes


def test_f5_exact_fit_split_plot_and_pure_error():
    from doe.analysis import _compute_anova, _compute_split_plot_anova
    f = [Factor("H", ["-1", "1"], role="whole_plot"), Factor("S", ["-1", "1"])]
    runs = []
    rid = 0
    for wp, h in enumerate(["-1", "1", "-1", "1"], 1):
        for s in ("-1", "1"):
            rid += 1
            runs.append(ExperimentRun(rid, 1, {"H": h, "S": s}, whole_plot_id=wp))
    y = {r.run_id: 0.1 + 0.3 * float(r.factor_values["H"]) + 0.7 * float(r.factor_values["S"])
         for r in runs}
    table = _compute_split_plot_anova(runs, y, ["H", "S"], f)
    wp = next(r for r in table.rows if r.source == "Whole-Plot Error")
    assert wp.ss == 0.0 and table.error_row.ss == 0.0
    assert all(r.f_value is None for r in table.rows)
    # Replicated settings, exact: pure error is 0, not rounding.
    table = _compute_anova(runs, y, ["H", "S"], f)
    assert table.error_method == "replicates" and table.pure_error_row.ss == 0.0


def test_is_exact_fit():
    assert is_exact_fit(1e-28, 400.0)
    assert not is_exact_fit(1e-6, 400.0)
    assert is_exact_fit(0.0, 0.0)


def test_f5_model_adequacy_keeps_real_residuals():
    factors = [Factor(n, ["-1", "1"]) for n in "AB"]
    runs = [_run(i, A=a, B=b) for i, (a, b) in enumerate(
        [(a, b) for a in ("-1", "1") for b in ("-1", "1") for _ in range(2)], 1)]
    y = {r.run_id: float(r.factor_values["A"]) + 0.1 * (-1) ** r.run_id for r in runs}
    model = fit_rsm(runs, y, ["A", "B"], factors)
    ma = compute_model_adequacy(model)
    assert ma.durbin_watson is not None


# ---------------------------------------------------------------------------
# F6: power and MDE for a tiny but positive sigma
# ---------------------------------------------------------------------------

def test_f6_tiny_sigma_power_and_mde():
    assert power_for_factor(6, 2, 2, 1.0, 1e-15) == 1.0
    assert mde_for_factor(6, 2, 2, 1e-15) == pytest.approx(4.616e-15, rel=1e-3)
    assert mde_for_factor(6, 2, 2, 1.0) == pytest.approx(4.616, rel=1e-3)
    # A NaN effect stays NaN, not "certain".
    assert math.isnan(power_for_factor(6, 2, 2, float("nan"), 1.0))


# ---------------------------------------------------------------------------
# F7 / F59: --csv writes the ANOVA, interactions, ordinal trends and Lenth
# ---------------------------------------------------------------------------

def _read(path):
    with open(path, newline="") as fh:
        return list(csv.reader(fh))


def test_f7_f59_csv_exports_every_table(tmp_path):
    factors = [Factor("A", ["-1", "1"]), Factor("B", ["-1", "1"]),
               Factor("L", ["lo", "mid", "hi"], type="ordinal")]
    cfg = _cfg(factors)
    matrix = generate_design(cfg, seed=2)
    rng = random.Random(2)
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: float(r.factor_values["A"]) + rng.gauss(0, 1) for r in matrix.runs})
    report = analyze(matrix, cfg, results_dir=rdir, no_plots=True)
    out = str(tmp_path / "csv")
    created = {os.path.basename(p) for p in export_csv(report, out)}
    assert {"anova_y.csv", "interactions_y.csv", "ordinal_trends_y.csv"} <= created
    anova = _read(os.path.join(out, "anova_y.csv"))
    assert anova[0] == ["source", "df", "ss", "ms", "f_value", "p_value"]
    sources = [r[0] for r in anova[1:]]
    assert sources[-2:] == ["Error", "Total"] and "A" in sources
    assert float(anova[-1][2]) == pytest.approx(report.results_by_response["y"].anova_table.total_row.ss)
    ix = _read(os.path.join(out, "interactions_y.csv"))
    assert ix[1][:2] == ["A", "B"]
    ot = _read(os.path.join(out, "ordinal_trends_y.csv"))
    assert ot[1][0] == "L"


def test_f7_csv_replicates_lenth_and_aliased(tmp_path):
    from doe.models import (
        AnalysisReport, AnovaRow, AnovaTable, LenthAnalysis, LenthEffect, OrdinalTrendResult,
        ResponseAnalysis,
    )
    rep = AnovaTable(
        rows=[AnovaRow("A", 1, 4.0, 4.0, 8.0, 0.04)],
        error_row=AnovaRow("Error", 2, 1.0, 0.5),
        total_row=AnovaRow("Total", 4, 6.0, 1.5),
        lack_of_fit_row=AnovaRow("Lack of Fit", 1, 1.0, 1.0, None, None),
        pure_error_row=AnovaRow("Pure Error", 2, 1.0, 0.5),
        error_method="replicates", aliased_terms=["A*B"])
    lenth = AnovaTable(
        rows=[AnovaRow("A", 1, 4.0, 4.0)], error_row=AnovaRow("Residual", 0, 0.0, 0.0),
        total_row=AnovaRow("Total", 3, 6.0, 2.0), error_method="lenth",
        lenth=LenthAnalysis(pse=0.5, df=1.0, n_effects=3, margin_of_error=None,
                            effects=[LenthEffect("A", 2.0, 4.0, 0.1, True, False)]))
    trend = OrdinalTrendResult("L", "y", 1.0, 2.0, None, None, 0.5, 0.1, None, None, 0.9, 0.95)
    report = AnalysisReport(results_by_response={
        "r1": ResponseAnalysis("r1", [], {}, anova_table=rep),
        "r2": ResponseAnalysis("r2", [], {}, anova_table=lenth, ordinal_trends=[trend]),
    })
    out = str(tmp_path / "csv")
    export_csv(report, out)
    r1 = _read(os.path.join(out, "anova_r1.csv"))
    assert [r[0] for r in r1[1:]] == ["A", "Lack of Fit", "Pure Error", "Total", "A*B (aliased)"]
    assert r1[2][4:] == ["", ""]
    ln = _read(os.path.join(out, "lenth_r2.csv"))
    assert ln[2] == ["pse", "0.5", "", "", "", ""]
    assert ["margin_of_error", "", "", "", "", ""] in ln
    assert ln[-1] == ["A", "2.0", "4.0", "0.1", "True", "False"]
    ot = _read(os.path.join(out, "ordinal_trends_r2.csv"))
    assert ot[1][3:5] == ["", ""]
    assert not os.path.exists(os.path.join(out, "interactions_r2.csv"))


# ---------------------------------------------------------------------------
# F52: compare and trend use every replicate
# ---------------------------------------------------------------------------

def _sessions(tmp_path):
    factors = [Factor(n, ["-1", "1"]) for n in "ABC"]
    cfg = _cfg(factors, block_count=2)
    matrix = generate_design(cfg, seed=7)
    rng = np.random.default_rng(7)
    dirs = []
    for name, base in (("v1", 50.0), ("v2", 52.0)):
        d = str(tmp_path / name)
        os.makedirs(d)
        with open(os.path.join(d, "design_matrix.json"), "w") as fh:
            json.dump({"factor_names": list("ABC"), "runs": [
                {"run_id": r.run_id, "block_id": r.block_id, "factor_values": r.factor_values}
                for r in matrix.runs]}, fh)
        _write(d, {r.run_id: base + 2 * float(r.factor_values["A"]) + float(rng.normal())
                   for r in matrix.runs})
        dirs.append(d)
    return cfg, matrix, dirs


def _values(d, matrix):
    out = {}
    for r in matrix.runs:
        with open(os.path.join(d, f"run_{r.run_id}.json")) as fh:
            out[r.run_id] = json.load(fh)["y"]
    return out


def test_f52_compare_pairs_every_replicate(tmp_path):
    from scipy.stats import ttest_rel
    cfg, matrix, (v1, v2) = _sessions(tmp_path)
    report = compare_sessions(cfg, v1, v2)
    assert report.n_matched_runs == 16
    (rc,) = report.responses
    b, c = _values(v1, matrix), _values(v2, matrix)
    ids = sorted(b)
    assert rc.baseline_mean == pytest.approx(np.mean([b[i] for i in ids]))
    assert rc.candidate_mean == pytest.approx(np.mean([c[i] for i in ids]))
    expected = ttest_rel([c[i] for i in ids], [b[i] for i in ids])
    assert rc.paired_t_stat == pytest.approx(expected.statistic)
    assert all(p.baseline_run_id == p.candidate_run_id for p in rc.per_run)


def test_f52_trend_uses_every_replicate(tmp_path):
    cfg, matrix, dirs = _sessions(tmp_path)
    report = trend_sessions(cfg, dirs)
    assert report.n_matched_runs == 16
    (tr,) = report.responses
    for d, mean in zip(dirs, tr.per_session_means):
        assert mean == pytest.approx(np.mean(list(_values(d, matrix).values())))


def test_runs_by_key_numbers_replicates():
    runs = [_run(3, A=1), _run(1, A=1), _run(2, A=2)]
    keys = runs_by_key(runs, ["A"])
    assert {k: r.run_id for k, r in keys.items()} == {
        "A=1": 1, "A=1;#replicate=2": 3, "A=2": 2}


# ---------------------------------------------------------------------------
# F57: the observed-point optimum is averaged over the blocks
# ---------------------------------------------------------------------------

def test_f57_observed_optimum_has_no_block_shift():
    from doe.rsm import predict_runs
    factors = [Factor("A", ["1", "2", "3"], type="ordinal"),
               Factor("B", ["10", "20", "30"], type="ordinal")]
    cfg = _cfg(factors, block_count=2)
    matrix = generate_design(cfg, seed=1)
    rng = random.Random(1)
    y = {}
    for r in matrix.runs:
        a, b = float(r.factor_values["A"]) - 2, (float(r.factor_values["B"]) - 20) / 10
        y[r.run_id] = 10 + a + b + 5 * a * b + (0.5 if r.block_id == 2 else -0.5) + rng.gauss(0, .2)
    model = fit_rsm(matrix.runs, y, ["A", "B"], factors, model_type="quadratic")
    assert model.blocks == [1, 2]
    # A point in no block (block 0) gets the average over the blocks.
    point = ExperimentRun(0, 0, dict(model.predicted_optimum))
    (averaged,) = predict_runs(model.coefficients, [point], ["A", "B"], factors,
                               "quadratic", blocks=model.blocks)
    assert model.predicted_value == pytest.approx(averaged)
    assert model.predicted_optimum == {"A": "3", "B": "30"}
