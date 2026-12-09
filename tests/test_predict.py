# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""``doe predict``: the fitted model's value, with intervals (shared_tools DOE-006).

The statistical checks simulate a known quadratic with known noise and
count how often the intervals cover what they claim to: a fresh run for the
prediction interval, the true mean for the confidence interval. A mutation
test drops the leverage term from the prediction interval and shows the
coverage check then fails.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import doe.cli
import doe.optimize
import doe.predict
from doe.models import DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.design import generate_design
from doe.optimize import choose_model, recommend
from doe.predict import (
    PredictError, Predictor, axis_values, centre, format_setting, plan_points,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

A_LEVELS = ("0", "10")
B_LEVELS = ("100", "200")


def _ccd_config() -> DOEConfig:
    """A face-centred central composite design over two continuous factors."""
    return DOEConfig(
        factors=[
            Factor(name="A", levels=list(A_LEVELS), type="continuous", dtype="float"),
            Factor(name="B", levels=list(B_LEVELS), type="continuous", dtype="float"),
        ],
        fixed_factors={},
        responses=[ResponseVar(name="y", optimize="maximize")],
        block_count=1,
        test_script="",
        operation="central_composite",
        processed_directory="",
        out_directory="results",
    )


def _coded(run_or_settings: dict[str, object]) -> tuple[float, float]:
    a = (float(run_or_settings["A"]) - 5.0) / 5.0
    b = (float(run_or_settings["B"]) - 150.0) / 50.0
    return a, b


def _truth(settings: dict[str, object]) -> float:
    """The mean response: a quadratic in coded units."""
    a, b = _coded(settings)
    return 50.0 + 4.0 * a - 3.0 * b + 2.0 * a * b - 6.0 * a * a - 2.5 * b * b


SIGMA = 1.0

# Points to check coverage at: two corners, an edge, the centre, an interior
# point, and one outside the design (an extrapolation, where the leverage
# term matters most).
COVERAGE_POINTS = [
    {"A": 0.0, "B": 100.0},
    {"A": 10.0, "B": 200.0},
    {"A": 10.0, "B": 150.0},
    {"A": 5.0, "B": 150.0},
    {"A": 7.5, "B": 125.0},
    {"A": 12.0, "B": 220.0},
]


def _coverage(replicates: int = 600, seed: int = 20261209) -> tuple[float, float]:
    """How often the 95% prediction interval holds a fresh run, and the 95%
    confidence interval the true mean, over many simulated experiments."""
    cfg = _ccd_config()
    matrix = generate_design(cfg, seed=1)
    runs = matrix.runs
    means = np.array([_truth(r.factor_values) for r in runs])
    rng = np.random.default_rng(seed)
    pi_hits = ci_hits = total = 0
    for _ in range(replicates):
        y = means + rng.normal(0.0, SIGMA, size=len(runs))
        responses = {r.run_id: float(v) for r, v in zip(runs, y)}
        predictor = Predictor(runs, responses, matrix.factor_names, cfg.factors)
        assert predictor.label == "quadratic"
        for point in COVERAGE_POINTS:
            p = predictor.predict(point, 0.95)
            assert p.prediction_interval is not None and p.confidence_interval is not None
            fresh = _truth(point) + rng.normal(0.0, SIGMA)
            pi_hits += p.prediction_interval[0] <= fresh <= p.prediction_interval[1]
            ci_hits += p.confidence_interval[0] <= _truth(point) <= p.confidence_interval[1]
            total += 1
    return pi_hits / total, ci_hits / total


# 600 experiments x 6 points: the standard error of a 95% coverage is about
# 0.004 if the points were independent, and somewhat more as they are not.
COVERAGE_BAND = (0.93, 0.97)


# ---------------------------------------------------------------------------
# The intervals mean what they say
# ---------------------------------------------------------------------------

def test_prediction_interval_covers_fresh_runs_about_95_percent():
    pi, ci = _coverage()
    assert COVERAGE_BAND[0] <= pi <= COVERAGE_BAND[1], pi
    assert COVERAGE_BAND[0] <= ci <= COVERAGE_BAND[1], ci


def test_mutation_without_the_leverage_term_the_coverage_check_fails():
    """Drop the leverage from the prediction interval (√1 for √(1 + h)), as a
    careless formula would, and the coverage falls out of the band."""
    def no_leverage(t, s, leverage):
        return t * s, t * s * leverage ** 0.5

    with patch.object(doe.predict, "half_widths", no_leverage):
        pi, _ci = _coverage()
    assert pi < COVERAGE_BAND[0], pi


def test_values_match_the_fit_at_the_design_points():
    """At every run, the prediction is the fitted value of the model
    ``doe optimize`` uses, and its leverage is the run's own."""
    cfg = _ccd_config()
    matrix = generate_design(cfg, seed=1)
    rng = np.random.default_rng(7)
    responses = {r.run_id: _truth(r.factor_values) + float(rng.normal())
                 for r in matrix.runs}
    predictor = Predictor(matrix.runs, responses, matrix.factor_names, cfg.factors)
    model, label = choose_model(matrix.runs, responses, matrix.factor_names, cfg.factors)
    assert label == predictor.label == "quadratic"
    diag = model.diagnostics
    assert diag is not None
    for run, fitted, h in zip(matrix.runs, diag.fitted_values, diag.hat_matrix_diag):
        settings = {k: float(v) for k, v in run.factor_values.items()}
        p = predictor.predict(settings, 0.95)
        assert p.predicted == pytest.approx(fitted, rel=1e-12, abs=1e-9)
        assert p.leverage == pytest.approx(h, rel=1e-9)
        assert not p.extrapolation and not p.notes


def test_intervals_widen_with_the_level_and_nest():
    cfg = _ccd_config()
    matrix = generate_design(cfg, seed=1)
    responses = {r.run_id: _truth(r.factor_values) + (r.run_id % 3) for r in matrix.runs}
    predictor = Predictor(matrix.runs, responses, matrix.factor_names, cfg.factors)
    p90 = predictor.predict({"A": 3.0, "B": 170.0}, 0.90)
    p99 = predictor.predict({"A": 3.0, "B": 170.0}, 0.99)
    for p in (p90, p99):
        assert p.prediction_interval and p.confidence_interval
        assert p.prediction_interval[0] < p.confidence_interval[0] < p.predicted
        assert p.predicted < p.confidence_interval[1] < p.prediction_interval[1]
    assert p99.prediction_interval[0] < p90.prediction_interval[0]
    assert p99.prediction_interval[1] > p90.prediction_interval[1]


# ---------------------------------------------------------------------------
# The model is the one doe optimize uses
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("curved, expected", [(True, "quadratic"), (False, "linear")])
def test_same_model_as_doe_optimize(tmp_path, capsys, curved, expected):
    cfg = _ccd_config()
    matrix = generate_design(cfg, seed=1)
    rng = np.random.default_rng(3)
    responses = {}
    for r in matrix.runs:
        a, b = _coded(r.factor_values)
        mean = _truth(r.factor_values) if curved else 50.0 + 4.0 * a - 3.0 * b
        responses[r.run_id] = mean + float(rng.normal(0.0, 2.0))
    os.makedirs(tmp_path / "res")
    for run_id, value in responses.items():
        (tmp_path / "res" / f"run_{run_id}.json").write_text(json.dumps({"y": value}))
    recommend(matrix, cfg, results_dir=str(tmp_path / "res"))
    printed = capsys.readouterr().out
    assert f"Predicted optimum (from {expected} model" in printed
    predictor = Predictor(matrix.runs, responses, matrix.factor_names, cfg.factors)
    assert predictor.label == expected


def test_choose_model_falls_back_to_linear_when_the_quadratic_fit_fails():
    cfg = _ccd_config()
    matrix = generate_design(cfg, seed=1)
    responses = {r.run_id: _truth(r.factor_values) for r in matrix.runs}
    original = doe.optimize.fit_rsm

    def fail_quadratic(*args, **kwargs):
        if kwargs.get("model_type") == "quadratic":
            raise np.linalg.LinAlgError("singular")
        return original(*args, **kwargs)

    with patch.object(doe.optimize, "fit_rsm", side_effect=fail_quadratic):
        _model, label = choose_model(matrix.runs, responses, matrix.factor_names, cfg.factors)
    assert label == "linear"


# ---------------------------------------------------------------------------
# Extrapolation, and what the runs cannot determine
# ---------------------------------------------------------------------------

def _runs(rows: list[dict[str, str]]) -> list[ExperimentRun]:
    return [ExperimentRun(run_id=i, block_id=1, factor_values=row)
            for i, row in enumerate(rows, 1)]


def test_a_point_outside_a_factors_range_is_flagged():
    cfg = _ccd_config()
    matrix = generate_design(cfg, seed=1)
    responses = {r.run_id: _truth(r.factor_values) + (r.run_id % 2) for r in matrix.runs}
    predictor = Predictor(matrix.runs, responses, matrix.factor_names, cfg.factors)
    p = predictor.predict({"A": 12.0, "B": 150.0}, 0.95)
    assert p.prediction_interval is not None
    assert p.extrapolation == ["A = 12 is outside the runs' range, 0 to 10"]


def test_a_point_beyond_every_run_inside_the_ranges_is_flagged():
    """An L-shaped design: the corner it leaves out is inside both factors'
    ranges but further from the runs than any run, which only the leverage
    shows."""
    factors = [Factor(name="A", levels=["0", "10"], type="continuous", dtype="float"),
               Factor(name="B", levels=["0", "10"], type="continuous", dtype="float")]
    rows = [{"A": a, "B": b} for a, b in
            [("0", "0"), ("0", "0"), ("10", "0"), ("10", "0"), ("0", "10"), ("0", "10")]]
    runs = _runs(rows)
    responses = {r.run_id: 1.0 + float(r.factor_values["A"]) + 0.1 * r.run_id for r in runs}
    predictor = Predictor(runs, responses, ["A", "B"], factors)
    assert predictor.label == "linear"
    inside = predictor.predict({"A": 2.0, "B": 2.0}, 0.95)
    assert not inside.extrapolation
    corner = predictor.predict({"A": 10.0, "B": 10.0}, 0.95)
    assert len(corner.extrapolation) == 1
    assert "further from the runs than any of them" in corner.extrapolation[0]


def test_a_categorical_level_no_run_used_is_flagged():
    factors = [Factor(name="A", levels=["0", "10"], type="continuous", dtype="float"),
               Factor(name="M", levels=["x", "y", "z"], type="categorical")]
    rows = [{"A": a, "M": m} for a in ("0", "10") for m in ("x", "y") for _ in (1, 2)]
    runs = _runs(rows)
    responses = {r.run_id: float(r.factor_values["A"]) + (r.factor_values["M"] == "y")
                 + 0.01 * r.run_id for r in runs}
    predictor = Predictor(runs, responses, ["A", "M"], factors)
    p = predictor.predict({"A": 5.0, "M": "z"}, 0.95)
    assert p.extrapolation == ["M = z is a level no run used"]
    assert not predictor.predict({"A": 5.0, "M": "x"}, 0.95).extrapolation


def test_a_point_the_runs_cannot_determine_has_no_interval():
    """A 2² factorial with centre points fitted quadratic: A² and B² are the
    same column, so a point with A² ≠ B² needs them apart."""
    factors = [Factor(name="A", levels=["-1", "1"], type="continuous", dtype="float"),
               Factor(name="B", levels=["-1", "1"], type="continuous", dtype="float")]
    rows = ([{"A": a, "B": b} for a in ("-1", "1") for b in ("-1", "1")]
            + [{"A": "0", "B": "0"}] * 3)
    runs = _runs(rows)
    curve = {1: 1.0, 2: 3.0, 3: 2.0, 4: 8.0, 5: 20.0, 6: 21.0, 7: 19.5}
    predictor = Predictor(runs, curve, ["A", "B"], factors)
    assert predictor.label == "quadratic"
    assert predictor.rank == 5 and predictor.residual_df == 2
    corner = predictor.predict({"A": 1.0, "B": 1.0}, 0.95)
    assert corner.prediction_interval is not None
    edge = predictor.predict({"A": 1.0, "B": 0.0}, 0.95)
    assert edge.prediction_interval is None and edge.confidence_interval is None
    assert edge.leverage is None
    assert "not determined by the data" in edge.notes[0]


def test_too_few_runs_for_an_interval():
    factors = [Factor(name="A", levels=["0", "1"], type="continuous", dtype="float"),
               Factor(name="B", levels=["0", "1"], type="continuous", dtype="float")]
    runs = _runs([{"A": "0", "B": "0"}, {"A": "1", "B": "0"}, {"A": "0", "B": "1"}])
    with pytest.raises(PredictError, match="too few runs for an interval.*at least 4"):
        Predictor(runs, {1: 1.0, 2: 2.0, 3: 3.0}, ["A", "B"], factors)


# ---------------------------------------------------------------------------
# Small pieces
# ---------------------------------------------------------------------------

def test_centre_and_axis_values():
    whole = Factor(name="n", levels=["1", "8"], type="continuous")
    real = Factor(name="r", levels=["0", "1"], type="continuous", dtype="float")
    cat = Factor(name="c", levels=["p", "q"], type="categorical")
    assert centre(whole) == 4.0           # 4.5, rounded to even
    assert centre(real) == 0.5
    assert centre(cat) is None
    assert axis_values(whole, 15) == [float(v) for v in range(1, 9)]
    assert axis_values(real, 3) == [0.0, 0.5, 1.0]
    assert axis_values(cat, 11) == ["p", "q"]


def test_format_setting():
    assert format_setting("read") == "read"
    assert format_setting(16.0) == "16"
    assert format_setting(0.000123456789) == "0.000123457"
    assert format_setting(2e20) == "2e+20"


def test_a_numeric_factor_typed_continuous_with_words_is_coded_by_its_levels():
    factors = [Factor(name="A", levels=["0", "10"], type="continuous", dtype="float"),
               Factor(name="W", levels=["lo", "hi"], type="continuous")]
    request = plan_points(["A", "W"], factors, ["A=3,W=hi"], None, 11, [])
    assert request.points == [{"A": 3.0, "W": "hi"}]
    with pytest.raises(PredictError, match="'mid' is not one of W's levels: lo, hi"):
        plan_points(["A", "W"], factors, ["A=3,W=mid"], None, 11, [])


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

def _write_experiment(tmp_path, factors, responses=("y",), operation="central_composite",
                      value=None, out="results"):
    """A config, its design matrix and a result file for every run."""
    cfg_dict = {
        "factors": factors,
        "responses": [{"name": n, "optimize": "maximize"} for n in responses],
        "settings": {"operation": operation, "block_count": 1, "test_script": "",
                     "out_directory": str(tmp_path / out)},
    }
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(cfg_dict))
    cfg = doe.cli.load_config(str(cfg_path))
    matrix = generate_design(cfg, seed=1)
    doe.cli._save_matrix(matrix, str(tmp_path / out))
    rng = np.random.default_rng(11)
    for run in matrix.runs:
        if value is None:
            data = {n: _truth(run.factor_values) + float(rng.normal()) for n in responses}
        else:
            data = value(run)
        (tmp_path / out / f"run_{run.run_id}.json").write_text(json.dumps(data))
    return str(cfg_path), matrix


