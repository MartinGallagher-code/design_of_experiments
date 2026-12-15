# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-033: each crash the end-to-end run and the fuzzers found, fixed.

Every case here raised a traceback (or exited 1 for no reason) before the
fix, and now gives a clean ``Error:`` line, or works.
"""

from __future__ import annotations

import copy
import json
import os

import pytest

from doe.config import load_config
from doe.design import (
    MAX_D_OPTIMAL_WORK, MAX_RUNS, _pb_matrix, _plackett_burman, _taguchi,
    generate_design,
)
from doe.models import DOEConfig, Factor
from tests.end_to_end import run_doe


def _base():
    return {
        "factors": [
            {"name": "temp", "type": "continuous", "levels": ["10", "20"]},
            {"name": "mode", "type": "categorical", "levels": ["a", "b"]},
        ],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial"},
    }


def _cfg(factors, operation, **kw):
    kw.setdefault("block_count", 1)
    return DOEConfig(
        factors=factors, fixed_factors={}, responses=[],
        test_script="", processed_directory="", out_directory="",
        operation=operation, **kw)


def _two_level(k):
    return [Factor(f"f{i}", ["1", "2"], type="continuous") for i in range(k)]


# ---------------------------------------------------------------- the report

def test_analyze_no_plots_writes_report_into_new_directory(tmp_path, monkeypatch):
    """'analyze --no-plots' exited 1: no plot had created the report's
    directory (processed_directory), so writing report.html failed."""
    monkeypatch.chdir(tmp_path)
    assert run_doe(["init", "--template", "reactor_optimization"])[0] == 0
    monkeypatch.chdir(tmp_path / "reactor_optimization")
    assert run_doe(["generate", "--config", "config.json", "--seed", "1"])[0] == 0
    with open("results/design_matrix.json") as f:
        runs = json.load(f)["runs"]
    for r in runs:
        with open(f"results/run_{r['run_id']}.json", "w") as f:
            json.dump({"yield": r["run_id"] * 1.5, "purity": 90 - r["run_id"],
                       "cost": 40 + r["run_id"] % 4}, f)
    assert not os.path.exists("results/analysis")
    status, out, err = run_doe(["analyze", "--config", "config.json", "--no-plots"])
    assert status == 0, err
    assert os.path.isfile("results/analysis/report.html")


# ------------------------------------------------------- config value types

def _edit(path, value):
    """Set raw[path...] = value (path through dicts and list indexes)."""
    def apply(raw):
        node = raw
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
        return raw
    return apply


TYPE_CASES = [
    (_edit(["settings"], []), "'settings' must be an object"),
    (_edit(["metadata"], "x"), "'metadata' must be an object"),
    (_edit(["runner"], 3), "'runner' must be an object"),
    (_edit(["fixed_factors"], ["a"]), "'fixed_factors' must be an object"),
    (_edit(["factors"], None), "'factors' must be a list"),
    (_edit(["responses"], {"y": 1}), "'responses' must be a list"),
    (_edit(["static_settings"], "--a=1"), "'static_settings' must be a list"),
    (_edit(["static_settings"], [1]), "each static_settings entry must be a string"),
    (_edit(["constraints"], "temp > 1"), "'constraints' must be a list"),
    (_edit(["constraints"], [42]), "each constraint must be a string expression"),
    (_edit(["fixed_factors"], {"speed": [1]}), "fixed_factors 'speed' must be"),
    (_edit(["factors", 0], [""]), "first entry (its name) must be a non-empty string"),
    (_edit(["factors", 0], []), "first entry (its name) must be a non-empty string"),
    (_edit(["factors", 0], ["a", [1], 2]), "each level of factor 'a'"),
    (_edit(["factors", 0], 5), "factor 1 must be an object"),
    (_edit(["factors", 0, "name"], None), "factor 1's 'name' must be a non-empty string"),
    (_edit(["factors", 0, "levels"], None), "factor 'temp''s 'levels' must be a list"),
    (_edit(["factors", 0, "levels"], 12), "factor 'temp''s 'levels' must be a list"),
    (_edit(["factors", 0, "levels"], [None, "2"]), "each level of factor 'temp'"),
    (_edit(["factors", 0, "type"], ["continuous"]), "factor 'temp''s 'type'"),
    (_edit(["factors", 0, "unit"], 3), "factor 'temp''s 'unit'"),
    (_edit(["responses", 0], 3), "response 1 must be an object or a name"),
    (_edit(["responses", 0, "name"], ""), "response 1's 'name'"),
    (_edit(["responses", 0, "optimize"], None), "response 'y''s 'optimize'"),
    (_edit(["responses", 0, "weight"], "2"), "response 'y''s 'weight' must be a number"),
    (_edit(["responses", 0, "weight"], True), "response 'y''s 'weight' must be a number"),
    (_edit(["responses", 0, "bounds"], [0]), "response 'y''s 'bounds'"),
    (_edit(["responses", 0, "bounds"], ["0", 1]), "response 'y''s 'bounds'"),
    (_edit(["settings", "operation"], None), "settings.operation must be a string"),
    (_edit(["settings", "out_directory"], []), "settings.out_directory must be a string"),
    (_edit(["settings", "block_count"], 2.5), "settings.block_count must be a whole number"),
    (_edit(["settings", "block_count"], "2"), "settings.block_count must be a whole number"),
    (_edit(["settings", "replicate_center"], None), "settings.replicate_center must be"),
    (_edit(["settings", "lhs_samples"], -1), "settings.lhs_samples must be 0 or more"),
    (_edit(["runner"], {"arg_style": 1}), "runner.arg_style must be a string"),
    (_edit(["adaptive"], []), "'adaptive' must be an object or null"),
    (_edit(["adaptive"], {"strategy": 1}), "adaptive.strategy must be a string"),
    (_edit(["adaptive"], {"response_name": 2}), "adaptive.response_name must be a string"),
    (_edit(["adaptive"], {"batch_size": 0}), "adaptive.batch_size must be a whole number of 1"),
    (_edit(["adaptive"], {"stopping_max_phases": "3"}), "adaptive.stopping_max_phases"),
    (_edit(["adaptive"], {"stopping_power_threshold": None}),
     "adaptive.stopping_power_threshold must be a number"),
]


@pytest.mark.parametrize("edit, message", TYPE_CASES)
def test_wrong_type_is_a_clean_error(edit, message, tmp_path):
    raw = edit(copy.deepcopy(_base()))
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError) as e:
        load_config(str(path), strict=False)
    assert message in str(e.value)
    # And through the CLI: 'Error:' and exit 1, no traceback.
    status, _, err = run_doe(["info", "--config", str(path)])
    assert status == 1
    assert err.startswith("Error: ") and message in err


def test_right_types_still_load(tmp_path):
    """Every optional key at a value of its right type passes the check."""
    raw = _base()
    raw["factors"].append(["legacy", "x", "y"])
    raw["factors"][0].update(description="d", unit="C", dtype="", role="subplot")
    raw["responses"].append("z")
    raw["responses"][0].update(unit="%", description="d", weight=2, bounds=[0, 1.5])
    raw["fixed_factors"] = {"speed": 3, "_comment": ["anything"]}
    raw["static_settings"] = ["--a=1"]
    raw["constraints"] = None
    raw["metadata"] = {"name": "n"}
    raw["runner"] = {"arg_style": "env"}
    raw["settings"].update(test_script="", out_directory="o", block_count=1,
                           lhs_samples=0, replicate_center=0)
    raw["adaptive"] = {"strategy": "refine", "batch_size": 2, "stopping_max_phases": 3,
                       "stopping_effect_threshold": 0.1, "response_name": "y"}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw))
    cfg = load_config(str(path), strict=False)
    assert [f.name for f in cfg.factors] == ["temp", "mode", "legacy"]
    raw["adaptive"] = None
    path.write_text(json.dumps(raw))
    assert load_config(str(path), strict=False).adaptive is None


# ------------------------------------------------------------- design size

@pytest.mark.parametrize("factors, operation, extra", [
    (_two_level(30), "full_factorial", {}),
    ([Factor("a", [str(i) for i in range(MAX_RUNS + 1)], type="ordinal")],
     "full_factorial", {}),
    (_two_level(20), "central_composite", {}),
    (_two_level(25), "mixture_simplex_centroid", {}),
    (_two_level(12), "linear_sweep", {}),
    (_two_level(12), "log_sweep", {"sweep_points": 4}),
    ([Factor("w", ["a", "b"], role="whole_plot")] + _two_level(17), "split_plot",
     {"whole_plot_replicates": 1}),
    (_two_level(3), "latin_hypercube", {"lhs_samples": 10 ** 6}),
    (_two_level(3), "box_behnken", {"replicate_center": 10 ** 6}),
    (_two_level(3), "plackett_burman", {"block_count": 10 ** 6}),
])
def test_too_many_runs_is_refused(factors, operation, extra):
    """These ran until memory ran out (64 factors, 100,000 levels, a
    million centre points)."""
    with pytest.raises(ValueError, match="more than doe builds"):
        generate_design(_cfg(factors, operation, **extra))


def test_integer_sweep_counts_every_whole_number():
    f = Factor("n", ["1", "300000"], type="continuous", dtype="int")
    with pytest.raises(ValueError, match="300,000 runs"):
        generate_design(_cfg([f], "linear_sweep"))
    small = generate_design(_cfg([Factor("n", ["5", "1"], type="continuous",
                                         dtype="int")], "linear_sweep"))
    assert small.runs == []


def test_integer_sweep_needs_finite_levels():
    f = Factor("n", ["0", "inf"], type="continuous", dtype="int")
    with pytest.raises(ValueError, match="finite numbers"):
        generate_design(_cfg([f], "linear_sweep"))


def test_d_optimal_search_too_big_is_refused():
    """12 two-level factors: 3^12 candidates, which ran for hours."""
    with pytest.raises(ValueError, match="candidate points"):
        generate_design(_cfg(_two_level(12), "d_optimal"))
    # More candidates than the limit allows, but fewer than the runs: all
    # are used and there is no search.
    many_runs = _cfg(_two_level(4), "d_optimal", lhs_samples=MAX_D_OPTIMAL_WORK)
    with pytest.raises(ValueError, match="more than doe builds"):
        generate_design(many_runs)
    assert len(generate_design(_cfg(_two_level(4), "d_optimal")).runs) == 8


def test_sizes_under_the_limits_still_build():
    assert len(generate_design(_cfg(_two_level(10), "full_factorial")).runs) == 1024
    assert len(generate_design(_cfg(_two_level(6), "d_optimal")).runs) == 12


# --------------------------------------------- Plackett-Burman and Taguchi

@pytest.mark.parametrize("k", [24, 27, 40, 48, 64])
def test_plackett_burman_any_factor_count(k):
    """pyDOE3's pbdesign failed an assertion for these factor counts."""
    import numpy as np
    import pyDOE3
    m = _pb_matrix(pyDOE3, k)
    assert m.shape[1] == k and m.shape[0] % 4 == 0
    # Still orthogonal: every pair of columns is balanced.
    assert np.allclose(m.T @ m, m.shape[0] * np.eye(k))
    runs = _plackett_burman(_cfg(_two_level(k), "plackett_burman"))
    assert len(runs) == m.shape[0]


