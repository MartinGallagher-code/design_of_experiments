# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-042: the faults found in 1.0.0rc2 while the book was moved to it."""

import json
import os
import subprocess
import sys

import pytest

import doe.cli
import doe.serve
from doe.analysis import analyze
from doe.calibrate import load_observed, parse_param_spec
from doe.compare import _load_results
from doe.config import load_config
from doe.design import generate_design

A = {"name": "A", "type": "continuous", "levels": ["1", "2"]}
B = {"name": "B", "type": "continuous", "levels": ["10", "20"]}
G = {"name": "G", "type": "categorical", "levels": ["slow", "fast"]}


def _config(tmp_path, factors=(A, B), responses=("y",), **settings):
    cfg = {
        "factors": list(factors),
        "responses": [{"name": r, "optimize": "maximize"} for r in responses],
        "settings": {"operation": "full_factorial", "test_script": "./t.sh",
                     "out_directory": str(tmp_path / "out"), **settings},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return str(path)


def _doe(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["doe", *argv])
    doe.cli.main()


def _fails(monkeypatch, capsys, *argv):
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        _doe(monkeypatch, *argv)
    assert e.value.code == 1
    return capsys.readouterr().err


def _generate(monkeypatch, tmp_path, config, seed="1"):
    monkeypatch.chdir(tmp_path)
    _doe(monkeypatch, "generate", "--config", config, "--seed", seed, "--output", "run.sh")
    with open(tmp_path / "out" / "design_matrix.json") as f:
        return json.load(f)["runs"]


def _write(tmp_path, run_id, data):
    text = data if isinstance(data, str) else json.dumps(data)
    (tmp_path / "out" / f"run_{run_id}.json").write_text(text)


def _fill(tmp_path, runs, responses=("y",)):
    for r in runs:
        a = float(r["factor_values"]["A"])
        _write(tmp_path, r["run_id"],
               {name: a * (i + 1) + r["run_id"] % 3 for i, name in enumerate(responses)})


# --- the advice when results are missing --------------------------------------

@pytest.mark.parametrize("script", ["./t.sh", ""])
def test_missing_results_of_an_added_batch_do_not_advise_generate(
        tmp_path, monkeypatch, capsys, script):
    config = _config(tmp_path, block_count=2, test_script=script)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config))
    _doe(monkeypatch, "augment", "--config", config, "--type", "center_points")
    err = _fails(monkeypatch, capsys, "analyze", "--config", config, "--no-plots")
    assert "doe generate --config" not in err
    assert "Do not run doe generate" in err
    assert "run_next_batch.*" in err
    # What it warns of is so: generating again drops the added runs.
    before = len(json.loads((tmp_path / "out" / "design_matrix.json").read_text())["runs"])
    after = len(generate_design(load_config(config), seed=1).runs)
    assert after < before


def test_missing_results_of_the_generated_design_still_advise_generate(
        tmp_path, monkeypatch, capsys):
    config = _config(tmp_path)
    _generate(monkeypatch, tmp_path, config, seed="7")
    err = _fails(monkeypatch, capsys, "analyze", "--config", config)
    assert f"doe generate --config {config} --seed 7" in err
    assert "Do not run doe generate" not in err


# --- signs --------------------------------------------------------------------

@pytest.mark.parametrize("levels", [["slow", "fast"], ["fast", "slow"]])
def test_lenth_effect_has_the_sign_of_the_main_effect(tmp_path, monkeypatch, levels):
    g = {**G, "levels": levels}
    # Four runs for three factors: saturated, so Lenth's method judges them.
    config = _config(tmp_path, factors=[A, B, g], operation="fractional_factorial")
    runs = _generate(monkeypatch, tmp_path, config)
    for r in runs:
        v = r["factor_values"]
        _write(tmp_path, r["run_id"],
               {"y": float(v["A"]) + (10.0 if v["G"] == "fast" else 0.0) + 0.1 * r["run_id"]})
    cfg = load_config(config)
    report = analyze(generate_design(cfg, seed=1), cfg, no_plots=True)
    result = report.results_by_response["y"]
    main = {e.factor_name: e.main_effect for e in result.effects}["G"]
    lenth = {e.term: e.effect for e in result.anova_table.lenth.effects}["G"]
    assert main == pytest.approx(lenth)
    assert (main > 0) == (levels[1] == "fast")


# --- result files -------------------------------------------------------------

