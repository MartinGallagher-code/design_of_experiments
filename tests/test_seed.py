# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""``--seed`` reaches the design on every command that offers it (DOE-017).

Each command that builds or rebuilds a design must give the same output for
the same seed and, where the seed drives randomness, a different output for
a different seed. Commands that only rebuild the design when
``design_matrix.json`` is missing say so when a seed is given anyway.
"""

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import doe.cli
from doe.config import load_config
from doe.design import augment_design, generate_design


FACTORS = [
    {"name": "A", "type": "continuous", "levels": ["1", "2"]},
    {"name": "B", "type": "continuous", "levels": ["10", "20"]},
    {"name": "C", "type": "continuous", "levels": ["100", "200"]},
]


def _config(tmp_path, operation="full_factorial", extra=None, name="config.json",
            results="results"):
    settings = {
        "operation": operation, "block_count": 1, "test_script": "",
        "out_directory": str(tmp_path / results),
    }
    settings.update(extra or {})
    path = tmp_path / name
    path.write_text(json.dumps({
        "factors": FACTORS,
        "responses": [{"name": "response", "optimize": "maximize"}],
        "settings": settings,
    }))
    return str(path)


def _run(monkeypatch, capsys, argv):
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()
    return capsys.readouterr()


def _order(matrix):
    return [tuple(sorted(r.factor_values.items())) for r in matrix.runs]


# ---------------------------------------------------------------------------
# doe info
# ---------------------------------------------------------------------------

def test_info_same_seed_same_design_different_seed_differs(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    first = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "7"]).out
    again = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "7"]).out
    other = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "8"]).out
    assert first == again
    assert first != other


def test_info_matches_generate_with_the_same_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    info = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "7"]).out
    gen = _run(monkeypatch, capsys,
               ["generate", "--config", cfg, "--seed", "7", "--dry-run"]).out
    # Both print the same design table (generate --dry-run prints no metrics).
    assert gen.strip() in info


def test_info_latin_hypercube_points_follow_the_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, operation="latin_hypercube", extra={"lhs_samples": 6})
    first = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "3"]).out
    again = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "3"]).out
    other = _run(monkeypatch, capsys, ["info", "--config", cfg, "--seed", "4"]).out
    assert first == again
    assert first != other


# ---------------------------------------------------------------------------
# Commands that regenerate the design only when design_matrix.json is missing
# ---------------------------------------------------------------------------

def test_export_worksheet_regenerates_with_the_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    argv = ["export-worksheet", "--config", cfg, "--seed"]
    first = _run(monkeypatch, capsys, argv + ["7"])
    again = _run(monkeypatch, capsys, argv + ["7"])
    other = _run(monkeypatch, capsys, argv + ["8"])
    # DOE-023: the warning goes to stderr, so the exported CSV stays clean.
    assert "Regenerating design with seed 7" in first.err
    assert "Regenerating" not in first.out
    assert first.out.splitlines()[0].startswith("Run")
    assert first.out == again.out
    assert first.out != other.out
    # The regenerated design is generate's design for that seed.
    expected = generate_design(load_config(cfg, strict=False), seed=7)
    rows = [line for line in first.out.splitlines() if line[:1].isdigit()]
    for row, run in zip(rows, expected.runs):
        assert row.startswith(f"{run.run_id},")
        for value in run.factor_values.values():
            assert value in row.split(",")


def test_export_data_regenerates_with_the_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    # DOE-018: --partial still stops when no run has results, so give run 1 one.
    os.makedirs(tmp_path / "results")
    (tmp_path / "results" / "run_1.json").write_text(json.dumps({"response": 1.0}))
    argv = ["export-data", "--config", cfg, "--partial", "--seed"]
    first = _run(monkeypatch, capsys, argv + ["7"]).out
    again = _run(monkeypatch, capsys, argv + ["7"]).out
    other = _run(monkeypatch, capsys, argv + ["8"]).out
    assert first == again
    assert first != other


def test_status_regenerates_with_the_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    seen = []
    real = doe.cli.generate_design

    def spy(cfg_obj, seed=None):
        seen.append(seed)
        return real(cfg_obj, seed=seed)

    monkeypatch.setattr(doe.cli, "generate_design", spy)
    err = _run(monkeypatch, capsys, ["status", "--config", cfg, "--seed", "5"]).err
    assert seen == [5]
    assert "Regenerating design with seed 5" in err


def test_record_regenerates_with_the_seed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *a, **k: "1.0")

    def record(seed, results):
        cfg = _config(tmp_path, name=f"{results}.json", results=results)
        out = _run(monkeypatch, capsys,
                   ["record", "--config", cfg, "--run", "1", "--seed", seed]).out
        return out.replace(str(tmp_path / results), "<dir>")

    first = record("7", "a")
    assert first == record("7", "b")
    assert first != record("8", "c")
    cfg = _config(tmp_path)
    run1 = generate_design(load_config(cfg, strict=False), seed=7).runs[0]
    for name, value in run1.factor_values.items():
        assert f"{name}" in first and value in first


def test_simulate_regenerates_with_the_seed(tmp_path, monkeypatch, capsys):
    sim_py = tmp_path / "sim_mod.py"
    sim_py.write_text(
        "def run(factors):\n"
        "    return {'response': float(factors['A']) + 10 * float(factors['B'])"
        " + 100 * float(factors['C'])}\n"
    )

    def results(seed, sub):
        out = str(tmp_path / sub)
        cfg = _config(tmp_path)
        _run(monkeypatch, capsys, ["simulate", "--config", cfg, "--func",
                                   f"{sim_py}:run", "--results-dir", out,
                                   "--seed", seed])
        return [json.loads((Path(out) / f"run_{i}.json").read_text())["response"]
                for i in range(1, 9)]

    assert results("7", "a") == results("7", "b")
    assert results("7", "c") != results("8", "d")


def test_calibrate_regenerates_with_the_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    seen = []
    real = doe.cli.generate_design

    def spy(cfg_obj, seed=None):
        seen.append(seed)
        return real(cfg_obj, seed=seed)

    monkeypatch.setattr(doe.cli, "generate_design", spy)
    expected = generate_design(load_config(cfg, strict=False), seed=9)
    observed = tmp_path / "observed"
    observed.mkdir()
    for run in expected.runs:
        value = 2.0 * float(run.factor_values["A"]) + float(run.factor_values["B"])
        (observed / f"run_{run.run_id}.json").write_text(json.dumps({"response": value}))
    sim_py = tmp_path / "model.py"
    sim_py.write_text(
        "def model(factors, k1, k2):\n"
        "    return {'response': k1 * float(factors['A']) + k2 * float(factors['B'])}\n"
    )
    out = _run(monkeypatch, capsys, [
        "calibrate", "--config", cfg, "--func", f"{sim_py}:model",
        "--params", "k1:1:0:3", "k2:0.5:0:2", "--observed", str(observed),
        "--seed", "9"]).out
    assert seen == [9]
    # Observed values were written against seed 9's run IDs, so the fit is exact.
    assert "RMSE after : 0.0000" in out


def test_regenerate_without_seed_says_so(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    err = _run(monkeypatch, capsys, ["status", "--config", cfg]).err
    assert "Regenerating design without a seed" in err


def test_seed_with_a_saved_matrix_is_reported_ignored(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    saved = generate_design(load_config(cfg, strict=False), seed=1)
    doe.cli._save_matrix(saved, str(tmp_path / "results"))
    res = _run(monkeypatch, capsys,
               ["export-worksheet", "--config", cfg, "--seed", "7"])
    assert "--seed 7 ignored" in res.err
    assert "ignored" not in res.out
    base = _run(monkeypatch, capsys, ["export-worksheet", "--config", cfg])
    assert res.out == base.out
    # DOE-018: the worksheet notes the runs with no results on stderr.
    assert "ignored" not in base.err


# ---------------------------------------------------------------------------
# augment
# ---------------------------------------------------------------------------

def _base(tmp_path):
    cfg = load_config(_config(tmp_path), strict=False)
    return cfg, generate_design(cfg, seed=1)


def test_augment_design_seed_randomises_the_new_block(tmp_path):
    cfg, base = _base(tmp_path)
    one = augment_design(base, cfg, "fold_over", seed=7)
    two = augment_design(base, cfg, "fold_over", seed=7)
    three = augment_design(base, cfg, "fold_over", seed=8)
    n = len(base.runs)
    assert _order(one) == _order(two)
    assert _order(one)[n:] != _order(three)[n:]
    # Existing runs untouched; new runs renumbered after them, in one block.
    assert _order(one)[:n] == _order(base)
    assert [r.run_id for r in one.runs] == list(range(1, 2 * n + 1))
    assert {r.block_id for r in one.runs[n:]} == {max(r.block_id for r in base.runs) + 1}
    # Same set of fold-over runs whatever the order.
    assert sorted(_order(one)[n:]) == sorted(_order(three)[n:])
    assert one.metadata["seed"] == 7


def test_augment_d_optimal_seed_is_repeatable(tmp_path):
    cfg, base = _base(tmp_path)
    cfg.lhs_samples = 4
    one = augment_design(base, cfg, "d_optimal", seed=3)
    two = augment_design(base, cfg, "d_optimal", seed=3)
    assert _order(one) == _order(two)
    assert len(one.runs) == len(base.runs) + 4


def test_augment_cli_passes_the_seed(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path)
    out_dir = tmp_path / "results"
    base = generate_design(load_config(cfg, strict=False), seed=1)

    def augmented(seed):
        doe.cli._save_matrix(base, str(out_dir))
        _run(monkeypatch, capsys, ["augment", "--config", cfg, "--type",
                                   "fold_over", "--output",
                                   str(tmp_path / "aug.sh"), "--seed", seed])
        return json.loads((out_dir / "design_matrix.json").read_text())["runs"]

    assert augmented("7") == augmented("7")
    assert augmented("7") != augmented("8")
    assert os.path.isfile(tmp_path / "aug.sh")