AB_FACTORS = [{"name": "A", "type": "continuous", "levels": list(A_LEVELS), "dtype": "float"},
              {"name": "B", "type": "continuous", "levels": list(B_LEVELS), "dtype": "float"}]


def _predict(monkeypatch, capsys, argv):
    """Run ``doe predict``; return (exit status, stdout, stderr)."""
    monkeypatch.setattr(sys, "argv", ["doe", "predict"] + argv)
    try:
        doe.cli.main()
        status = 0
    except SystemExit as exc:
        status = exc.code
    out, err = capsys.readouterr()
    return status, out, err


def test_cli_at_points_text(tmp_path, monkeypatch, capsys):
    cfg, _ = _write_experiment(tmp_path, AB_FACTORS)
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--at", "A=5,B=150", "--at", "A=12", "--kind", "both"])
    assert status == 0, err
    lines = out.splitlines()
    assert lines[0] == "Prediction: y"
    assert lines[1].startswith("Model: quadratic (the model doe optimize uses), fitted to 16 runs")
    assert "Interval: 95% prediction interval, where one new run should land" in lines
    assert "Interval: 95% confidence interval, the mean response" in lines
    assert "Held: B = 150 (the middle of its range)" in lines
    header = next(line for line in lines if line.lstrip().startswith("A"))
    assert header.split() == ["A", "B", "predicted", "95%", "PI", "low", "95%", "PI", "high",
                              "95%", "CI", "low", "95%", "CI", "high"]
    assert "extrapolation [2]" in out
    assert "[2] A = 12 is outside the runs' range, 0 to 10" in lines


