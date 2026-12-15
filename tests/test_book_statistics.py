# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-029 (part B): the statistical faults found while updating the book.

3. The observed-point optimum honours the constraints.
5. A two-level design with centre points has one curvature degree of
   freedom: one curvature term, no stationary point and no surface optimum.
6. A categorical factor never appears in a stationary point.
7. Ordinal-trend contrasts are orthogonal polynomials of the actual levels.
8. The diagnostics plot comes from the model Model Adequacy reports.
15. ``doe sensitivity`` falls back to a linear surrogate.
16. ``--resolution 6`` finds the smallest Resolution-VI fraction.
"""

import json
import os
import sys
from itertools import combinations

import numpy as np
import pytest

import doe.analysis
import doe.cli
import doe.models
from doe.aliasing import shortest_word_length
from doe.analysis import _compute_ordinal_trends, analyze
from doe.config import load_config
from doe.constraints import feasibility_check
from doe.design import _fractional_factorial_matrix, _resolution_columns, generate_design
from doe.models import DesignMatrix, ExperimentRun, Factor, StationaryPoint
from doe.report import _build_optimization, _run_optimization, _stationary_point_html
from doe.rsm import RSMModel, characterize_stationary_point, fit_rsm, optimize_surface
from tests.test_constraints_commands import CONSTRAINT, _feasible, _in_flight, _optimize_cli


def _run(run_id, block_id=1, **values):
    return ExperimentRun(run_id=run_id, block_id=block_id,
                         factor_values={k: str(v) for k, v in values.items()})


# ---------------------------------------------------------------------------
# 3. The observed-point optimum honours the constraints
# ---------------------------------------------------------------------------

def test_observed_optimum_is_a_feasible_run(tmp_path, monkeypatch, capsys):
    """gain = -(x-10)^2 - (y-10)^2 is highest at the corner (10, 10), which
    breaks x + y + z <= 10 (z = 2): the observed optimum must be a run with
    x + y <= 8."""
    cfg, matrix = _in_flight(tmp_path)
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--response", "gain")
    out = capsys.readouterr().out
    section = out.split("at observed points within the constraints):")[1].split("\n\n")[0]
    values = dict(line.strip().split(" = ") for line in section.splitlines()
                  if " = " in line)
    assert float(values["x"]) + float(values["y"]) + 2 <= 10
    # Without the constraint the corner is named.
    valid = matrix.runs
    responses = {r.run_id: -(float(r.factor_values["x"]) - 10) ** 2
                 - (float(r.factor_values["y"]) - 10) ** 2 for r in valid}
    free = fit_rsm(valid, responses, ["x", "y"], cfg.factors, "quadratic")
    assert not _feasible(free.predicted_optimum)
    bound = fit_rsm(valid, responses, ["x", "y"], cfg.factors, "quadratic",
                    feasible=feasibility_check([CONSTRAINT], {"z": "2"}))
    assert _feasible(bound.predicted_optimum)


def test_no_feasible_observed_run(tmp_path, monkeypatch, capsys):
    cfg, matrix = _in_flight(tmp_path, constraints=("x < -1",))
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--response", "gain")
    assert "No observed run satisfies every constraint." in capsys.readouterr().out
    records = _run_optimization(matrix, cfg, cfg.out_directory)
    assert records[0]["predicted_optimum"] == {}
    html = _build_optimization(records, cfg)
    assert "No observed run satisfies every constraint." in html


# ---------------------------------------------------------------------------
# 5. One curvature degree of freedom
# ---------------------------------------------------------------------------

# Montgomery, Design and Analysis of Experiments, the 2^2 yield example with
# five centre points: time 30..40 min, temperature 150..160 degrees.
CORNERS = {(30, 150): 39.3, (40, 150): 40.9, (30, 160): 40.0, (40, 160): 41.5}
CENTRES = [40.3, 40.5, 40.7, 40.2, 40.6]
TIME = Factor("time", ["30", "40"], "continuous")
TEMP = Factor("temp", ["150", "160"], "continuous")


def _yield_runs(centre_temp=155):
    runs, y = [], {}
    for i, ((a, b), v) in enumerate(CORNERS.items(), 1):
        runs.append(_run(i, time=a, temp=b))
        y[i] = v
    for j, v in enumerate(CENTRES, len(runs) + 1):
        runs.append(_run(j, time=35, temp=centre_temp))
        y[j] = v
    return runs, y


def test_centre_points_give_one_curvature_term():
    """The textbook estimate of the summed squared coefficients is
    ybar_F - ybar_C = 40.425 - 40.46 = -0.035; the intercept is ybar_C and
    the main effects are half the textbook effects (1.55 and 0.65)."""
    runs, y = _yield_runs()
    model = fit_rsm(runs, y, ["time", "temp"], [TIME, TEMP], "quadratic")
    assert model.pooled_squares == ["time^2", "temp^2"]
    assert model.curvature_df == 1
    shown = model.reported_coefficients()
    assert shown["time^2+temp^2"] == pytest.approx(-0.035)
    assert "time^2" not in shown and "temp^2" not in shown
    assert shown["intercept"] == pytest.approx(40.46)
    assert shown["time"] == pytest.approx(0.775)
    assert shown["temp"] == pytest.approx(0.325)
    # Equal shares, so the separate coefficients predict as the pooled one.
    assert model.coefficients["time^2"] == pytest.approx(model.coefficients["temp^2"])
    # SS(pure quadratic) = nF nC (ybar_F - ybar_C)^2 / (nF + nC) = 0.0027:
    # the quadratic model's SS less the interaction model's.
    sst = sum((v - np.mean(list(y.values()))) ** 2 for v in y.values())
    lin = fit_rsm(runs, y, ["time", "temp"], [TIME, TEMP], "linear")
    ab = 0.25 * (39.3 - 40.9 - 40.0 + 41.5)  # the interaction coefficient
    ss_ab = 4 * ab ** 2  # its column is +-1 at the four corners
    ss_quad = (model.r_squared - lin.r_squared) * sst - ss_ab
    assert ss_quad == pytest.approx(4 * 5 * 0.035 ** 2 / 9, abs=1e-9)


def test_rounded_centre_is_still_one_curvature_term():
    """temp 1..12 is a whole-number factor: its centre is 6, coded -0.09,
    not 0, so the squares' columns differ by rounding only."""
    temp = Factor("temp", ["1", "12"], "continuous")
    runs, y = [], {}
    for i, ((a, b), v) in enumerate(CORNERS.items(), 1):
        runs.append(_run(i, time=a, temp=1 if b == 150 else 12))
        y[i] = v
    for j, v in enumerate(CENTRES, 5):
        runs.append(_run(j, time=35, temp=6))
        y[j] = v
    model = fit_rsm(runs, y, ["time", "temp"], [TIME, temp], "quadratic")
    assert model.pooled_squares == ["time^2", "temp^2"] and model.curvature_df == 1
    assert "time^2+temp^2" in model.reported_coefficients()