def test_taguchi_with_no_array_is_a_clean_error():
    """No orthogonal array fits 64 factors: the old fallback called
    pyDOE3.taguchi_design without its array name (a TypeError)."""
    with pytest.raises(ValueError, match="No Taguchi orthogonal array has room"):
        _taguchi(_cfg(_two_level(64), "taguchi"))


# ------------------------------------------------------------------ the CLI

@pytest.mark.parametrize("argv, message", [
    (["suggest", "--factors", "99999999999", "--budget", "16"],
     "--factors must be between 1 and 1000"),
    (["suggest", "--factors", "3", "--responses", "0", "--budget", "16"],
     "--responses must be between 1 and 1000"),
    (["suggest", "--factors", "3", "--responses", "5000", "--budget", "16"],
     "--responses must be between 1 and 1000"),
    (["init", "--factors", "5000", "--budget", "16"],
     "--factors must be between 1 and 1000"),
])
def test_huge_counts_are_refused(argv, message, tmp_path, monkeypatch):
    """'suggest --factors 99999999999' built a list of that many factor
    kinds and ran out of memory."""
    monkeypatch.chdir(tmp_path)
    status, _, err = run_doe(argv)
    assert status == 1
    assert f"Error: {message}" in err
    assert not os.path.exists("config.json")


