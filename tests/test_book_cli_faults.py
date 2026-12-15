# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-029 part A: the command and output faults found by the book.

Items 1, 2, 4, 9-14 of the ticket (item 1, ``optimize --steepest`` on a
mixture exiting 1, is in test_mixture_simplex.py beside the other mixture
command tests).
"""

import csv
import json
import os
import sys

import pytest
from scipy.stats import f as f_dist, ncf

import doe.cli
from doe.analysis import analyze, export_csv
from doe.config import load_config
from doe.design import augment_design, generate_design
from doe.models import DesignMatrix, ExperimentRun, Factor
from doe.power import (
    achieved_power, level_counts, main_effects_error_df, without_centre_runs,
)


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


def _config(tmp_path, factors, name="config.json", operation="full_factorial", **settings):
    cfg = {"factors": factors, "responses": [{"name": "y", "optimize": "maximize"}],
           "settings": {"operation": operation, "block_count": 1, "test_script": "",
                        "out_directory": str(tmp_path / "results"), **settings}}
    path = tmp_path / name
    path.write_text(json.dumps(cfg))
    return str(path)


def _two_level(n):
    return [{"name": c, "type": "continuous", "levels": ["1", "3"]} for c in "ABCDE"[:n]]


def _populate(cfg_path, values, seed=1):
    """Generate and save the design, and write run_N.json where *values* gives one."""
    cfg = load_config(cfg_path, strict=False)
    matrix = generate_design(cfg, seed=seed)
    out_dir = cfg.out_directory
    doe.cli._save_matrix(matrix, out_dir)
    for run in matrix.runs:
        v = values(run)
        if v is not None:
            with open(os.path.join(out_dir, f"run_{run.run_id}.json"), "w") as fh:
                json.dump({"y": v}, fh)
    return cfg, matrix


def _response(run):
    a, b = (float(run.factor_values[n]) for n in "AB")
    return 3.0 * a - b + 0.1 * run.run_id


# ---------------------------------------------------------------------------
# 2. doe power: the sigma line says where sigma came from
# ---------------------------------------------------------------------------

def test_power_labels_an_estimated_sigma_with_its_own_df(tmp_path, monkeypatch, capsys):
    # Three centre replicates, 99/100/101: pure error 1.0 on 2 df. The power
    # is for the design's main-effects F tests (7 runs, A and B at two
    # levels each, the centre runs being no level: 7 - 1 - 2 = 4 df); the
    # sigma line no longer claims to be the square root of that model's
    # residual MS.
    cfg = _config(tmp_path, _two_level(2), replicate_center=3)
    centre = iter([99.0, 100.0, 101.0])
    _populate(cfg, lambda r: next(centre) if r.factor_values["A"] == "2" else _response(r))
    status, out, err = _cli(monkeypatch, capsys, ["power", "--config", cfg])
    assert status == 0, err
    assert "Sigma (sqrt residual MS)" not in out
    assert "Sigma (estimated from pure error, 2 df): 1.0000   (variance = 1.0000)" in out
    assert "df_error: 4 (the main-effects model's error df: the F tests' denominator)" in out


def test_power_labels_a_given_sigma(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, _two_level(3))
    status, out, err = _cli(monkeypatch, capsys,
                            ["power", "--config", cfg, "--sigma", "2", "--delta", "4"])
    assert status == 0, err
    assert "Sigma (given by --sigma): 2.0000   (variance = 4.0000)" in out
    assert "Runs: 8, df_error: 4 (the main-effects model's error df" in out


# ---------------------------------------------------------------------------
# 4. doe augment without --seed keeps the design's seed
# ---------------------------------------------------------------------------

def test_augment_without_seed_uses_the_designs_seed(tmp_path):
    cfg = load_config(_config(tmp_path, _two_level(3)), strict=False)
    base = generate_design(cfg, seed=5)
    one = augment_design(base, cfg, "fold_over")
    two = augment_design(base, cfg, "fold_over")
    same_seed = augment_design(base, cfg, "fold_over", seed=5)
    order = [r.factor_values for r in one.runs]
    assert order == [r.factor_values for r in two.runs]
    assert order == [r.factor_values for r in same_seed.runs]
    assert one.metadata["seed"] == 5


def test_augment_of_an_unseeded_design_has_no_seed(tmp_path):
    cfg = load_config(_config(tmp_path, _two_level(2)), strict=False)
    base = generate_design(cfg)
    assert base.metadata["seed"] is None
    assert augment_design(base, cfg, "fold_over").metadata["seed"] is None


# ---------------------------------------------------------------------------
# 9. Achieved power counts the levels the design runs
# ---------------------------------------------------------------------------

def _power(d1, d2, ncp):
    """Power of the F test at 5%, by scipy's non-central F."""
    return float(1 - ncf.cdf(f_dist.ppf(0.95, d1, d2), d1, d2, ncp))