def test_cli_json_round_trip(tmp_path, monkeypatch, capsys):
    cfg, matrix = _write_experiment(tmp_path, AB_FACTORS)
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--at", "A=2.5,B=175", "--json", "--interval", "0.9"])
    assert status == 0, err
    data = json.loads(out)
    assert data["response"] == "y" and data["model"] == "quadratic"
    assert data["runs"] == 16 and data["residual_df"] == 10
    assert data["interval"]["level"] == 0.9 and data["interval"]["kind"] == "prediction"
    assert data["coding"] == {"A": {"type": "numeric", "low": 0, "high": 10},
                              "B": {"type": "numeric", "low": 100, "high": 200}}
    assert data["held"] == {} and data["grid"] == []
    (point,) = data["points"]
    assert point["settings"] == {"A": 2.5, "B": 175}
    assert "confidence_interval" not in point
    # The same numbers, at full precision, as the library gives.
    responses = {}
    for run in matrix.runs:
        result = json.loads((tmp_path / "results" / f"run_{run.run_id}.json").read_text())
        responses[run.run_id] = result["y"]
    loaded = doe.cli.load_config(cfg)
    predictor = Predictor(matrix.runs, responses, matrix.factor_names, loaded.factors)
    p = predictor.predict({"A": 2.5, "B": 175.0}, 0.9)
    assert point["predicted"] == p.predicted
    assert point["prediction_interval"] == list(p.prediction_interval)
    assert point["leverage"] == p.leverage
    assert data["coefficients"] == {t: float(b) for t, b in zip(predictor.terms, predictor.beta)}
    # The coefficients reproduce the prediction: a consumer can draw the
    # surface itself.
    a, b = (2.5 - 5) / 5, (175 - 150) / 50
    c = data["coefficients"]
    surface = (c["intercept"] + c["A"] * a + c["B"] * b + c["A*B"] * a * b
               + c["A^2"] * a * a + c["B^2"] * b * b)
    assert surface == pytest.approx(point["predicted"], rel=1e-12)


