# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-034 follow-ups: Taguchi S/N ratios (F58), a pasteable ``doe suggest``
config (F61), the definitive screening design with categorical factors
checked against Jones and Nachtsheim (2013), and an immediate refusal of a
fractional factorial that cannot fit in the run limit.
"""

from __future__ import annotations

import csv
import json
import math
import os
import time

import numpy as np
import pytest

from doe import design as design_mod
from doe.analysis import analyze, export_csv
from doe.cli import _print_signal_to_noise, main
from doe.conference import definitive_screening_matrix
from doe.config import load_config
from doe.design import (
    MAX_RUNS, _categorical_zero_signs, _dsd_with_categorical,
    _fractional_factorial_matrix, _min_fraction_exponent, generate_design,
)
from doe.models import DOEConfig, ExperimentRun, Factor, ResponseVar, SignalToNoise
from doe.report import _signal_to_noise_html, generate_report
from doe.taguchi import _ratio, compute_signal_to_noise, sn_type_for


def _cfg(operation, factors, responses, **kw):
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=responses,
                    block_count=1, test_script="", operation=operation,
                    processed_directory="", out_directory="")
    for key, value in kw.items():
        setattr(cfg, key, value)
    return cfg


def _two(name):
    return Factor(name=name, levels=["1", "2"], type="continuous")


def _write(rdir, values):
    os.makedirs(rdir, exist_ok=True)
    for rid, row in values.items():
        with open(os.path.join(rdir, f"run_{rid}.json"), "w") as fh:
            json.dump(row, fh)


# ---------------------------------------------------------------- S/N (F58)


def test_sn_ratios_match_hand_computed_values():
    # -10 log10((1 + 4 + 9) / 3) = -6.690; -10 log10((1 + 1/4) / 2) = 2.041;
    # ybar = 10, s^2 = 2: 10 log10(100 / 2) = 16.990.
    assert _ratio("smaller_the_better", [1, 2, 3])[0] == pytest.approx(-6.6901, abs=1e-4)
    assert _ratio("larger_the_better", [1, 2])[0] == pytest.approx(2.0412, abs=1e-4)
    assert _ratio("nominal_the_best", [9, 11])[0] == pytest.approx(16.9897, abs=1e-4)


@pytest.mark.parametrize("sn_type, values, why", [
    ("larger_the_better", [3.0, 0.0], "above 0"),
    ("larger_the_better", [-1.0, 2.0], "above 0"),
    ("nominal_the_best", [5.0], "two replicates"),
    ("nominal_the_best", [5.0, 5.0], "identical"),
    ("nominal_the_best", [-1.0, 1.0], "mean is 0"),
    ("smaller_the_better", [0.0, 0.0], "every value is 0"),
])
def test_sn_ratio_refusals(sn_type, values, why):
    sn, reason = _ratio(sn_type, values)
    assert sn is None and why in reason


def test_sn_response_table_takes_text_levels_in_config_order():
    # The response table orders a categorical factor's text levels as the
    # config lists them (analysis._level_order), like the rest of analyze:
    # "low" before "high", not alphabetically.
    fac = Factor(name="Mode", levels=["low", "high"], type="categorical")
    runs = [ExperimentRun(run_id=i, block_id=1, factor_values={"Mode": lv})
            for i, lv in enumerate(["low", "low", "high", "high"], start=1)]
    sn = compute_signal_to_noise(runs, {1: 1.0, 2: 2.0, 3: 3.0, 4: 4.0},
                                 ["Mode"], [fac], "smaller_the_better")
    assert list(sn.effects[0].level_means) == ["low", "high"]
    assert sn.effects[0].best_level == "low"


def test_sn_type_defaults_from_optimize_on_taguchi_only():
    assert sn_type_for(ResponseVar("y", optimize="maximize"), "taguchi") == "larger_the_better"
    assert sn_type_for(ResponseVar("y", optimize="minimize"), "taguchi") == "smaller_the_better"
    assert sn_type_for(ResponseVar("y"), "full_factorial") is None
    assert sn_type_for(ResponseVar("y", sn_ratio="nominal_the_best"),
                       "full_factorial") == "nominal_the_best"
    assert sn_type_for(ResponseVar("y", sn_ratio="none"), "taguchi") is None


def _taguchi_study(tmp_path, responses, values_for):
    cfg = _cfg("taguchi", [_two("A"), _two("B"), _two("C")], responses, block_count=2)
    matrix = generate_design(cfg, seed=3)
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: values_for(r) for r in matrix.runs})
    return cfg, matrix, rdir


def _base(run):
    return {"1": 10.0, "2": 20.0}[run.factor_values["A"]] + (
        2.0 if run.factor_values["B"] == "2" else 0.0)


def test_taguchi_analysis_reports_sn_ratios_and_response_table(tmp_path):
    responses = [ResponseVar("up", optimize="maximize"),
                 ResponseVar("down", optimize="minimize"),
                 ResponseVar("aim", sn_ratio="nominal_the_best")]

    def values(run):
        b = _base(run)
        spread = 0.1 if run.block_id == 1 else -0.1
        return {"up": b * (1 + spread), "down": b * (1 + spread),
                "aim": b + (1 if run.block_id == 1 else -1)}
    cfg, matrix, rdir = _taguchi_study(tmp_path, responses, values)
    report = analyze(matrix, cfg, results_dir=rdir, no_plots=True, fit_rsm=False)

    up = report.results_by_response["up"].signal_to_noise
    assert up.sn_type == "larger_the_better" and up.refusal is None
    assert len(up.settings) == 4 and all(s.n == 2 for s in up.settings)
    for s in up.settings:
        ys = [0.9 * _base(next(r for r in matrix.runs if r.run_id == s.run_ids[0])),
              1.1 * _base(next(r for r in matrix.runs if r.run_id == s.run_ids[0]))]
        assert s.sn == pytest.approx(-10 * math.log10(sum(1 / y ** 2 for y in ys) / 2))
    effects = {e.factor_name: e for e in up.effects}
    # A moves y from about 11 to 21, B by 2, C not at all (its column in
    # L4 is A x B, which the log picks up a little of).
    assert effects["A"].best_level == "2" and effects["A"].rank == 1
    assert effects["B"].rank == 2 and effects["C"].rank == 3
    assert effects["C"].delta < effects["B"].delta < effects["A"].delta
    a_means = effects["A"].level_means
    assert list(a_means) == ["1", "2"]
    assert effects["A"].delta == pytest.approx(a_means["2"] - a_means["1"])
    assert up.notes == []

    down = report.results_by_response["down"].signal_to_noise
    assert down.sn_type == "smaller_the_better"
    assert {e.factor_name: e for e in down.effects}["A"].best_level == "1"

    aim = report.results_by_response["aim"].signal_to_noise
    # ybar = b, s^2 = 2 for every setting: 10 log10(b^2 / 2).
    for s in aim.settings:
        assert s.std == pytest.approx(math.sqrt(2))
        assert s.sn == pytest.approx(10 * math.log10(s.mean ** 2 / 2))


def test_sn_refused_cleanly_and_analysis_goes_on(tmp_path):
    responses = [ResponseVar("up", optimize="maximize"),
                 ResponseVar("aim", sn_ratio="nominal_the_best")]
    cfg, matrix, rdir = _taguchi_study(
        tmp_path, responses, lambda r: {"up": _base(r) - 10.0, "aim": _base(r)})
    report = analyze(matrix, cfg, results_dir=rdir, no_plots=True, fit_rsm=False)
    up = report.results_by_response["up"]
    assert up.effects  # the main effects are still there
    assert "larger-the-better needs every value above 0" in up.signal_to_noise.refusal
    assert up.signal_to_noise.settings == [] and up.signal_to_noise.effects == []
    aim = report.results_by_response["aim"].signal_to_noise
    assert "identical" in aim.refusal


def test_nominal_the_best_without_replicates_is_refused(tmp_path):
    cfg = _cfg("taguchi", [_two("A"), _two("B"), _two("C")],
               [ResponseVar("aim", sn_ratio="nominal_the_best")])
    matrix = generate_design(cfg, seed=1)
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: {"aim": _base(r)} for r in matrix.runs})
    sn = analyze(matrix, cfg, results_dir=rdir, no_plots=True,
                 fit_rsm=False).results_by_response["aim"].signal_to_noise
    assert "at least two replicates" in sn.refusal and "block_count" in sn.refusal


def test_single_runs_get_a_note_and_other_designs_need_sn_ratio(tmp_path):
    runs = [ExperimentRun(i + 1, 1, {"A": a}) for i, a in enumerate(["1", "2"])]
    sn = compute_signal_to_noise(runs, {1: 2.0, 2: 4.0}, ["A"], [_two("A")],
                                 "larger_the_better")
    assert sn.notes and "run once" in sn.notes[0]
    assert sn.effects[0].best_level == "2"

    cfg = _cfg("full_factorial", [_two("A")], [ResponseVar("y"), ResponseVar(
        "z", sn_ratio="smaller_the_better")])
    matrix = generate_design(cfg, seed=1)
    rdir = str(tmp_path / "r")
    _write(rdir, {r.run_id: {"y": 1.0 + r.run_id, "z": 1.0 + r.run_id} for r in matrix.runs})
    report = analyze(matrix, cfg, results_dir=rdir, no_plots=True, fit_rsm=False)
    assert report.results_by_response["y"].signal_to_noise is None
    assert report.results_by_response["z"].signal_to_noise.sn_type == "smaller_the_better"


def test_sn_shown_in_console_csv_and_html(tmp_path, capsys):
    responses = [ResponseVar("up", optimize="maximize"),
                 ResponseVar("bad", optimize="maximize")]
    cfg, matrix, rdir = _taguchi_study(
        tmp_path, responses,
        lambda r: {"up": _base(r) + r.block_id, "bad": _base(r) - 21.0})
    report = analyze(matrix, cfg, results_dir=rdir, no_plots=True, fit_rsm=False)

    up = report.results_by_response["up"].signal_to_noise
    _print_signal_to_noise(up, "up")
    _print_signal_to_noise(report.results_by_response["bad"].signal_to_noise, "bad")
    single = SignalToNoise("smaller_the_better", "f", settings=up.settings,
                           effects=up.effects, notes=["one run each"])
    single.settings[0].std = None
    _print_signal_to_noise(single, "single")
    out = capsys.readouterr().out
    assert "=== Signal-to-Noise (larger-the-better, dB): up ===" in out
    assert "Response table" in out and "No larger-the-better S/N ratios" in out
    assert "Note: one run each" in out and "—" in out

    files = export_csv(report, str(tmp_path / "csv"))
    with open(tmp_path / "csv" / "sn_ratios_up.csv") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4 and float(rows[0]["sn_ratio_db"]) == pytest.approx(up.settings[0].sn)
    with open(tmp_path / "csv" / "sn_effects_up.csv") as fh:
        eff = list(csv.DictReader(fh))
    assert len(eff) == 6 and eff[0]["sn_type"] == "larger_the_better"
    assert not any("sn_ratios_bad" in f for f in files)

    html_text = _signal_to_noise_html(single)
    assert "Signal-to-Noise Ratios (smaller-the-better, dB)" in html_text
    assert "one run each" in html_text and "—" in html_text
    assert _signal_to_noise_html(None) == ""
    out_path = generate_report(matrix, cfg, results_dir=rdir,
                               output_path=str(tmp_path / "report.html"), no_plots=True)
    page = open(out_path, encoding="utf-8").read()
    assert "Signal-to-Noise Ratios (larger-the-better, dB)" in page
    assert "No larger-the-better S/N ratios" in page


def _config_file(tmp_path, response):
    raw = {"factors": [{"name": "A", "levels": ["1", "2"], "type": "continuous"}],
           "responses": [response], "settings": {"operation": "taguchi"}}
    path = tmp_path / "c.json"
    path.write_text(json.dumps(raw))
    return str(path)


def test_sn_ratio_config_key(tmp_path):
    cfg = load_config(_config_file(tmp_path, {"name": "y", "sn_ratio": "nominal_the_best"}),
                      strict=False)
    assert cfg.responses[0].sn_ratio == "nominal_the_best"
    with pytest.raises(ValueError, match="invalid sn_ratio='best'"):
        load_config(_config_file(tmp_path, {"name": "y", "sn_ratio": "best"}), strict=False)
    with pytest.raises(ValueError, match="'sn_ratio' must be a string"):
        load_config(_config_file(tmp_path, {"name": "y", "sn_ratio": 3}), strict=False)


# ---------------------------------------------------------------- suggest (F61)


@pytest.mark.parametrize("argv", [
    ["--factors", "3", "--budget", "20", "--goal", "response_surface"],
    ["--factors", "6", "--budget", "20", "--goal", "screening"],
    ["--factors", "4", "--categorical", "1", "--budget", "30", "--goal", "optimization"],
    ["--factors", "3", "--categorical", "1", "--budget", "20", "--goal", "response_surface"],
])
def test_suggest_prints_a_config_that_loads_and_generates(tmp_path, capsys, monkeypatch, argv):
    monkeypatch.setattr("sys.argv", ["doe", "suggest", *argv])
    main()
    out = capsys.readouterr().out
    assert "..." not in out
    text = out[out.index("\n{") + 1:]
    raw = json.loads(text)
    settings = raw["settings"]
    assert "block_count" in settings and "replicate_center" in settings
    assert not any(k.startswith("_") for k in raw)
    path = tmp_path / "config.json"
    path.write_text(text)
    cfg = load_config(str(path), strict=False)
    matrix = generate_design(cfg, seed=1)
    estimated = int(out.split("estimated runs   :")[1].split()[0])
    assert len(matrix.runs) == estimated


def test_init_writes_the_same_settings_suggest_prints(tmp_path, capsys, monkeypatch):
    argv = ["--factors", "5", "--budget", "40", "--goal", "screening"]
    monkeypatch.setattr("sys.argv", ["doe", "suggest", *argv])
    main()
    out = capsys.readouterr().out
    printed = json.loads(out[out.index("\n{") + 1:])
    monkeypatch.setattr("sys.argv", ["doe", "init", *argv, "--output-dir", str(tmp_path)])
    main()
    written = json.loads((tmp_path / "config.json").read_text())
    assert written["_help"].startswith("Bootstrapped by 'doe init")
    assert {k: v for k, v in written["settings"].items() if not k.startswith("_")} \
        == printed["settings"]
    assert written["factors"][0]["name"] == printed["factors"][0]["name"]


# ---------------------------------------------------------------- DSD + categorical


# daewr::DefScreen (Lawson), which tabulates Jones and Nachtsheim's (2013)
# DSD-augment designs: 4 continuous factors and 2 categorical, the
# conference half; the fold-over is its negative. Their inner product of
# the two categorical columns is -2.
_DAEWR_4_2 = np.array([
    [0, 1, 1, 1, 1, 1], [1, 0, -1, 1, 1, -1], [1, -1, 0, -1, 1, 1],
    [1, 1, -1, 0, -1, 1], [1, 1, 1, -1, 1, -1], [1, -1, 1, 1, -1, 1],
    [0, 0, 0, 0, -1, -1]])


def _second_order(d, n_cont):
    k = d.shape[1]
    cols = [d[:, a] * d[:, b] for a in range(k) for b in range(a, k)
            if not (a == b and a >= n_cont)]
    return np.column_stack(cols)


@pytest.mark.parametrize("m, c", [(4, 1), (4, 2), (4, 3), (5, 4), (6, 4), (7, 2), (8, 2)])
def test_dsd_categorical_matches_jones_nachtsheim_run_counts_and_properties(m, c):
    d = _dsd_with_categorical(definitive_screening_matrix(m + c), list(range(m, m + c)))
    # DSD-augment: the m + c factor DSD's runs plus one (two centre runs).
    assert len(d) == len(definitive_screening_matrix(m + c)) + 1
    assert set(np.unique(d[:, m:])) == {-1.0, 1.0}
    assert not (d[:, m:].sum(axis=0)).any()
    # Main effects orthogonal to every 2FI and squared term (the fold-over),
    # continuous main effects orthogonal to each other.
    assert not (d.T @ _second_order(d, m)).any()
    gram = d.T @ d
    assert not (gram[:m, :m] - np.diag(np.diag(gram[:m, :m]))).any()
    assert np.all(np.abs(gram[:m, m:]) <= 2)


def test_dsd_categorical_columns_correlate_no_more_than_the_published_design():
    d = _dsd_with_categorical(definitive_screening_matrix(6), [4, 5])
    published = np.vstack([_DAEWR_4_2, -_DAEWR_4_2])
    assert len(d) == len(published) == 14
    assert abs((published.T @ published)[4, 5]) == 2
    # Before the signs were chosen this was 6 (6 / 14 = 0.43 correlation).
    assert abs((d.T @ d)[4, 5]) == 2


def test_categorical_zero_signs_flip_signs_past_twelve_columns():
    # Every off-diagonal entry +1: with all signs +1 every pair is bad
    # (bracket +2); single flips make every bracket -2 or 0.
    c = np.ones((14, 14)) - np.eye(14)
    cols = list(range(14))
    signs = _categorical_zero_signs(c, cols, {j: j for j in cols})
    assert any(v < 0 for v in signs.values())
    assert not any(signs[j] + signs[k] > 0 for j in cols for k in cols if j < k)


def test_categorical_zero_signs_greedy_search_for_many_columns():
    c = definitive_screening_matrix(20)[:20]
    cols = list(range(2, 20))
    zero_row = {j: int(np.flatnonzero(c[:, j] == 0)[0]) for j in cols}
    signs = _categorical_zero_signs(c, cols, zero_row)
    assert set(signs) == set(cols)
    d = _dsd_with_categorical(definitive_screening_matrix(20), cols)
    gram = d.T @ d
    assert np.abs(gram[2:, 2:][np.triu_indices(18, 1)]).max() == 2


# ---------------------------------------------------------------- fractional factorial limit


@pytest.mark.parametrize("n, res, exponent", [
    (7, 3, 3),     # 2^(7-4) Resolution III, 8 runs
    (8, 4, 4),     # 2^(8-4) Resolution IV, 16 runs
    (11, 5, 7),    # 2^(11-4) Resolution V, 128 runs
    (6, 6, 5),     # Resolution n: the half fraction
    (5, 9, 5),     # above n: the full factorial
    (18, 17, 17),  # one word of 17 or 18 letters at most
    (4, 0, 2),
])
def test_griesmer_bound_on_fraction_size(n, res, exponent):
    assert _min_fraction_exponent(n, res) == exponent


def test_impossible_fraction_is_refused_at_once(monkeypatch):
    import pyDOE3
    monkeypatch.setattr(pyDOE3, "fracfact",
                        lambda *a, **k: pytest.fail("searched a fraction"))
    start = time.perf_counter()
    assert _fractional_factorial_matrix(18, 17, max_runs=MAX_RUNS) is None
    assert _fractional_factorial_matrix(18, 16, max_runs=MAX_RUNS) is None
    assert time.perf_counter() - start < 1


def test_generate_refuses_k18_resolution17_before_building(monkeypatch):
    monkeypatch.setattr(design_mod, "_fractional_factorial_matrix",
                        lambda *a, **k: pytest.fail("built the design"))
    cfg = _cfg("fractional_factorial", [_two(f"X{i}") for i in range(18)],
               [ResponseVar("y")], min_resolution=17)
    with pytest.raises(ValueError, match="131,072 runs"):
        generate_design(cfg)


def test_search_past_the_bound_still_stops_at_max_runs():
    # The bound allows 17 factors at Resolution V in 128 runs; they need 256.
    assert _min_fraction_exponent(17, 5) == 7
    assert _fractional_factorial_matrix(17, 5, max_runs=128) is None
    assert len(_fractional_factorial_matrix(17, 5, max_runs=256)) == 256


def test_possible_fraction_starts_at_the_bound_and_is_unchanged():
    from doe.design import _design_resolution
    matrix = _fractional_factorial_matrix(18, 10, max_runs=MAX_RUNS)
    assert matrix is not None and len(matrix) == 2 ** 15
    assert _design_resolution(matrix) >= 10
