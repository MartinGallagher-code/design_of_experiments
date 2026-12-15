# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-034, CLI and documentation slice: the adversarial review's findings
F28, F29, F31, F32, F33, F35, F36, F37 and F39, and ``doe report``'s missing
--no-rsm and --cv-folds. Each test failed before its fix."""

import json
import math
import os
import sys

import pytest

import doe.calibrate
import doe.cli
import doe.config
from doe.calibrate import CalibrationParam, calibrate, parse_param_spec
from doe.config import load_config
from doe.design import generate_design
from doe.models import ExperimentRun


def _write(tmp_path, raw, name="config.json"):
    path = tmp_path / name
    path.write_text(json.dumps(raw))
    return str(path)


def _cfg(tmp_path, factors=None, out="results", extra_settings=None, **top):
    raw = {
        "factors": factors or [
            {"name": "A", "type": "continuous", "levels": ["0", "10"]},
            {"name": "B", "type": "continuous", "levels": ["0", "10"]},
            {"name": "C", "type": "continuous", "levels": ["0", "10"]},
        ],
        "responses": [{"name": "y"}],
        "settings": {"operation": "full_factorial",
                     "out_directory": str(tmp_path / out),
                     **(extra_settings or {})},
        **top,
    }
    return raw


def _populate(tmp_path, raw, skip=(), replicate=1):
    """Generate and save the design for *raw*, and write y for each run but
    those in *skip*."""
    path = _write(tmp_path, raw)
    cfg = load_config(path, strict=False)
    matrix = generate_design(cfg, seed=1)
    out = cfg.out_directory
    doe.cli._save_matrix(matrix, out)
    for run in matrix.runs:
        if run.run_id in skip:
            continue
        y = sum(float(v) for v in run.factor_values.values()) + 0.1 * (run.run_id % 3)
        with open(os.path.join(out, f"run_{run.run_id}.json"), "w") as f:
            json.dump({"y": y}, f)
    return path, cfg, matrix


def _run(monkeypatch, argv):
    monkeypatch.setattr(doe.config, "STRICT_KEYS", False)
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def _fails(monkeypatch, capsys, argv):
    """Run doe; it must exit 1 with an ``Error:`` line and no traceback."""
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, argv)
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: ")
    assert "Traceback" not in err
    return err


# ---------------------------------------------------------------------------
# F28: a continuous factor must have numeric levels
# ---------------------------------------------------------------------------

def test_f28_continuous_with_text_levels_is_an_error(tmp_path):
    raw = _cfg(tmp_path, factors=[
        {"name": "A", "type": "continuous", "levels": ["low", "high"]},
        {"name": "B", "type": "continuous", "levels": ["0", "10"]},
    ])
    with pytest.raises(ValueError, match=r"Factor 'A' is continuous .* not all numbers"):
        load_config(_write(tmp_path, raw), strict=False)


def test_f28_cli_names_the_factor(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path, factors=[
        {"name": "A", "type": "continuous", "levels": ["low", "high"]},
        {"name": "B", "type": "continuous", "levels": ["0", "10"]},
    ])
    err = _fails(monkeypatch, capsys, ["info", "--config", _write(tmp_path, raw)])
    assert "Factor 'A'" in err


def test_f28_ordinal_labels_are_still_allowed(tmp_path):
    raw = _cfg(tmp_path, factors=[
        {"name": "grade", "type": "ordinal", "levels": ["fine", "medium", "coarse"]},
        {"name": "B", "type": "continuous", "levels": ["0", "10"]},
    ])
    cfg = load_config(_write(tmp_path, raw), strict=False)
    assert cfg.factors[0].type == "ordinal"


# ---------------------------------------------------------------------------
# F29: dtype and role must be known values
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("dtype", ["integer", "Int32"])
def test_f29_unknown_dtype_is_an_error(tmp_path, dtype):
    raw = _cfg(tmp_path)
    raw["factors"][0]["dtype"] = dtype
    with pytest.raises(ValueError, match=rf"Factor 'A' has unknown dtype '{dtype}'"
                                         r".*Choose from: \"\", int, float"):
        load_config(_write(tmp_path, raw), strict=False)


def test_f29_dtype_hint_and_case(tmp_path):
    raw = _cfg(tmp_path)
    raw["factors"][0]["dtype"] = "flaot"
    with pytest.raises(ValueError, match="did you mean 'float'"):
        load_config(_write(tmp_path, raw), strict=False)
    raw["factors"][0]["dtype"] = " INT "
    assert load_config(_write(tmp_path, raw), strict=False).factors[0].dtype == "int"


def test_f29_unknown_role_is_an_error(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path)
    raw["factors"][2]["role"] = "wholeplot"
    err = _fails(monkeypatch, capsys, ["info", "--config", _write(tmp_path, raw)])
    assert "Factor 'C' has unknown role 'wholeplot' (did you mean 'whole_plot'?)" in err


def test_f29_known_values_load(tmp_path):
    raw = _cfg(tmp_path)
    raw["factors"][0]["dtype"] = "float"
    raw["factors"][1]["role"] = "subplot"
    cfg = load_config(_write(tmp_path, raw), strict=False)
    assert cfg.factors[0].dtype == "float"
    assert cfg.factors[1].role == "subplot"
    assert cfg.factors[2].dtype == "" and cfg.factors[2].role == "subplot"


# ---------------------------------------------------------------------------
# F33: config warnings go to stderr, so exports stay clean
# ---------------------------------------------------------------------------

def test_f33_export_data_stdout_is_only_csv(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path, extra_settings={"colour": "red", "test_script": "nope.sh"},
               fixed_factors={"A": "1"})
    path, _, _ = _populate(tmp_path, raw)
    capsys.readouterr()
    _run(monkeypatch, ["export-data", "--config", path])
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0] == "run_id,block_id,A,B,C,y"
    assert "Warning" not in captured.out
    assert "unknown key 'colour'" in captured.err
    assert "test_script 'nope.sh' does not exist" in captured.err
    assert "appear in both 'factors' and 'fixed_factors'" in captured.err


# ---------------------------------------------------------------------------
# F31: a config whose factors are not the saved design's
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["sensitivity", "--n-samples", "8"],
    ["optimize"],
    ["report", "--output", "REPORT"],
    ["next-batch", "--output", "NB"],
    ["predict", "--at", "A=5"],
    ["analyze", "--no-plots", "--no-report"],
    ["power", "--sigma", "1", "--delta", "1"],
    ["export-data"],
])
def test_f31_renamed_factor_is_one_clear_error(tmp_path, monkeypatch, capsys, argv):
    raw = _cfg(tmp_path)
    _populate(tmp_path, raw)
    raw["factors"][1]["name"] = "Bx"
    path = _write(tmp_path, raw, "renamed.json")
    argv = [str(tmp_path / a) if a in ("REPORT", "NB") else a for a in argv]
    err = _fails(monkeypatch, capsys, [argv[0], "--config", path] + argv[1:])
    assert "has factors A, B, C but the config has A, Bx, C" in err
    assert "doe generate" in err


def test_f31_calibrate_observed_design_is_checked(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path)
    _, cfg, _ = _populate(tmp_path, raw)
    raw["factors"][1]["name"] = "Bx"
    path = _write(tmp_path, raw, "renamed.json")
    sim = tmp_path / "m.py"
    sim.write_text("def g(x, k):\n    return {'y': k}\n")
    err = _fails(monkeypatch, capsys, [
        "calibrate", "--config", path, "--func", f"{sim}:g", "--params", "k:0:5",
        "--observed", cfg.out_directory])
    assert "but the config has A, Bx, C" in err


def test_f31_reordered_factors_are_accepted(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path)
    _populate(tmp_path, raw)
    raw["factors"].reverse()
    path = _write(tmp_path, raw, "reordered.json")
    _run(monkeypatch, ["export-data", "--config", path])
    assert capsys.readouterr().out.startswith("run_id")


# ---------------------------------------------------------------------------
# F32: calibrate checks its --params
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("spec,match", [
    ("k:-inf:inf", "needs finite numbers"),
    ("k:nan:5", "needs finite numbers"),
    ("k:nan:0:5", "needs finite numbers"),
    ("k:9:0:5", r"initial value 9 is outside its bounds \[0, 5\]"),
    (":0:5", "has no name"),
])
def test_f32_bad_param_specs(spec, match):
    with pytest.raises(ValueError, match=match):
        parse_param_spec(spec)


def _calib_setup():
    runs = [ExperimentRun(run_id=i, block_id=1, factor_values={"B": str(i)})
            for i in range(1, 5)]
    observed = {i: {"y": 1.0 * i + 2.0} for i in range(1, 5)}
    return runs, observed


def _g(x, k, m):
    return {"y": k * float(x["B"]) + m}


@pytest.mark.parametrize("names,match", [
    (["k"], "it needs m, which --params does not give"),
    (["k", "m", "z"], "it takes no parameter z"),
    (["k", "k", "m"], "given more than once: k"),
])
def test_f32_params_must_match_the_simulator(names, match):
    runs, observed = _calib_setup()
    params = [CalibrationParam(n, 1.0, 0.0, 5.0) for n in names]
    with pytest.raises(ValueError, match=match):
        calibrate(runs, observed, _g, params)


def test_f32_keyword_catch_all_and_defaults_are_accepted():
    runs, observed = _calib_setup()

    def h(x, *, k, m=2.0, **extra):
        return {"y": k * float(x["B"]) + m + 0.0 * sum(extra.values())}

    result = calibrate(runs, observed, h, [CalibrationParam("k", 0.5, 0.0, 5.0),
                                           CalibrationParam("z", 0.5, 0.0, 1.0)])
    assert result.fitted_params["k"] == pytest.approx(1.0, abs=1e-4)


def test_f32_unreadable_signature_is_not_checked(monkeypatch):
    runs, observed = _calib_setup()

    def refuse(_obj):
        raise ValueError("no signature")

    monkeypatch.setattr(doe.calibrate.inspect, "signature", refuse)
    result = calibrate(runs, observed, _g, [CalibrationParam("k", 0.5, 0.0, 5.0),
                                            CalibrationParam("m", 0.5, 0.0, 5.0)])
    assert result.fitted_params["m"] == pytest.approx(2.0, abs=1e-3)


def test_f32_nan_result_is_an_error():
    runs, observed = _calib_setup()

    def bad(x, k):
        return {"y": math.nan}

    with pytest.raises(ValueError, match="no finite residuals"):
        calibrate(runs, observed, bad, [CalibrationParam("k", 0.5, 0.0, 5.0)])


def test_f32_cli_missing_param_is_an_error_line(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path)
    path, cfg, _ = _populate(tmp_path, raw)
    sim = tmp_path / "m.py"
    sim.write_text("def g(x, k, m):\n    return {'y': k + m}\n")
    err = _fails(monkeypatch, capsys, [
        "calibrate", "--config", path, "--func", f"{sim}:g", "--params", "k:0:5"])
    assert "it needs m" in err


# ---------------------------------------------------------------------------
# F35, F36: power's --alpha, and some results missing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("alpha", ["1.5", "0", "-0.1", "1"])
def test_f35_alpha_outside_0_1_is_an_error(tmp_path, monkeypatch, capsys, alpha):
    raw = _cfg(tmp_path)
    path, _, _ = _populate(tmp_path, raw)
    capsys.readouterr()
    err = _fails(monkeypatch, capsys, ["power", "--config", path, "--sigma", "1",
                                       "--delta", "2", "--alpha", alpha])
    assert "--alpha must be between 0 and 1" in err


def test_f36_some_results_missing_names_them(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path, extra_settings={"replicate_center": 3})
    path, _, _ = _populate(tmp_path, raw, skip={3})
    capsys.readouterr()
    err = _fails(monkeypatch, capsys, ["power", "--config", path, "--delta", "2"])
    assert "for 1 of 11 runs (run IDs: 3)" in err
    assert "--partial" in err
    _run(monkeypatch, ["power", "--config", path, "--delta", "2", "--partial"])
    assert "Estimated sigma" in capsys.readouterr().out


def test_f36_no_results_still_asks_for_sigma(tmp_path, monkeypatch, capsys):
    raw = _cfg(tmp_path, extra_settings={"replicate_center": 3})
    path, _, matrix = _populate(tmp_path, raw, skip=set(range(1, 100)))
    capsys.readouterr()
    err = _fails(monkeypatch, capsys, ["power", "--config", path, "--delta", "2"])
    assert "--sigma is required" in err


# ---------------------------------------------------------------------------
# F37: serve --port out of range
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("port", ["99999", "-5", "65536"])
def test_f37_port_out_of_range(tmp_path, monkeypatch, capsys, port):
    err = _fails(monkeypatch, capsys, ["serve", "--root", str(tmp_path), "--port", port])
    assert f"--port must be between 0 and 65535, not {port}" in err


# ---------------------------------------------------------------------------
# F39: generate --replicate-center, init --template with --factors
# ---------------------------------------------------------------------------

def test_f39_negative_replicate_center_flag(tmp_path, monkeypatch, capsys):
    path = _write(tmp_path, _cfg(tmp_path))
    err = _fails(monkeypatch, capsys, ["generate", "--config", path,
                                       "--replicate-center", "-3", "--dry-run"])
    assert "--replicate-center must be 0 or more, not -3" in err


def test_f39_init_template_with_factors(tmp_path, monkeypatch, capsys):
    err = _fails(monkeypatch, capsys, [
        "init", "--template", "reactor_optimization", "--factors", "3",
        "--budget", "10", "--output-dir", str(tmp_path)])
    assert "--template and --factors cannot be used together" in err
    assert not (tmp_path / "config.json").exists()


# ---------------------------------------------------------------------------
# doe report follows --no-rsm and --cv-folds, as analyze's report does
# ---------------------------------------------------------------------------

def test_report_has_no_rsm_and_cv_folds(tmp_path, monkeypatch):
    raw = _cfg(tmp_path)
    path, _, _ = _populate(tmp_path, raw)
    seen = {}

    def fake(*args, **kwargs):
        seen.update(kwargs)
        return kwargs["output_path"]

    import doe.report
    monkeypatch.setattr(doe.report, "generate_report", fake)
    _run(monkeypatch, ["report", "--config", path, "--output", str(tmp_path / "r.html"),
                       "--no-rsm", "--cv-folds", "3"])
    assert seen["fit_rsm"] is False and seen["cv_folds"] == 3
    _run(monkeypatch, ["report", "--config", path, "--output", str(tmp_path / "r.html")])
    assert seen["fit_rsm"] is True and seen["cv_folds"] is None