def test_config_that_is_a_directory(tmp_path, monkeypatch):
    """'--config .' raised IsADirectoryError: only an OSError saying 'No such
    file or directory' became a message; every OSError does now."""
    monkeypatch.chdir(tmp_path)
    status, _, err = run_doe(["trend", "--config", ".", "--sessions", "x"])
    assert status == 1
    assert err.startswith("Error: ") and "Is a directory" in err


def _reactor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert run_doe(["init", "--template", "reactor_optimization"])[0] == 0
    monkeypatch.chdir(tmp_path / "reactor_optimization")
    assert run_doe(["generate", "--config", "config.json", "--seed", "1"])[0] == 0


@pytest.mark.parametrize("argv, message", [
    (["augment", "--config", "config.json", "--type", "center_points",
      "--center", "99999999999"], "--center 99,999,999,999 is more runs"),
    (["next-batch", "--config", "config.json", "--batch-size", "99999999999"],
     "the batch size 99,999,999,999 is more runs"),
    (["simulate", "--config", "config.json", "--func", "1:2:3"],
     "Could not import simulator module '1:2'"),
    (["simulate", "--config", "config.json", "--func", "nosuchmodule_x:run"],
     "Could not import simulator module 'nosuchmodule_x'"),
    (["simulate", "--config", "config.json", "--func", "math:pi"],
     "Simulator target 'math:pi' is not callable"),
    (["simulate", "--config", "config.json", "--func", "math:nothere"],
     "Simulator module has no 'nothere' attribute"),
])
def test_cli_values_that_crashed(argv, message, tmp_path, monkeypatch):
    """Each of these hung (a centre-run or batch count in the billions) or
    raised a traceback (a simulator target that does not import or is not a
    function)."""
    _reactor(tmp_path, monkeypatch)
    status, _, err = run_doe(argv)
    assert status == 1, err
    assert f"Error: {message}" in err