def test_cli_grid_shape_hold_and_json(tmp_path, monkeypatch, capsys):
    factors = AB_FACTORS + [{"name": "C", "type": "continuous", "levels": ["1", "8"]}]
    cfg, _ = _write_experiment(tmp_path, factors)
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--grid", "A,B", "--steps", "4", "--hold", "C=6", "--json",
        "--kind", "both"])
    assert status == 0, err
    data = json.loads(out)
    assert data["grid"] == ["A", "B"] and data["held"] == {"C": 6}
    settings = [p["settings"] for p in data["points"]]
    assert len(settings) == 16
    assert sorted({s["A"] for s in settings}) == pytest.approx([0, 10 / 3, 20 / 3, 10])
    assert sorted({s["B"] for s in settings}) == pytest.approx([100, 400 / 3, 500 / 3, 200])
    assert {s["C"] for s in settings} == {6}
    assert all(p["confidence_interval"] and p["prediction_interval"] for p in data["points"])
    # Held at the middle of its range by default; C is whole-number, so 4.5
    # is held at 4.
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--grid", "A,B", "--steps", "3"])
    assert status == 0, err
    assert "Held: C = 4 (the middle of its range)" in out
    rows = [line for line in out.splitlines() if line.strip()[:1].isdigit()]
    assert len(rows) == 9
    # A whole-number factor named between two whole numbers is predicted,
    # with a note.
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "C=4.5"])
    assert status == 0, err
    assert "[1] C takes whole numbers, so 4.5 is not a setting it can run" in out