def test_centre_points_give_no_stationary_point_or_surface_optimum():
    runs, y = _yield_runs()
    model = fit_rsm(runs, y, ["time", "temp"], [TIME, TEMP], "quadratic")
    sp = characterize_stationary_point(model, ["time", "temp"], [TIME, TEMP])
    assert sp is not None and sp.nature == "not determined"
    assert sp.factor_order == [] and "not separately estimable" in sp.notes[0]
    opt = optimize_surface(model, ["time", "temp"], [TIME, TEMP])
    assert not opt["accepted"] and opt["optimal_settings"] == {}
    assert "not separately estimable" in str(opt["reason"])
    html = _stationary_point_html(sp)
    assert "not determined" in html and "not separately estimable" in html
    assert "<table" not in html


def test_two_levels_only_estimate_no_square():
    """A 2^4 without centre points: every square is the intercept's column."""
    names = list("ABCD")
    factors = [Factor(n, ["-1", "1"], "continuous", dtype="float") for n in names]
    runs, y = [], {}
    for i, signs in enumerate(np.ndindex(2, 2, 2, 2), 1):
        vals = {n: 2 * s - 1 for n, s in zip(names, signs)}
        runs.append(_run(i, **vals))
        y[i] = 10 + 2 * vals["A"] - vals["B"] + 0.5 * vals["A"] * vals["C"]
    model = fit_rsm(runs, y, names, factors, "quadratic")
    assert model.pooled_squares == [f"{n}^2" for n in names]
    assert model.curvature_df == 0
    assert model.coefficients["intercept"] == pytest.approx(10.0)
    assert not any("^2" in k for k in model.reported_coefficients())
    sp = characterize_stationary_point(model, names, factors)
    assert sp.nature == "not determined" and "none of the squared terms" in sp.notes[0]
    # A surface with no curvature still has a best corner in the box.
    opt = optimize_surface(model, names, factors)
    assert "not separately estimable" not in str(opt.get("reason", ""))
    assert opt["optimal_settings"]


