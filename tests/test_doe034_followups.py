# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-034 follow-ups: faults found after the five review slices merged.

Each test names its item (1 ... 10) in the follow-up list and fails on
0.8.20, except item 9's, which guards a fault main had already fixed.
Deterministic (seeded) and hermetic (all IO under tmp_path).
"""

from __future__ import annotations

import json
import os
import sys

import pytest

import doe.cli
from doe.analysis import analyze
from doe.calibrate import _residual_metrics
from doe.codegen import generate_script
from doe.compare import _load_session_runs, compare_sessions
from doe.config import load_config
from doe.design import _mixture_level, _mixture_settings, generate_design
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.optimize import recommend
from doe.rsm import (
    _decode_categorical, _encode_columns, _encode_factor_value, _factor_columns, fit_rsm,
)
from doe.trend import trend_sessions


def _cli(monkeypatch, capsys, argv):
    """Run ``doe ARGV``; return (status, stdout, stderr)."""
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    try:
        doe.cli.main()
        status = 0
    except SystemExit as exc:
        status = exc.code
    out, err = capsys.readouterr()
    return status, out, err


def _cfg(factors, operation="full_factorial", out="", **kw):
    return DOEConfig(factors=factors, fixed_factors={},
                     responses=[ResponseVar("y", optimize="maximize")],
                     block_count=1, test_script="", operation=operation,
                     processed_directory="", out_directory=out, **kw)


def _config_file(tmp_path, factors, operation="full_factorial", **settings):
    raw = {"factors": factors, "responses": [{"name": "y", "optimize": "maximize"}],
           "settings": {"operation": operation, "block_count": 1, "test_script": "",
                        "out_directory": str(tmp_path / "results"), **settings}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw))
    return str(path)


def _runs(rows):
    return [ExperimentRun(run_id=i + 1, block_id=1, factor_values=dict(row))
            for i, row in enumerate(rows)]


# ---------------------------------------------------------------------------
# 1: the RSM codes text levels in the config's order, as analyze does
# ---------------------------------------------------------------------------

MODE = Factor("mode", ["low", "high"], type="categorical")
X = Factor("x", ["0", "10"], type="continuous")
# y = 10 at low, 20 at high, +2 across x: main effect of mode = +10.
ROWS = [({"mode": "low", "x": "0"}, 10.0), ({"mode": "high", "x": "0"}, 20.0),
        ({"mode": "low", "x": "10"}, 12.0), ({"mode": "high", "x": "10"}, 22.0)]


def test_item1_rsm_coefficient_has_the_sign_of_the_main_effect(tmp_path):
    runs = _runs(r for r, _ in ROWS)
    y = {i + 1: v for i, (_, v) in enumerate(ROWS)}
    model = fit_rsm(runs, y, ["mode", "x"], [MODE, X], "linear")
    # Coded -1 at low, +1 at high: the coefficient is half of high - low.
    assert model.coefficients["mode"] == pytest.approx(5.0)
    assert _encode_factor_value("low", MODE) == -1.0
    assert _decode_categorical(1.0, MODE) == "high"

    # analyze prints the same sign for the main effect.
    cfg = _cfg([MODE, X])
    os.makedirs(tmp_path / "r")
    for rid, v in y.items():
        (tmp_path / "r" / f"run_{rid}.json").write_text(json.dumps({"y": v}))
    report = analyze(DesignMatrix(runs, ["mode", "x"], "full_factorial"), cfg,
                     results_dir=str(tmp_path / "r"), no_plots=True, fit_rsm=False)
    effect = next(e for e in report.results_by_response["y"].effects
                  if e.factor_name == "mode")
    assert effect.main_effect == pytest.approx(10.0)


def test_item1_indicator_columns_follow_the_config_order():
    sched = Factor("sched", ["none", "bfq", "mq-deadline"], type="categorical")
    # The first level the config lists has no column (alphabetically: bfq).
    assert _factor_columns(sched) == ["sched[bfq]", "sched[mq-deadline]"]
    assert _encode_columns("none", sched) == [-1.0, -1.0]
    assert _encode_columns("bfq", sched) == [1.0, 0.0]
    assert _decode_categorical(-1.0, sched) == "none"


# ---------------------------------------------------------------------------
# 2: compare and trend take text levels in the config's order
# ---------------------------------------------------------------------------

def _session(directory, factor_names, rows, shift):
    os.makedirs(directory, exist_ok=True)
    matrix = {"factor_names": factor_names, "operation": "full_factorial",
              "runs": [{"run_id": i + 1, "block_id": 1, "factor_values": fv}
                       for i, (fv, _) in enumerate(rows)]}
    with open(os.path.join(directory, "design_matrix.json"), "w") as fh:
        json.dump(matrix, fh)
    for i, (fv, v) in enumerate(rows):
        bump = shift if fv["mode"] == "high" else 0.0
        with open(os.path.join(directory, f"run_{i + 1}.json"), "w") as fh:
            json.dump({"y": v + bump}, fh)


def test_item2_compare_effects_have_the_sign_analyze_prints(tmp_path):
    cfg = _cfg([MODE, X])
    base, cand = str(tmp_path / "base"), str(tmp_path / "cand")
    _session(base, ["mode", "x"], ROWS, 0.0)
    _session(cand, ["mode", "x"], ROWS, 4.0)        # high gains 4 more
    rc = compare_sessions(cfg, base, cand).responses[0]
    delta = next(d for d in rc.effect_deltas if d.factor_name == "mode")
    assert (delta.baseline_effect, delta.candidate_effect) == (
        pytest.approx(10.0), pytest.approx(14.0))
    slope = {name: shift for name, shift, _ in rc.decomposition.slope_shifts}
    assert slope["mode"] == pytest.approx(4.0)      # the effect grew by 14 - 10


def test_item2_trend_slope_drift_has_the_same_sign(tmp_path):
    cfg = _cfg([MODE, X])
    dirs = [str(tmp_path / f"s{i}") for i in range(3)]
    for i, d in enumerate(dirs):
        _session(d, ["mode", "x"], ROWS, 4.0 * i)
    tr = trend_sessions(cfg, dirs).responses[0]
    drift = {e.factor_name: e.slope_drift_per_session for e in tr.slope_drift}
    assert drift["mode"] > 0


# ---------------------------------------------------------------------------
# 3: a session without design_matrix.json is not paired by a random design
# ---------------------------------------------------------------------------

def test_item3_no_matrix_anywhere_is_refused(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _cfg([X, Factor("z", ["0", "1"], type="continuous")])
    os.makedirs(tmp_path / "old")
    with pytest.raises(ValueError, match="No design_matrix.json in .*old"):
        _load_session_runs(cfg, str(tmp_path / "old"))


def test_item3_falls_back_to_the_saved_design(tmp_path, capsys):
    out = str(tmp_path / "results")
    cfg = _cfg([X, Factor("z", ["0", "1"], type="continuous")], out=out)
    matrix = generate_design(cfg, seed=5)
    doe.cli._save_matrix(matrix, out)
    os.makedirs(tmp_path / "old")
    runs = _load_session_runs(cfg, str(tmp_path / "old"))
    assert [(r.run_id, r.factor_values) for r in runs] == [
        (r.run_id, r.factor_values) for r in matrix.runs]
    assert "using the design saved in" in capsys.readouterr().err


def test_item3_compare_cli_says_error_without_a_matrix(tmp_path, monkeypatch, capsys):
    cfg_path = _config_file(tmp_path, [{"name": "x", "type": "continuous", "levels": ["0", "1"]}])
    for d in ("a", "b"):
        os.makedirs(tmp_path / d)
    status, _, err = _cli(monkeypatch, capsys, ["compare", "--config", cfg_path,
                                                "--baseline", str(tmp_path / "a"),
                                                "--candidate", str(tmp_path / "b")])
    assert status == 1
    assert "Error: No design_matrix.json" in err


# ---------------------------------------------------------------------------
# 4: sensitivity includes categorical factors
# ---------------------------------------------------------------------------

def test_item4_sensitivity_samples_a_categorical_factor(tmp_path, monkeypatch, capsys):
    cfg_path = _config_file(tmp_path, [
        {"name": "x", "type": "continuous", "levels": ["0", "10"]},
        {"name": "s", "type": "categorical", "levels": ["a", "b", "c"]},
    ])
    cfg = load_config(cfg_path, strict=False)
    matrix = generate_design(cfg, seed=1)
    out = cfg.out_directory
    doe.cli._save_matrix(matrix, out)
    effect = {"a": 0.0, "b": 30.0, "c": 60.0}
    for run in matrix.runs:
        y = 0.1 * float(run.factor_values["x"]) + effect[run.factor_values["s"]] + 0.01 * run.run_id
        with open(os.path.join(out, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"y": y}, fh)
    csv_path = str(tmp_path / "sobol.csv")
    status, text, _ = _cli(monkeypatch, capsys, ["sensitivity", "--config", cfg_path,
                                                 "--n-samples", "256", "--csv", csv_path])
    assert status == 0
    assert "Sampled uniformly over their levels: s" in text
    rows = {line.split(",")[1]: float(line.split(",")[2])
            for line in open(csv_path).read().splitlines()[1:]}
    assert set(rows) == {"x", "s"}
    assert rows["s"] > 0.9 > rows["x"]


def test_item4_no_factor_with_two_settings_is_refused(tmp_path, monkeypatch, capsys):
    cfg = _cfg([Factor("x", ["5", "5"], type="continuous")])
    matrix = DesignMatrix(_runs([{"x": "5"}, {"x": "5"}]), ["x"], "full_factorial")
    args = type("Args", (), {"response": None, "partial": False, "n_samples": 64,
                             "seed": 1, "csv": None, "html": None})()
    with pytest.raises(doe.cli.CommandError, match="no factors with more than one setting"):
        doe.cli._handle_sensitivity(matrix, cfg, str(tmp_path), args)


# ---------------------------------------------------------------------------
# 5: an out-of-range whole number is named as a value, not as a type
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("edit, message", [
    (("settings", "replicate_center", -3), "settings.replicate_center must be 0 or more, not -3"),
    (("adaptive", "batch_size", 0), "adaptive.batch_size must be 1 or more, not 0"),
    (("adaptive", "batch_size", "4"), 'adaptive.batch_size must be a whole number, not a string ("4")'),
])
def test_item5_range_message_names_the_value(tmp_path, edit, message):
    section, key, value = edit
    raw = {"factors": [{"name": "x", "type": "continuous", "levels": ["0", "1"]}],
           "responses": [{"name": "y"}], "settings": {"operation": "full_factorial"},
           "adaptive": {}}
    raw[section][key] = value
    path = tmp_path / "c.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError) as info:
        load_config(str(path))
    assert str(info.value) == message


# ---------------------------------------------------------------------------
# 6: calibrate with a simulator that does not return a dict
# ---------------------------------------------------------------------------

def test_item6_calibrate_non_dict_is_an_error_line(tmp_path, monkeypatch, capsys):
    cfg_path = _config_file(tmp_path, [{"name": "x", "type": "continuous", "levels": ["0", "1"]}])
    cfg = load_config(cfg_path, strict=False)
    matrix = generate_design(cfg, seed=1)
    doe.cli._save_matrix(matrix, cfg.out_directory)
    for run in matrix.runs:
        with open(os.path.join(cfg.out_directory, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"y": 1.5}, fh)
    (tmp_path / "sim.py").write_text("def simulate(factors, *, k=1.0):\n    return 5.0\n")
    status, _, err = _cli(monkeypatch, capsys, [
        "calibrate", "--config", cfg_path, "--func", f"{tmp_path / 'sim.py'}:simulate",
        "--params", "k:0:2"])
    assert status == 1
    assert "Error: Simulator returned float; expected dict" in err
    assert "Traceback" not in err


def test_item6_a_later_non_dict_counts_as_a_failed_run():
    runs = _runs([{"x": "0"}])
    rmse, per = _residual_metrics(lambda f, **k: 5.0, runs, {1: {"y": 1.0}}, ["y"],
                                  {"k": 1.0}, {})
    assert rmse == float("inf") and per == {"y": float("inf")}


# ---------------------------------------------------------------------------
# 7: the runner's progress line counts within the batch
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fmt", ["sh", "py"])
def test_item7_progress_line_of_a_next_batch(tmp_path, fmt):
    cfg = _cfg([X], out=str(tmp_path / "out"))
    runs = [ExperimentRun(run_id=rid, block_id=1, factor_values={"x": str(rid)})
            for rid in (9, 10, 11)]
    path = str(tmp_path / f"run.{fmt}")
    generate_script(DesignMatrix(runs, ["x"], "full_factorial"), cfg, path, format=fmt)
    text = open(path).read()
    assert "/ 3" not in text
    if fmt == "sh":
        assert "=== Run 9 (1 of 3) already complete, skipping ===" in text
        assert "=== Run 11 (3 of 3, Block 1) ===" in text
    else:
        assert "=== Run {run_id} ({position} of 3) already complete" in text
        assert "enumerate(RUNS, start=1)" in text


# ---------------------------------------------------------------------------
# 8: doe info keeps the constraints note off stdout
# ---------------------------------------------------------------------------

def test_item8_info_sends_the_constraints_note_to_stderr(tmp_path, monkeypatch, capsys):
    cfg_path = _config_file(tmp_path, [
        {"name": "x", "type": "continuous", "levels": ["0", "10"]},
        {"name": "z", "type": "continuous", "levels": ["0", "10"]},
    ])
    raw = json.loads(open(cfg_path).read())
    raw["constraints"] = ["x + z <= 10"]
    open(cfg_path, "w").write(json.dumps(raw))
    status, out, err = _cli(monkeypatch, capsys, ["info", "--config", cfg_path, "--seed", "1"])
    assert status == 0
    assert "Constraints removed" not in out
    assert "Constraints removed 1/4 runs" in err


# ---------------------------------------------------------------------------
# 9: fewer runs than mixture components (main already right: guard)
# ---------------------------------------------------------------------------

def test_item9_two_runs_three_components_has_no_optimum(tmp_path, capsys):
    factors = [Factor(n, ["0", "100"], type="continuous", dtype="float") for n in "ABC"]
    cfg = _cfg(factors, "mixture_simplex_centroid", out=str(tmp_path))
    runs = _runs([{"A": "50", "B": "50", "C": "0"}, {"A": "0", "B": "50", "C": "50"}])
    for run, y in zip(runs, (8.0, 12.0)):
        (tmp_path / f"run_{run.run_id}.json").write_text(json.dumps({"y": y}))
    recommend(DesignMatrix(runs, ["A", "B", "C"], "mixture_simplex_centroid"), cfg,
              results_dir=str(tmp_path), response_name="y")
    out = capsys.readouterr().out
    assert "Mixture optimum not found" in out
    assert "Mixture optimum (" not in out


# ---------------------------------------------------------------------------
# 10: one conversion from a proportion to a component setting
# ---------------------------------------------------------------------------

def test_item10_mixture_settings_is_mixture_level():
    factors = [Factor("A", ["10", "60"]), Factor("B", ["0", "100"]), Factor("C", ["p", "q"])]
    cfg = _cfg(factors, "mixture_simplex_centroid")
    shares = [0.2, 1 / 3, 0.4666666]
    assert _mixture_settings(cfg, shares) == {
        f.name: _mixture_level(f, s) for f, s in zip(factors, shares)}
    assert _mixture_settings(cfg, shares) == {"A": "20", "B": "33.3333", "C": "0.4667"}