def test_cli_grid_of_a_whole_number_factor_has_whole_numbers(tmp_path, monkeypatch, capsys):
    factors = [{"name": "N", "type": "continuous", "levels": ["1", "4"]},
               {"name": "A", "type": "continuous", "levels": list(A_LEVELS), "dtype": "float"}]
    cfg, _ = _write_experiment(
        tmp_path, factors,
        value=lambda run: {"y": float(run.factor_values["N"]) + float(run.factor_values["A"]) ** 2
                           + 0.01 * run.run_id})
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--grid", "N,A", "--steps", "11", "--json"])
    assert status == 0, err
    values = sorted({p["settings"]["N"] for p in json.loads(out)["points"]})
    assert values == [1, 2, 3, 4]


def test_cli_categorical_factor(tmp_path, monkeypatch, capsys):
    factors = [{"name": "A", "type": "continuous", "levels": list(A_LEVELS), "dtype": "float"},
               {"name": "M", "type": "categorical", "levels": ["read", "write"]}]
    cfg, _ = _write_experiment(
        tmp_path, factors, operation="full_factorial",
        value=lambda run: {"y": float(run.factor_values["A"])
                           + 3.0 * (run.factor_values["M"] == "write") + 0.1 * run.run_id})
    # A categorical factor has no middle, so a grid that holds it needs --hold.
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=5"])
    assert status == 1 and out == ""
    assert "M is categorical, so it has no middle" in err
    assert "--hold M=LEVEL (its levels: read, write)" in err
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--at", "A=5", "--hold", "M=write"])
    assert status == 0, err
    assert "Held: M = write" in out
    # On the grid, its axis is its levels.
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--grid", "M,A", "--steps", "2", "--json"])
    assert status == 0, err
    data = json.loads(out)
    assert [p["settings"]["M"] for p in data["points"]] == ["read", "read", "write", "write"]
    assert data["coding"]["M"] == {"type": "categorical", "levels": ["read", "write"]}