@pytest.mark.parametrize("blank", [None, "", "  "])
@pytest.mark.parametrize("argv", [
    ["analyze", "--no-plots"], ["optimize"], ["optimize", "--multi"], ["report"],
])
def test_null_or_blank_response_is_missing_everywhere(
        tmp_path, monkeypatch, capsys, blank, argv):
    config = _config(tmp_path, responses=("y", "z"), block_count=2)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config), ("y", "z"))
    _write(tmp_path, 3, {"y": blank, "z": 1.5})
    _doe(monkeypatch, *argv[:1], "--config", config, *argv[1:])
    assert "nan" not in capsys.readouterr().out.lower()


@pytest.mark.parametrize("argv", [["optimize"], ["optimize", "--multi"], ["report"]])
def test_nan_response_is_refused_by_name(tmp_path, monkeypatch, capsys, argv):
    config = _config(tmp_path, responses=("y", "z"), block_count=2)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config), ("y", "z"))
    _write(tmp_path, 3, '{"y": NaN, "z": 1}')
    err = _fails(monkeypatch, capsys, *argv[:1], "--config", config, *argv[1:])
    assert "Invalid value for response 'y'" in err and "run_3.json" in err


def test_nan_response_is_refused_for_a_mixture(tmp_path, monkeypatch, capsys):
    parts = [{"name": n, "type": "continuous", "levels": ["0", "1"]} for n in "ABC"]
    config = _config(tmp_path, factors=parts, responses=("y", "z"),
                     operation="mixture_simplex_centroid", block_count=2)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config), ("y", "z"))
    _write(tmp_path, 3, '{"y": NaN, "z": 1}')
    err = _fails(monkeypatch, capsys, "optimize", "--config", config, "--multi")
    assert "Invalid value for response 'y'" in err and "run_3.json" in err


@pytest.mark.parametrize("command", ["analyze", "optimize", "export-data", "export-worksheet"])
@pytest.mark.parametrize("text", ["[1]", "3", "null", "{", b"\xff\xfe"])
def test_result_file_that_is_no_object_is_an_error_naming_it(
        tmp_path, monkeypatch, capsys, command, text):
    config = _config(tmp_path)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config))
    path = tmp_path / "out" / "run_2.json"
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    err = _fails(monkeypatch, capsys, command, "--config", config)
    assert "Error: Corrupt result file" in err and "run_2.json" in err


def test_compare_and_calibrate_pass_over_a_result_file_that_is_no_object(tmp_path, monkeypatch):
    config = _config(tmp_path)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config))
    _write(tmp_path, 2, "[1]")
    (tmp_path / "out" / "run_3.json").write_bytes(b"\xff\xfe")
    runs = generate_design(load_config(config), seed=1).runs
    out = str(tmp_path / "out")
    assert sorted(_load_results(runs, out)) == [1, 4]
    assert sorted(load_observed(out, runs)) == [1, 4]


def test_status_says_what_to_do_about_a_corrupt_file_and_a_missing_value(
        tmp_path, monkeypatch, capsys):
    config = _config(tmp_path, responses=("y", "z"))
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config), ("y", "z"))
    _write(tmp_path, 1, "{")
    _write(tmp_path, 2, {"z": 1})
    _write(tmp_path, 3, '{"y": NaN, "z": 1}')
    capsys.readouterr()
    _doe(monkeypatch, "status", "--config", config)
    out, err = capsys.readouterr()
    assert "Progress: 3/4 complete" in out
    assert "delete each file before running the runner script again" in err
    assert "response 'y' has no usable value in the result files for runs 2, 3" in err
    assert "'z'" not in err


def test_record_all_offers_a_run_whose_file_is_corrupt(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path)
    _fill(tmp_path, _generate(monkeypatch, tmp_path, config))
    _write(tmp_path, 2, "{")
    answers = iter(["y", "5"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers, "5"))
    _doe(monkeypatch, "record", "--config", config, "--run", "all")
    assert "Found 1 pending run(s)" in capsys.readouterr().out
    assert json.loads((tmp_path / "out" / "run_2.json").read_text()) == {"y": 5.0}


# --- the config ---------------------------------------------------------------

def test_list_form_takes_json_numbers(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path, factors=[["x", 1, 2.5], ["y", "a", "b"]])
    assert load_config(config).factors[0].levels == ["1", "2.5"]
    _doe(monkeypatch, "info", "--config", config)
    _doe(monkeypatch, "generate", "--config", config, "--dry-run")
    assert "2.5" in capsys.readouterr().out


@pytest.mark.parametrize("bad", ["nan", "inf"])
def test_continuous_level_must_be_finite(tmp_path, bad):
    config = _config(tmp_path, factors=[{**A, "levels": ["1", bad]}, B])
    with pytest.raises(ValueError, match="'A' is continuous .* not all numbers"):
        load_config(config)