def test_power_counts_the_box_behnken_levels(tmp_path):
    cfg = load_config(_config(tmp_path, _two_level(3), operation="box_behnken"), strict=False)
    matrix = generate_design(cfg, seed=1)
    # 15 runs: 12 edge runs and 3 centre runs. Each factor is 4 runs low,
    # 4 high and 4 at the middle in the edge runs; the 3 centre runs are
    # left out, but the middle level still counts, from the edge runs.
    factorial = without_centre_runs(matrix.runs, cfg.factors)
    assert len(factorial) == 12
    assert sorted(level_counts(factorial, cfg.factors[0])) == [4, 4, 4]
    assert main_effects_error_df(15, cfg.factors) == 11            # the config's 2 levels
    assert main_effects_error_df(15, cfg.factors, matrix.runs) == 8  # the design's 3
    ap = achieved_power(matrix, cfg.factors, residual_ms=1.0, df_error=5, delta=2.0)
    assert ap is not None and ap.df_error == 5
    # Three levels (2 df), 4 runs at each: ncp = 4 * 2^2 / (2 * 1) = 8 on
    # (2, 5) df, power 0.4454 (by hand: scipy ncf, F crit 5.786).
    assert _power(2, 5, 8.0) == pytest.approx(0.44539517607804513, rel=1e-9)
    for entry in ap.per_factor:
        assert entry.n_levels == 3
        assert entry.power_at_delta == pytest.approx(0.44539517607804513, rel=1e-9)


def test_power_leaves_out_factorial_centre_points(tmp_path):
    # A 2^3 with 3 centre runs: 11 runs, but each factor has 2 levels with
    # 4 runs at each; the centre runs add to the error df, not to a level.
    cfg = load_config(_config(tmp_path, _two_level(3), replicate_center=3), strict=False)
    matrix = generate_design(cfg, seed=1)
    assert len(matrix.runs) == 11
    assert main_effects_error_df(11, cfg.factors, matrix.runs) == 7   # 11 - 1 - 3
    ap = achieved_power(matrix, cfg.factors, residual_ms=1.0, df_error=5, delta=2.0)
    assert ap is not None and ap.df_error == 5
    # ncp = 4 * 2^2 / (2 * 1) = 8 on (1, 5) df: power 0.6228 (by hand:
    # scipy ncf, F crit 6.608). Counting the centre as a third level with
    # r = 3 gave (2, 5) df and ncp 6.
    assert _power(1, 5, 8.0) == pytest.approx(0.6228026743430124, rel=1e-9)
    for entry in ap.per_factor:
        assert entry.n_levels == 2
        assert entry.power_at_delta == pytest.approx(0.6228026743430124, rel=1e-9)


def test_power_keeps_a_three_level_factorials_middle_run(tmp_path):
    # In a 3^2 the all-middle run (2, 2) is a factorial point, not a centre
    # run: the midpoint 2 is one of the factors' own levels.
    factors = [{"name": c, "type": "continuous", "levels": ["1", "2", "3"]} for c in "AB"]
    cfg = load_config(_config(tmp_path, factors), strict=False)
    matrix = generate_design(cfg, seed=1)
    assert len(without_centre_runs(matrix.runs, cfg.factors)) == 9
    ap = achieved_power(matrix, cfg.factors, residual_ms=1.0, df_error=4, delta=2.0)
    # 3 runs at each of 3 levels: ncp = 3 * 4 / 2 = 6 on (2, 4) df, 0.3075.
    for entry in ap.per_factor:
        assert entry.n_levels == 3
        assert entry.power_at_delta == pytest.approx(0.30752997841660823, rel=1e-9)