def test_axial_points_estimate_each_square():
    cfg_factors = [Factor("x", ["-1", "1"], "continuous", dtype="float"),
                   Factor("w", ["-1", "1"], "continuous", dtype="float")]
    pts = [(-1, -1), (1, -1), (-1, 1), (1, 1), (-1.4, 0), (1.4, 0), (0, -1.4), (0, 1.4),
           (0, 0), (0, 0), (0, 0)]
    runs = [_run(i, x=a, w=b) for i, (a, b) in enumerate(pts, 1)]
    y = {r.run_id: 5 - float(r.factor_values["x"]) ** 2 - 2 * float(r.factor_values["w"]) ** 2
         for r in runs}
    model = fit_rsm(runs, y, ["x", "w"], cfg_factors, "quadratic")
    assert model.pooled_squares == [] and model.curvature_note() == ""
    assert model.reported_coefficients() == model.coefficients
    assert model.coefficients["w^2"] == pytest.approx(-2.0)
    sp = characterize_stationary_point(model, ["x", "w"], cfg_factors)
    assert sp.nature == "maximum" and sp.notes == []


def _yield_config(tmp_path):
    out = tmp_path / "results"
    cfg = {
        "factors": [{"name": "time", "type": "continuous", "levels": ["30", "40"]},
                    {"name": "temp", "type": "continuous", "levels": ["150", "160"]}],
        "responses": [{"name": "yield", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "replicate_center": 5,
                     "test_script": "", "out_directory": str(out)},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    matrix = generate_design(load_config(str(path)), seed=1)
    centres = iter(CENTRES)
    os.makedirs(out, exist_ok=True)
    for run in matrix.runs:
        key = (int(run.factor_values["time"]), int(run.factor_values["temp"]))
        value = CORNERS.get(key)
        value = next(centres) if value is None else value
        (out / f"run_{run.run_id}.json").write_text(json.dumps({"yield": value}))
    doe.cli._save_matrix(matrix, str(out))
    return str(path)


def test_cli_reports_one_curvature_term(tmp_path, monkeypatch, capsys):
    path = _yield_config(tmp_path)
    monkeypatch.setattr(sys, "argv", ["doe", "analyze", "--config", path,
                                      "--no-plots", "--no-report"])
    doe.cli.main()
    out = capsys.readouterr().out
    section = out.split("=== Stationary Point: yield ===")[1].split("\n\n")[0]
    assert "Nature          : not determined" in section
    assert "Note: The squared terms time^2, temp^2 are not separately estimable" in section
    assert "maximum" not in section and "Location" not in section
    monkeypatch.setattr(sys, "argv", ["doe", "optimize", "--config", path])
    doe.cli.main()
    out = capsys.readouterr().out
    assert "time^2+temp^2" in out and "-0.0350" in out
    assert "total curvature" in out and "centre above the corners" in out
    assert "concave" not in out


def test_optimize_note_without_any_square(tmp_path, monkeypatch, capsys):
    """2^4 without centre points: the squares are dropped from the listing
    and a note says the curvature is unknown."""
    out = tmp_path / "results"
    cfg = {
        "factors": [{"name": n, "type": "continuous", "levels": ["0", "1"]} for n in "ABCD"],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "test_script": "",
                     "out_directory": str(out)},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    matrix = generate_design(load_config(str(path)), seed=1)
    os.makedirs(out, exist_ok=True)
    for run in matrix.runs:
        v = {k: float(x) for k, x in run.factor_values.items()}
        value = 10 + 3 * v["A"] + v["B"] * v["C"] + 0.01 * run.run_id % 3
        (out / f"run_{run.run_id}.json").write_text(json.dumps({"y": value}))
    doe.cli._save_matrix(matrix, str(out))
    monkeypatch.setattr(sys, "argv", ["doe", "optimize", "--config", str(path)])
    doe.cli.main()
    text = capsys.readouterr().out
    quad = text.split("RSM Model (quadratic")[1].split("Predicted optimum")[0]
    assert "^2" not in quad.split("Note:")[0]
    assert "Note: The runs estimate none of the squared terms" in quad


# ---------------------------------------------------------------------------
# 6. A categorical factor is left out of the stationary point
# ---------------------------------------------------------------------------

def test_two_level_categorical_left_out_of_stationary_point():
    """y = x - x^2 + 5 fs + 2 x*fs: averaged over fs (coded 0) the surface
    is x - x^2, stationary at x = 0.5."""
    x = Factor("x", ["0", "10"], "continuous", dtype="float")
    fs = Factor("fs", ["ext4", "xfs"], "categorical")
    model = RSMModel("y", {"intercept": 0.0, "x": 1.0, "fs": 5.0, "x*fs": 2.0,
                           "x^2": -1.0}, 1.0, 1.0, {}, 0.0)
    sp = characterize_stationary_point(model, ["x", "fs"], [x, fs])
    assert sp.factor_order == ["x"] and "fs" not in sp.natural_location
    assert sp.coded_location["x"] == pytest.approx(0.5)
    assert sp.nature == "maximum"
    assert sp.notes == ["fs is categorical, so the point is located with it "
                        "averaged over its levels."]
    html = _stationary_point_html(sp)
    assert "fs is categorical" in html


def test_several_categoricals_note():
    x = Factor("x", ["0", "10"], "continuous", dtype="float")
    fs = Factor("fs", ["ext4", "xfs"], "categorical")
    sched = Factor("sched", ["a", "b", "c"], "categorical")
    model = RSMModel("y", {"intercept": 0.0, "x": 1.0, "x^2": -1.0}, 1.0, 1.0, {}, 0.0)
    sp = characterize_stationary_point(model, ["x", "fs", "sched"], [x, fs, sched])
    assert sp.notes == ["fs, sched are categorical, so the point is located with "
                        "them averaged over their levels."]


def test_cli_prints_stationary_point_note(tmp_path, monkeypatch, capsys):
    report = doe.models.AnalysisReport(results_by_response={})
    sp = StationaryPoint(
        nature="maximum", coded_location={"x": 0.5}, natural_location={"x": "7.5"},
        predicted_value=1.0, eigenvalues=[-2.0], eigenvectors=[[1.0]],
        factor_order=["x"], inside_design_region=True,
        notes=["fs is categorical, so the point is located with it averaged over its levels."])
    analysis = doe.models.ResponseAnalysis(
        response_name="y", effects=[], summary_stats={}, stationary_point=sp)
    report.results_by_response["y"] = analysis
    doe.cli._print_report(report)
    out = capsys.readouterr().out
    assert "  Note: fs is categorical" in out and "x                  = 7.5" in out


# ---------------------------------------------------------------------------
# 7. Orthogonal ordinal-trend contrasts
# ---------------------------------------------------------------------------

def _trend(levels, means, n=2, spread=0.5):
    factor = Factor("A", [str(v) for v in levels], "ordinal")
    runs, y, i = [], {}, 0
    for lv, m in zip(levels, means):
        for r in range(n):
            i += 1
            runs.append(_run(i, A=lv))
            y[i] = m + (spread if r % 2 else -spread)
    return _compute_ordinal_trends(runs, y, [factor], ["A"], "y")[0]


def test_three_equally_spaced_levels_textbook():
    """Contrasts (-1, 0, 1) and (1, -2, 1): SS_L = n (y3 - y1)^2 / 2 and
    SS_Q = n (y1 - 2 y2 + y3)^2 / 6, and with three levels they make up
    the whole between-levels sum of squares."""
    t = _trend([10, 20, 30], [4.0, 9.0, 10.0], n=3)
    assert t.linear_ss == pytest.approx(3 * 6.0 ** 2 / 2)
    assert t.quadratic_ss == pytest.approx(3 * (4 - 18 + 10) ** 2 / 6)
    assert t.r_squared_quadratic == pytest.approx(1.0)
    assert t.linear_coefficient == pytest.approx(6.0 / 20)  # per unit of A


def test_four_equally_spaced_levels_textbook():
    """Contrasts (-3, -1, 1, 3) and (1, -1, -1, 1), sums of squares 20 and 4."""
    means = [2.0, 7.0, 9.0, 9.5]
    t = _trend([1, 2, 3, 4], means)
    lin = -3 * means[0] - means[1] + means[2] + 3 * means[3]
    quad = means[0] - means[1] - means[2] + means[3]
    assert t.linear_ss == pytest.approx(2 * lin ** 2 / 20)
    assert t.quadratic_ss == pytest.approx(2 * quad ** 2 / 4)
    assert t.r_squared_quadratic <= 1.0


def test_unequal_spacing_and_counts_are_regression_sums_of_squares():
    """Levels 1, 2, 4, 8 with 1, 2, 3, 2 runs: the linear SS is the simple
    regression's on A, and linear + quadratic the quadratic regression's."""
    levels, counts = [1, 2, 4, 8], [1, 2, 3, 2]
    means = [3.0, 6.0, 8.0, 8.5]
    factor = Factor("A", [str(v) for v in levels], "ordinal")
    runs, y, i = [], {}, 0
    for lv, m, c in zip(levels, means, counts):
        for _ in range(c):
            i += 1
            runs.append(_run(i, A=lv))
            y[i] = m
    t = _compute_ordinal_trends(runs, y, [factor], ["A"], "y")[0]
    x = np.array([float(r.factor_values["A"]) for r in runs])
    v = np.array([y[r.run_id] for r in runs])
    sst = float(np.sum((v - v.mean()) ** 2))

    def ss_fit(deg):
        fitted = np.polyval(np.polyfit(x, v, deg), x)
        return sst - float(np.sum((v - fitted) ** 2))

    assert t.linear_ss == pytest.approx(ss_fit(1))
    assert t.linear_ss + t.quadratic_ss == pytest.approx(ss_fit(2))
    assert 0 < t.r_squared_quadratic <= 1.0


def test_non_numeric_ordinal_levels_use_positions():
    factor = Factor("A", ["high", "low", "mid"], "ordinal")
    runs = [_run(i, A=lv) for i, lv in enumerate(["high", "low", "mid"] * 2, 1)]
    y = {1: 3.0, 2: 1.0, 3: 2.0, 4: 3.0, 5: 1.0, 6: 2.0}
    t = _compute_ordinal_trends(runs, y, [factor], ["A"], "y")[0]
    assert t.r_squared_quadratic == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 8. The diagnostics plot is of the reported model
# ---------------------------------------------------------------------------

def test_diagnostics_plot_uses_the_quadratic_model(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    factors = [Factor("x", ["-1", "1"], "continuous", dtype="float"),
               Factor("w", ["-1", "1"], "continuous", dtype="float")]
    pts = [(-1, -1), (1, -1), (-1, 1), (1, 1), (-1.4, 0), (1.4, 0), (0, -1.4), (0, 1.4),
           (0, 0), (0, 0), (0, 0)]
    runs = [_run(i, x=a, w=b) for i, (a, b) in enumerate(pts, 1)]
    out = tmp_path / "res"
    os.makedirs(out)
    y = {}
    for r in runs:
        a, b = float(r.factor_values["x"]), float(r.factor_values["w"])
        y[r.run_id] = 5 - a * a - 2 * b * b + 0.1 * ((r.run_id * 7) % 5 - 2)
        (out / f"run_{r.run_id}.json").write_text(json.dumps({"y": y[r.run_id]}))
    cfg = doe.models.DOEConfig(
        factors=factors, fixed_factors={}, responses=[doe.models.ResponseVar(name="y")],
        block_count=1, test_script="", operation="central_composite",
        processed_directory=str(out), out_directory=str(out),
        runner=doe.models.RunnerConfig())
    matrix = DesignMatrix(runs=runs, factor_names=["x", "w"], operation="central_composite")
    seen = {}

    def fake_plot(diagnostics, path, title=""):
        seen["residuals"] = diagnostics.residuals
        seen["title"] = title

    monkeypatch.setattr(doe.analysis, "plot_diagnostics", fake_plot)
    report = analyze(matrix, cfg, results_dir=str(out))
    assert report.results_by_response["y"].model_adequacy.model_type == "quadratic"
    quad = fit_rsm(runs, y, ["x", "w"], factors, "quadratic")
    assert seen["residuals"] == pytest.approx(quad.diagnostics.residuals)
    assert "(quadratic)" in seen["title"]


# ---------------------------------------------------------------------------
# 15. Sensitivity's linear surrogate
# ---------------------------------------------------------------------------

def test_sensitivity_falls_back_to_linear(tmp_path, monkeypatch, capsys):
    """A 2^3 has 8 runs: too few for the 10-term quadratic, enough for the
    linear surrogate. y = 3A + B in coded units: S_A = 9/10, S_B = 1/10."""
    out = tmp_path / "results"
    cfg = {
        "factors": [{"name": n, "type": "continuous", "levels": ["0", "2"]} for n in "ABC"],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "test_script": "",
                     "out_directory": str(out)},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    matrix = generate_design(load_config(str(path)), seed=1)
    os.makedirs(out, exist_ok=True)
    for run in matrix.runs:
        a, b = (float(run.factor_values[n]) - 1 for n in "AB")
        (out / f"run_{run.run_id}.json").write_text(json.dumps({"y": 3 * a + b}))
    doe.cli._save_matrix(matrix, str(out))
    monkeypatch.setattr(sys, "argv", ["doe", "sensitivity", "--config", str(path),
                                      "--n-samples", "4096"])
    doe.cli.main()
    text = capsys.readouterr().out
    assert "Surrogate: linear" in text
    rows = {line.split()[0]: float(line.split()[1]) for line in text.splitlines()
            if line.strip() and line.split()[0] in ("A", "B", "C")}
    assert rows["A"] == pytest.approx(0.9, abs=0.03)
    assert rows["B"] == pytest.approx(0.1, abs=0.03)
    assert rows["C"] == pytest.approx(0.0, abs=0.01)


# ---------------------------------------------------------------------------
# 16. --resolution 6
# ---------------------------------------------------------------------------

def _word_length(matrix, n):
    """The shortest defining word, found by brute force over column sets."""
    cols = matrix[:, :n]
    for length in range(3, n + 1):
        for combo in combinations(range(n), length):
            prod = np.prod(cols[:, combo], axis=1)
            if np.all(prod == prod[0]):
                return length
    return None


@pytest.mark.parametrize("n_factors, runs", [
    # Box, Hunter and Hunter / Montgomery: 2^(6-1)_VI, 2^(7-1)_VII,
    # 2^(9-2)_VI, 2^(10-2)_VI, 2^(11-3)_VI and 2^(12-4)_VI.
    (6, 32), (7, 64), (9, 128), (10, 256), (11, 256), (12, 256), (13, 512), (15, 512),
])
def test_resolution_six_uses_the_fewest_runs(n_factors, runs):
    m = _fractional_factorial_matrix(n_factors, 6)
    assert m.shape == (runs, n_factors)
    word = shortest_word_length(m[:, :n_factors], start=3)
    assert word is not None and word >= 6
    if n_factors <= 12:
        assert _word_length(m, n_factors) >= 6


def test_resolution_columns_textbook_maxima():
    """The most factors at Resolution VI in 32, 64, 128 and 256 runs:
    6, 7, 9 and 12."""
    assert [k + len(_resolution_columns(k, 6)) for k in (5, 6, 7, 8)] == [6, 7, 9, 12]
    # Resolution VII: 2^(7-1) and 2^(8-1) are the largest in 64 and 128 runs.
    assert [k + len(_resolution_columns(k, 7)) for k in (6, 7)] == [7, 8]


def test_generate_resolution_six_on_eleven_factors(tmp_path):
    cfg = {
        "factors": [{"name": f"f{i}", "type": "continuous", "levels": ["0", "1"]}
                    for i in range(11)],
        "responses": [{"name": "y"}],
        "settings": {"operation": "fractional_factorial", "min_resolution": 6,
                     "test_script": "", "out_directory": str(tmp_path / "r")},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    matrix = generate_design(load_config(str(path)), seed=1)
    assert len(matrix.runs) == 256