def test_cli_one_response_needs_no_response_flag_and_two_do(tmp_path, monkeypatch, capsys):
    cfg, _ = _write_experiment(tmp_path, AB_FACTORS, responses=("y", "z"))
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1"])
    assert status == 1 and out == ""
    assert "Error: the config has 2 responses (y, z): name one with --response" in err
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--at", "A=1", "--response", "z"])
    assert status == 0 and out.startswith("Prediction: z"), err


@pytest.mark.parametrize("argv, message", [
    (["--response", "nope", "--at", "A=1"],
     "there is no response 'nope' in the config (its responses: y)"),
    (["--at", "Q=1"], "--at 'Q=1': there is no factor 'Q' (the factors are: A, B)"),
    (["--at", "A=1,A=2"], "--at 'A=1,A=2' gives A twice"),
    (["--at", "A"], "--at 'A': each setting is written NAME=VALUE"),
    (["--at", "A="], "--at 'A=': each setting is written NAME=VALUE"),
    (["--at", "A=fast"], "'fast' is not a number, and A is numeric"),
    (["--at", "A=inf"], "'inf' is not a number, and A is numeric"),
    (["--grid", "A"], "--grid 'A': name two different factors, F1,F2"),
    (["--grid", "A,A"], "--grid 'A,A': name two different factors, F1,F2"),
    (["--grid", "A,Q"], "--grid 'A,Q': there is no factor 'Q'"),
    (["--grid", "A,B", "--hold", "A=1"], "A is on the grid, so it cannot be held too"),
    (["--grid", "A,B", "--steps", "1"], "--steps must be at least 2, not 1"),
    (["--at", "A=1", "--interval", "95"], "--interval must be between 0 and 1"),
    (["--at", "A=1", "--interval", "0"], "--interval must be between 0 and 1"),
])
def test_cli_errors(tmp_path, monkeypatch, capsys, argv, message):
    cfg, _ = _write_experiment(tmp_path, AB_FACTORS)
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg] + argv)
    assert status == 1
    assert out == ""
    assert err.startswith("Error: ") and message in err


def test_cli_needs_at_or_grid(tmp_path, monkeypatch, capsys):
    cfg, _ = _write_experiment(tmp_path, AB_FACTORS)
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg])
    assert status == 2 and "one of the arguments --at --grid is required" in err


def test_cli_missing_results_suggests_partial(tmp_path, monkeypatch, capsys):
    cfg, matrix = _write_experiment(tmp_path, AB_FACTORS)
    # Three corners: as many runs as the linear model has terms.
    corners = {("0", "100"), ("10", "100"), ("0", "200")}
    keep = set()
    for run in matrix.runs:
        corner = (run.factor_values["A"], run.factor_values["B"])
        if corner in corners:
            corners.discard(corner)
            keep.add(run.run_id)
    assert len(keep) == 3
    for run in matrix.runs:
        if run.run_id not in keep:
            os.remove(tmp_path / "results" / f"run_{run.run_id}.json")
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1"])
    assert status == 1 and out == ""
    assert "Missing result files" in err and "With --partial" in err
    # With --partial, three runs are too few for the linear model's interval.
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--at", "A=1", "--partial"])
    assert status == 1 and out == ""
    assert "Partial mode: analyzing 3/16" in err
    assert "too few runs for an interval: the linear model has 3 independent terms" in err
    # With --partial and nothing at all, the loader's own message.
    for run_id in keep:
        os.remove(tmp_path / "results" / f"run_{run_id}.json")
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", cfg, "--at", "A=1", "--partial"])
    assert status == 1 and "No result files found" in err