def test_centre_runs_need_every_numeric_factor_at_its_centre():
    factors = [Factor(name="A", levels=["1", "3"], type="continuous"),
               Factor(name="B", levels=["10", "30"], type="ordinal"),
               Factor(name="C", levels=["x", "y"], type="categorical"),
               Factor(name="D", levels=["lo", "hi"], type="continuous")]

    def run(i, **values):
        return ExperimentRun(run_id=i, block_id=1, factor_values=values)

    runs = [run(1, A="2", B="20", C="y", D="lo"),     # centre (C and D are not numeric)
            run(2, A="2", B="10", C="x", D="lo"),     # B off centre
            run(3, A="2", C="x", D="lo"),             # B not set
            run(4, A="2", B="mid", C="x", D="lo")]    # B not a number
    assert [r.run_id for r in without_centre_runs(runs, factors)] == [2, 3, 4]
    # No numeric factor: nothing is a centre run.
    assert without_centre_runs(runs, factors[2:]) == runs


def test_level_counts_falls_back_to_the_config(tmp_path):
    cfg = load_config(_config(tmp_path, _two_level(2)), strict=False)
    matrix = generate_design(cfg, seed=1)
    for run in matrix.runs:
        del run.factor_values["B"]
    assert level_counts(matrix.runs, cfg.factors[1]) == [2, 2]


# ---------------------------------------------------------------------------
# 10, 11. CSV exports
# ---------------------------------------------------------------------------

def test_csv_blank_interval_without_std_error_and_six_power_fields(tmp_path):
    factors = [{"name": "A", "type": "categorical", "levels": ["x", "y", "z"]},
               {"name": "B", "type": "continuous", "levels": ["1", "3"]}]
    cfg_path = _config(tmp_path, factors, replicate_center=0)
    values = {"x": 1.0, "y": 4.0, "z": 2.0}
    cfg, matrix = _populate(
        cfg_path, lambda r: values[r.factor_values["A"]] * float(r.factor_values["B"])
        + 0.3 * (r.run_id % 3))
    report = analyze(matrix, cfg, results_dir=cfg.out_directory, no_plots=True)
    written = export_csv(report, str(tmp_path / "csv"))
    effects = {row["factor_name"]: row for row in
               csv.DictReader(open(tmp_path / "csv" / "main_effects_y.csv"))}
    # A has three levels: no standard error, so no interval (not 0.0 to 0.0).
    assert effects["A"]["std_error"] == ""
    assert effects["A"]["ci_low"] == "" and effects["A"]["ci_high"] == ""
    # B has two: its interval is there.
    assert effects["B"]["std_error"] != ""
    assert float(effects["B"]["ci_low"]) < float(effects["B"]["ci_high"])
    power_csv = str(tmp_path / "csv" / "achieved_power_y.csv")
    assert power_csv in written
    rows = list(csv.reader(open(power_csv)))
    assert rows[0][-1] == "error_term"
    assert {len(row) for row in rows} == {6}


# ---------------------------------------------------------------------------
# 12. The missing-results message
# ---------------------------------------------------------------------------

def test_some_results_missing_is_not_no_results(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, _two_level(3), name="my-plan.json")
    _, matrix = _populate(cfg, lambda r: None if r.run_id in (2, 5) else _response(r))
    for command in ("analyze", "optimize"):
        argv = [command, "--config", cfg] + (["--no-report"] if command == "analyze" else [])
        status, out, err = _cli(monkeypatch, capsys, argv)
        assert status == 1
        assert "No results found" not in err
        assert (f"Results missing in '{tmp_path / 'results'}/' for 2 of 8 runs "
                "(run IDs: 2, 5).") in err
        assert "6 of 8 runs have results; the other 2 need to be completed first." in err
        # The config file actually used, not config.json.
        assert "config.json" not in err
        assert f"doe record --config {cfg} --run 2" in err
        assert f"doe {command} --config {cfg} --partial" in err


