# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-018: record, status, export-worksheet, export-data and calibrate find
the results directory the way analyze does: --results-dir, else
<out_directory>/latest when that session link exists, else out_directory,
else 'results'."""

import csv
import io
import json
import os
import sys

import pytest

import doe.cli
from doe.config import load_config
from doe.design import generate_design


FACTORS = [
    {"name": "A", "type": "continuous", "levels": ["1", "5"]},
    {"name": "B", "type": "continuous", "levels": ["2", "8"]},
]


def _config(tmp_path, out_directory=None):
    settings = {"operation": "full_factorial", "block_count": 1, "test_script": ""}
    if out_directory is not None:
        settings["out_directory"] = out_directory
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "factors": FACTORS,
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": settings,
    }))
    return str(path)


def _y(run):
    return 2.0 * float(run.factor_values["A"]) + 1.0 * float(run.factor_values["B"])


def _fill(directory, matrix, run_ids=None):
    """Save the matrix into *directory* and write results for *run_ids*."""
    doe.cli._save_matrix(matrix, directory)
    for run in matrix.runs:
        if run_ids is None or run.run_id in run_ids:
            with open(os.path.join(directory, f"run_{run.run_id}.json"), "w") as f:
                json.dump({"y": _y(run)}, f)


def _matrix(cfg_path):
    return generate_design(load_config(cfg_path, strict=False))


def _session(base, matrix, run_ids=None):
    """A session directory under *base* with base/latest pointing at it.

    The base directory itself holds the design and no results, as after
    'doe generate --session' followed by a session run."""
    doe.cli._save_matrix(matrix, base)
    session = os.path.join(base, "trial-20261214-120000")
    os.makedirs(session)
    _fill(session, matrix, run_ids)
    os.symlink("trial-20261214-120000", os.path.join(base, "latest"))
    return session


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def _layout(kind, tmp_path, monkeypatch, run_ids=None):
    """Build one of the three layouts and return (config, results dir, extra argv)."""
    if kind == "default":
        # No out_directory in the config: results live in ./results.
        monkeypatch.chdir(tmp_path)
        cfg = _config(tmp_path)
        matrix = _matrix(cfg)
        _fill("results", matrix, run_ids)
        return cfg, "results", [], matrix
    if kind == "session":
        base = str(tmp_path / "out")
        cfg = _config(tmp_path, out_directory=base)
        matrix = _matrix(cfg)
        _session(base, matrix, run_ids)
        return cfg, os.path.join(base, "latest"), [], matrix
    # --results-dir: results somewhere the config does not name.
    cfg = _config(tmp_path, out_directory=str(tmp_path / "out"))
    matrix = _matrix(cfg)
    elsewhere = str(tmp_path / "elsewhere")
    _fill(elsewhere, matrix, run_ids)
    return cfg, elsewhere, ["--results-dir", elsewhere], matrix


LAYOUTS = ["default", "session", "results-dir"]


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", LAYOUTS)
def test_status_counts_runs_where_analyze_looks(kind, tmp_path, monkeypatch, capsys):
    cfg, results_dir, extra, matrix = _layout(kind, tmp_path, monkeypatch, run_ids={1, 2, 3})
    _run(monkeypatch, ["status", "--config", cfg] + extra)
    out = capsys.readouterr().out
    assert f"Progress: 3/{len(matrix.runs)} complete" in out
    assert f"Results: {results_dir}" in out
    if kind == "session":
        assert "Using latest session" in out


# ---------------------------------------------------------------------------
# record
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", LAYOUTS)
def test_record_writes_where_analyze_reads(kind, tmp_path, monkeypatch, capsys):
    cfg, results_dir, extra, matrix = _layout(kind, tmp_path, monkeypatch, run_ids={1, 2, 3})
    monkeypatch.setattr("builtins.input", lambda *a, **k: "42.5")
    _run(monkeypatch, ["record", "--config", cfg, "--run", "4"] + extra)
    out = capsys.readouterr().out
    assert "Saved" in out
    with open(os.path.join(results_dir, "run_4.json")) as f:
        assert json.load(f) == {"y": 42.5}
    # analyze now finds every run in the same place.
    _run(monkeypatch, ["analyze", "--config", cfg, "--no-plots", "--no-report"] + extra)
    assert "No results found" not in capsys.readouterr().out


def test_record_no_out_directory_creates_results(tmp_path, monkeypatch, capsys):
    """Before DOE-018: 'Error: [Errno 2] No such file or directory: '''."""
    monkeypatch.chdir(tmp_path)
    cfg = _config(tmp_path)
    monkeypatch.setattr("builtins.input", lambda *a, **k: "1")
    _run(monkeypatch, ["record", "--config", cfg, "--run", "1"])
    out = capsys.readouterr().out
    assert "Errno" not in out
    assert os.path.isfile(tmp_path / "results" / "run_1.json")


# ---------------------------------------------------------------------------
# export-data
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", LAYOUTS)
def test_export_data_reads_where_analyze_reads(kind, tmp_path, monkeypatch, capsys):
    cfg, _, extra, matrix = _layout(kind, tmp_path, monkeypatch)
    _run(monkeypatch, ["export-data", "--config", cfg] + extra)
    captured = capsys.readouterr()
    rows = list(csv.DictReader(io.StringIO(captured.out)))
    assert len(rows) == len(matrix.runs)
    by_id = {int(r["run_id"]): float(r["y"]) for r in rows}
    assert by_id == {run.run_id: _y(run) for run in matrix.runs}
    if kind == "session":
        # The session notice goes to stderr, never into the CSV.
        assert "Using latest session" in captured.err


@pytest.mark.parametrize("kind", LAYOUTS)
def test_export_data_missing_results_is_an_error(kind, tmp_path, monkeypatch, capsys):
    """Before DOE-018 (no out_directory): empty cells and exit 0."""
    cfg, results_dir, extra, _ = _layout(kind, tmp_path, monkeypatch, run_ids={1, 2})
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["export-data", "--config", cfg] + extra)
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "missing results for runs: 3, 4" in err
    assert f"Expected in: {results_dir}" in err


def test_export_data_partial_reports_missing(tmp_path, monkeypatch, capsys):
    cfg, _, extra, _ = _layout("default", tmp_path, monkeypatch, run_ids={1, 2, 3})
    _run(monkeypatch, ["export-data", "--config", cfg, "--partial"] + extra)
    captured = capsys.readouterr()
    assert "Partial mode: exporting 3/4 completed runs (missing: 4)" in captured.err
    assert captured.out.startswith("run_id,")


def test_export_data_partial_with_no_results_is_an_error(tmp_path, monkeypatch, capsys):
    cfg, _, extra, _ = _layout("default", tmp_path, monkeypatch, run_ids=set())
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["export-data", "--config", cfg, "--partial"] + extra)
    assert exc.value.code == 1
    assert "no result files found in: results" in capsys.readouterr().err


def test_export_data_lists_ten_missing_then_counts(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "factors": [{"name": n, "type": "continuous", "levels": ["1", "2"]}
                    for n in "ABCD"],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "block_count": 1, "test_script": ""},
    }))
    doe.cli._save_matrix(_matrix(str(cfg_path)), "results")
    with pytest.raises(SystemExit):
        _run(monkeypatch, ["export-data", "--config", str(cfg_path)])
    assert "1, 2, 3, 4, 5, 6, 7, 8, 9, 10 (and 6 more)" in capsys.readouterr().err


def test_export_data_corrupt_result_file(tmp_path, monkeypatch, capsys):
    cfg, _, extra, _ = _layout("default", tmp_path, monkeypatch)
    with open(os.path.join("results", "run_2.json"), "w") as f:
        f.write("{not json")
    # DOE-016: the error goes to stderr with exit status 1.
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["export-data", "--config", cfg] + extra)
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Corrupt result file" in err
    assert "invalid JSON in config file" not in err


# ---------------------------------------------------------------------------
# export-worksheet
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", LAYOUTS)
def test_export_worksheet_reads_where_analyze_reads(kind, tmp_path, monkeypatch, capsys):
    cfg, results_dir, extra, matrix = _layout(kind, tmp_path, monkeypatch, run_ids={1, 2, 3})
    _run(monkeypatch, ["export-worksheet", "--config", cfg] + extra)
    captured = capsys.readouterr()
    rows = list(csv.DictReader(io.StringIO(captured.out)))
    by_id = {int(r["Run"]): r["y"] for r in rows}
    for run in matrix.runs:
        assert by_id[run.run_id] == (str(_y(run)) if run.run_id <= 3 else "")
    assert (f"3/4 runs have results in '{results_dir}'; "
            f"no results yet for runs: 4 (left blank)") in captured.err


def test_export_worksheet_complete_has_no_note(tmp_path, monkeypatch, capsys):
    cfg, _, extra, _ = _layout("default", tmp_path, monkeypatch)
    _run(monkeypatch, ["export-worksheet", "--config", cfg] + extra)
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------
# calibrate
# ---------------------------------------------------------------------------

SIM = (
    "def model(factors, k1, k2):\n"
    "    a = float(factors['A'])\n"
    "    b = float(factors['B'])\n"
    "    return {'y': k1 * a + k2 * b}\n"
)


def _calibrate(monkeypatch, tmp_path, cfg, extra):
    sim = tmp_path / "model.py"
    sim.write_text(SIM)
    _run(monkeypatch, ["calibrate", "--config", cfg, "--func", f"{sim}:model",
                       "--params", "k1:0.5:0:3", "k2:0.5:0:2"] + extra)


@pytest.mark.parametrize("kind", LAYOUTS)
def test_calibrate_without_observed_uses_results_dir(kind, tmp_path, monkeypatch, capsys):
    cfg, _, extra, _ = _layout(kind, tmp_path, monkeypatch)
    _calibrate(monkeypatch, tmp_path, cfg, extra)
    out = capsys.readouterr().out
    assert "RMSE after : 0.0000" in out
    assert "Warning" not in out


def test_calibrate_reads_design_from_observed_session(tmp_path, monkeypatch, capsys):
    """The observed session's own design wins over out_directory's.

    out_directory holds a design whose run IDs map to different factor
    settings (reversed); before DOE-018 calibrate matched the observed
    results against that design and could not fit."""
    base = str(tmp_path / "out")
    cfg = _config(tmp_path, out_directory=base)
    matrix = _matrix(cfg)
    observed = str(tmp_path / "observed")
    os.makedirs(observed)
    _fill(observed, matrix)
    shuffled = generate_design(load_config(cfg, strict=False))
    values = [r.factor_values for r in shuffled.runs]
    for run, fv in zip(shuffled.runs, reversed(values)):
        run.factor_values = fv
    doe.cli._save_matrix(shuffled, base)
    _calibrate(monkeypatch, tmp_path, cfg, ["--observed", observed])
    assert "RMSE after : 0.0000" in capsys.readouterr().out


def test_calibrate_observed_without_design_falls_back(tmp_path, monkeypatch, capsys):
    """An --observed directory with only run files uses the resolved
    results directory's design (here: --results-dir)."""
    cfg = _config(tmp_path, out_directory=str(tmp_path / "out"))
    matrix = _matrix(cfg)
    design_dir = str(tmp_path / "design")
    doe.cli._save_matrix(matrix, design_dir)
    observed = str(tmp_path / "observed")
    os.makedirs(observed)
    _fill(observed, matrix)
    os.remove(os.path.join(observed, doe.cli._MATRIX_FILENAME))
    _calibrate(monkeypatch, tmp_path, cfg,
               ["--observed", observed, "--results-dir", design_dir])
    out = capsys.readouterr().out
    assert "RMSE after : 0.0000" in out
    assert "Warning" not in out