def test_cli_response_values(tmp_path, monkeypatch, capsys):
    """Blank values are skipped, a value that is no number is refused, and
    so is one that is not finite."""
    cfg, matrix = _write_experiment(tmp_path, AB_FACTORS)
    first = tmp_path / "results" / f"run_{matrix.runs[0].run_id}.json"
    first.write_text(json.dumps({"y": ""}))
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1", "--json"])
    assert status == 0, err
    assert json.loads(out)["runs"] == 15
    first.write_text(json.dumps({"y": "NaN"}))
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1"])
    assert status == 1 and "value for 'y' is nan, not a finite number" in err
    first.write_text(json.dumps({"y": "lots"}))
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1"])
    assert status == 1 and "Invalid value for response 'y'" in err
    for run in matrix.runs:
        (tmp_path / "results" / f"run_{run.run_id}.json").write_text(json.dumps({"other": 1}))
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1"])
    assert status == 1 and "no run in" in err and "has a value for 'y'" in err


def test_cli_exact_fit_says_so(tmp_path, monkeypatch, capsys):
    cfg, _ = _write_experiment(
        tmp_path, AB_FACTORS,
        value=lambda run: {"y": 2.0 * float(run.factor_values["A"]) + 1.0})
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=4"])
    assert status == 0, err
    assert "The runs fit the model exactly, so the intervals have no width beyond rounding." in out
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=4", "--json"])
    point = json.loads(out)["points"][0]
    low, high = point["prediction_interval"]
    assert high - low < 1e-9 and point["predicted"] == pytest.approx(9.0)


def test_cli_text_marks_a_point_with_no_interval(tmp_path, monkeypatch, capsys):
    factors = [{"name": "A", "type": "continuous", "levels": ["-1", "1"], "dtype": "float"},
               {"name": "B", "type": "continuous", "levels": ["-1", "1"], "dtype": "float"}]
    curve = {"-1,-1": 1.0, "-1,1": 3.0, "1,-1": 2.0, "1,1": 8.0}
    centres = iter([20.0, 21.0, 19.5])

    def value(run):
        key = f"{run.factor_values['A']},{run.factor_values['B']}"
        return {"y": curve[key] if key in curve else next(centres)}

    cfg_dict = {"factors": factors, "responses": [{"name": "y"}],
                "settings": {"operation": "full_factorial", "block_count": 1,
                             "test_script": "", "out_directory": str(tmp_path / "results"),
                             "replicate_center": 3}}
    (tmp_path / "config.json").write_text(json.dumps(cfg_dict))
    cfg = doe.cli.load_config(str(tmp_path / "config.json"))
    matrix = generate_design(cfg, seed=1)
    doe.cli._save_matrix(matrix, str(tmp_path / "results"))
    for run in matrix.runs:
        (tmp_path / "results" / f"run_{run.run_id}.json").write_text(json.dumps(value(run)))
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", str(tmp_path / "config.json"), "--at", "A=1,B=0", "--at", "A=1,B=1"])
    assert status == 0, err
    rows = [line.split() for line in out.splitlines() if line.lstrip().startswith("1 ")]
    assert rows[0][3:6] == ["-", "-", "note"]
    assert rows[1][3] != "-"
    assert "[1] the runs cannot tell apart the model terms" in out


def test_cli_json_is_json_alone_with_a_latest_session(tmp_path, monkeypatch, capsys):
    """``Using latest session`` goes to stderr, so stdout parses as JSON."""
    cfg, _ = _write_experiment(tmp_path, AB_FACTORS, out="results/s1")
    cfg_dict = json.loads(Path(cfg).read_text())
    cfg_dict["settings"]["out_directory"] = str(tmp_path / "results")
    Path(cfg).write_text(json.dumps(cfg_dict))
    os.symlink(tmp_path / "results" / "s1", tmp_path / "results" / "latest")
    status, out, err = _predict(monkeypatch, capsys, ["--config", cfg, "--at", "A=1", "--json"])
    assert status == 0, err
    assert "Using latest session" in err
    assert json.loads(out)["runs"] == 16


def test_cli_bad_config(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    status, out, err = _predict(monkeypatch, capsys, ["--config", str(bad), "--at", "A=1"])
    assert status == 1 and out == ""
    assert err.startswith("Error: invalid JSON in config file:")
    status, out, err = _predict(monkeypatch, capsys, [
        "--config", str(tmp_path / "missing.json"), "--at", "A=1"])
    assert status == 1 and out == "" and err.startswith("Error: ")