def test_analyze_without_results_has_an_error_line(tmp_path, monkeypatch):
    """The missing-results guidance exited 1 with no 'Error:' line."""
    _reactor(tmp_path, monkeypatch)
    for command in ("analyze", "optimize", "report"):
        status, _, err = run_doe([command, "--config", "config.json"])
        assert status == 1
        assert err.startswith("Error: No results found in"), err


def test_bare_doe_says_why_it_failed():
    status, out, err = run_doe([])
    assert status == 1
    assert "usage:" in out
    assert err.startswith("Error: no command given")


def test_sensitivity_sample_count_is_capped(tmp_path, monkeypatch):
    """'sensitivity --n-samples 99999999999' asked numpy for 4 TiB: a
    MemoryError traceback on Linux (found by the CLI fuzz in CI)."""
    _reactor(tmp_path, monkeypatch)
    status, _, err = run_doe(["sensitivity", "--config", "config.json",
                              "--n-samples", "99999999999"])
    assert status == 1
    assert err.startswith("Error: --n-samples must be at most 100,000")


def test_memory_error_is_a_clean_error(tmp_path, monkeypatch):
    """A MemoryError (numpy on Linux, for an allocation it cannot make) is
    an 'Error:' line and exit 1, not a traceback."""
    import doe.cli

    def _raise(*a, **k):
        raise MemoryError("Unable to allocate 4.37 TiB")

    _reactor(tmp_path, monkeypatch)
    monkeypatch.setattr(doe.cli, "generate_design", _raise)
    status, _, err = run_doe(["info", "--config", "config.json"])
    assert status == 1
    assert err.startswith("Error: not enough memory for this (Unable to allocate")