def test_no_results_names_the_config_and_none_completed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, _two_level(2), name="plan.json")
    _populate(cfg, lambda r: None)
    status, out, err = _cli(monkeypatch, capsys, ["report", "--config", cfg])
    assert status == 1
    assert "This experiment has 4 runs, none of them completed yet." in err
    assert f"doe scaffold-test --config {cfg}" in err
    assert f"doe report --config {cfg} --partial" in err


def test_no_results_partial_suggests_analyze_for_next_batch(tmp_path, capsys):
    cfg = load_config(_config(tmp_path, _two_level(2), test_script="t.py"), strict=False)
    matrix = generate_design(cfg, seed=1)
    args = type("Args", (), {"config": "c.json", "command": "next-batch"})()
    doe.cli._print_no_results(cfg, matrix, str(tmp_path / "nowhere"), args)
    out = capsys.readouterr().out
    assert "  1. doe generate --config c.json" in out
    assert "doe analyze --config c.json --partial" in out


def test_another_missing_file_is_reported_as_it_is(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, _two_level(2))
    _populate(cfg, _response)

    def missing(*_args, **_kwargs):
        raise FileNotFoundError("weights.csv not found")

    monkeypatch.setattr(doe.cli, "_run_optimize", missing)
    status, out, err = _cli(monkeypatch, capsys, ["optimize", "--config", cfg])
    assert status == 1
    assert err == "Error: weights.csv not found\n"


# ---------------------------------------------------------------------------
# 13. analyze's missing-matrix warning does not offer a --seed it lacks
# ---------------------------------------------------------------------------

def test_missing_matrix_warning_fits_the_command(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, _two_level(2))
    _populate(cfg, _response)
    os.remove(tmp_path / "results" / "design_matrix.json")
    _, _, err = _cli(monkeypatch, capsys,
                     ["analyze", "--config", cfg, "--no-report", "--no-plots"])
    assert "design_matrix.json not found" in err
    assert "--seed" not in err.replace("with the --seed it was given", "")
    assert "Re-run 'doe generate' (with the --seed it was given)" in err
    # status takes --seed, so its warning still offers it.
    _, _, err = _cli(monkeypatch, capsys, ["status", "--config", cfg])
    assert "Pass the --seed given to 'doe generate'" in err


# ---------------------------------------------------------------------------
# 14. doe archive --strict checks the config
# ---------------------------------------------------------------------------

def test_archive_strict_checks_the_config(tmp_path, monkeypatch, capsys):
    session = tmp_path / "session"
    session.mkdir()
    (session / "run_1.json").write_text("{}")
    good = _config(tmp_path, _two_level(2))
    raw = json.loads(open(good).read())
    raw["settings"]["unknown_knob"] = 1
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(raw))
    out_file = str(tmp_path / "a.tar.gz")

    status, _, err = _cli(monkeypatch, capsys, ["archive", "--session", str(session),
                                                "--output", out_file, "--config", str(bad),
                                                "--strict"])
    assert status == 1 and "unknown_knob" in err
    assert not os.path.exists(out_file)

    status, _, err = _cli(monkeypatch, capsys, ["archive", "--session", str(session),
                                                "--output", out_file, "--strict"])
    assert status == 1 and "archive --strict checks the config, so it needs --config" in err

    status, out, err = _cli(monkeypatch, capsys, ["archive", "--session", str(session),
                                                  "--output", out_file, "--config", good,
                                                  "--strict"])
    assert status == 0, err
    assert os.path.exists(out_file)
    # Without --strict the config is embedded as it is, as before.
    status, _, err = _cli(monkeypatch, capsys, ["archive", "--session", str(session),
                                                "--output", out_file, "--config", str(bad)])
    assert status == 0, err