def test_definitive_screening_takes_categorical_levels_that_are_words(tmp_path):
    config = _config(tmp_path, factors=[A, B, G], operation="definitive_screening")
    runs = generate_design(load_config(config), seed=1).runs
    assert {r.factor_values["G"] for r in runs} == {"slow", "fast"}
    ordinal = {**G, "type": "ordinal"}
    config = _config(tmp_path, factors=[A, B, ordinal], operation="definitive_screening")
    with pytest.raises(ValueError, match="unless the factor's type is categorical"):
        load_config(config)


# --- options ------------------------------------------------------------------

@pytest.mark.parametrize("option", ["--sigma=nan", "--sigma=inf", "--delta=nan",
                                    "--delta=inf", "--delta=-5", "--delta=0"])
def test_power_refuses_a_sigma_or_delta_that_is_no_size(tmp_path, monkeypatch, capsys, option):
    config = _config(tmp_path, block_count=2)
    monkeypatch.chdir(tmp_path)
    argv = [option] if "sigma" in option else ["--sigma=1", option]
    err = _fails(monkeypatch, capsys, "power", "--config", config, *argv)
    assert f"{option.split('=')[0]} must be greater than zero and finite" in err


@pytest.mark.parametrize("fmt, program", [("sh", "bash"), ("py", "python3")])
def test_augment_names_its_script_by_format_and_says_how_to_run_it(
        tmp_path, monkeypatch, capsys, fmt, program):
    config = _config(tmp_path)
    _generate(monkeypatch, tmp_path, config)
    _doe(monkeypatch, "augment", "--config", config, "--type", "center_points", "--format", fmt)
    name = f"run_experiments_augmented.{fmt}"
    assert (tmp_path / name).exists()
    assert f"Run with: {program} {name}" in capsys.readouterr().out


def test_calibrate_names_the_parameter_whose_range_is_no_number():
    with pytest.raises(ValueError, match="Param 'peak' needs numbers, got 'peak:x:4000'"):
        parse_param_spec("peak:x:4000")
    spec = parse_param_spec("peak:3:1:4")
    assert (spec.initial, spec.low, spec.high) == (3.0, 1.0, 4.0)


def test_simulate_overwrite_says_which_earlier_results_are_still_there(
        tmp_path, monkeypatch, capsys):
    config = _config(tmp_path)
    runs = _generate(monkeypatch, tmp_path, config)
    _fill(tmp_path, runs[:2])
    (tmp_path / "sim.py").write_text("def f(x):\n    raise RuntimeError('no')\n")
    err = _fails(monkeypatch, capsys, "simulate", "--config", config,
                 "--func", "sim.py:f", "--overwrite")
    kept = [r["run_id"] for r in runs[:2]]
    assert f"the earlier results of run(s) {kept} are still in" in err


def test_serve_prints_the_port_the_system_picked(tmp_path, monkeypatch, capsys):
    ports = []

    def stop(self):
        ports.append(self.server_address[1])
        raise KeyboardInterrupt

    monkeypatch.setattr("socketserver.TCPServer.serve_forever", stop)
    doe.serve.serve(str(tmp_path), port=0)
    assert ports[0] != 0
    assert f"http://127.0.0.1:{ports[0]}/" in capsys.readouterr().out


# --- the program --------------------------------------------------------------

@pytest.mark.skipif(os.name == "nt", reason="POSIX pipes")
@pytest.mark.parametrize("unbuffered", ["", "1"])
def test_output_cut_short_by_its_reader_is_quiet(tmp_path, unbuffered):
    config = _config(tmp_path, block_count=50)
    read, write = os.pipe()
    os.close(read)
    done = subprocess.run(
        [sys.executable, "-c", "from doe.cli import main; main()",
         "info", "--config", config],
        stdout=write, stderr=subprocess.PIPE, text=True, timeout=60,
        env={**os.environ, "PYTHONUNBUFFERED": unbuffered})
    os.close(write)
    assert done.stderr == ""
    assert done.returncode == 1


def test_broken_pipe_points_stdout_elsewhere(monkeypatch, tmp_path):
    def closed(args):
        raise BrokenPipeError

    target = open(tmp_path / "out.txt", "w")
    monkeypatch.setattr(doe.cli, "_dispatch", closed)
    monkeypatch.setattr(sys, "stdout", target)
    with pytest.raises(SystemExit) as e:
        _doe(monkeypatch, "suggest", "--factors", "3", "--budget", "8")
    target.write("lost")
    target.close()
    assert e.value.code == 1
    assert (tmp_path / "out.txt").read_text() == ""


def test_cli_imports_no_name_python_3_14_removed():
    done = subprocess.run(
        [sys.executable, "-W", "error::DeprecationWarning", "-c", "import doe.cli"],
        capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
