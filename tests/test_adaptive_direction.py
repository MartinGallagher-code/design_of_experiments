# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""``refine`` centres on the best run for the response's direction (DOE-004).

``_refine_strategy`` once took the largest response whatever the response's
``optimize`` said. For a response to minimise, ``refine``, ``balanced``'s
refine half and ``model_guided``'s fallback to ``refine`` therefore spent
the next batch beside the *worst* point measured.

The reproduction is the one the bug was found with: a two-factor central
composite design over 0..10 (seed 1, 16 runs) with
``cost = (x-1)^2 + (y-1)^2``. Its best point is (0, 0), cost 2, and its
worst is (10, 10), cost 162. ``refine`` moves each factor at most a quarter
of its range from the run it centres on, so every new point lies within 2.5
of that run.
"""

import json
import os
import sys

import numpy as np
import pytest

import doe.cli
from doe.adaptive import AdaptiveConfig, _refine_strategy, plan_next_batch
from doe.config import load_config
from doe.design import generate_design
from doe.models import DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cost(x, y):
    return (x - 1) ** 2 + (y - 1) ** 2


def _write_config(tmp_path, responses, adaptive=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "t.sh"
    script.write_text("#!/bin/sh\n")
    cfg = {
        "factors": [
            {"name": "x", "type": "continuous", "levels": ["0", "10"]},
            {"name": "y", "type": "continuous", "levels": ["0", "10"]},
        ],
        "responses": responses,
        "settings": {
            "operation": "central_composite",
            "test_script": str(script),
            "out_directory": str(tmp_path / "results"),
        },
    }
    if adaptive is not None:
        cfg["adaptive"] = adaptive
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return str(path)


def _write_results(results_dir, runs):
    """``cost`` (best low, at (0, 0)) and ``throughput`` (best high, at (10, 10))."""
    os.makedirs(results_dir, exist_ok=True)
    for run in runs:
        x = float(run.factor_values["x"])
        y = float(run.factor_values["y"])
        with open(os.path.join(results_dir, f"run_{run.run_id}.json"), "w") as f:
            json.dump({"cost": _cost(x, y), "throughput": x + y}, f)


def _setup(tmp_path, responses):
    cfg = load_config(_write_config(tmp_path, responses))
    matrix = generate_design(cfg, seed=1)
    _write_results(cfg.out_directory, matrix.runs)
    return cfg, matrix


def _next(tmp_path, responses, strategy, batch_size=4, response_name=None):
    cfg, matrix = _setup(tmp_path, responses)
    adaptive_cfg = AdaptiveConfig(strategy=strategy, batch_size=batch_size,
                                  response_name=response_name)
    new_matrix, _state = plan_next_batch(matrix, cfg, adaptive_cfg,
                                         results_dir=cfg.out_directory, seed=3)
    return _points(new_matrix.runs)


def _points(runs):
    return [(float(r.factor_values["x"]), float(r.factor_values["y"])) for r in runs]


def _near_lowest(points):
    """Every point within refine's reach of (0, 0), the lowest cost."""
    return bool(points) and all(x <= 2.5 and y <= 2.5 for x, y in points)


def _near_highest(points):
    """Every point within refine's reach of (10, 10), the highest value."""
    return bool(points) and all(x >= 7.5 and y >= 7.5 for x, y in points)


COST_MIN = {"name": "cost", "optimize": "minimize"}
COST_MAX = {"name": "cost", "optimize": "maximize"}
COST_DEFAULT = {"name": "cost"}
THROUGHPUT_MAX = {"name": "throughput", "optimize": "maximize"}


def _raise(*_args, **_kwargs):
    raise RuntimeError("forced failure")


# ---------------------------------------------------------------------------
# The reproduction, as it was found: through the command line
# ---------------------------------------------------------------------------

def test_reproduction_through_the_cli(tmp_path, monkeypatch, capsys):
    """``doe next-batch --strategy refine`` for a response to minimise."""
    monkeypatch.chdir(tmp_path)
    config = _write_config(tmp_path, [COST_MIN])
    monkeypatch.setattr(sys, "argv", [
        "doe", "generate", "--config", config, "--seed", "1",
        "--output", str(tmp_path / "run.sh")])
    doe.cli.main()
    results_dir = str(tmp_path / "results")
    initial = doe.cli._load_matrix(results_dir)
    assert initial is not None and len(initial.runs) == 16
    _write_results(results_dir, initial.runs)

    monkeypatch.setattr(sys, "argv", [
        "doe", "next-batch", "--config", config, "--strategy", "refine",
        "--batch-size", "4", "--seed", "3", "--output", str(tmp_path / "nb.sh")])
    doe.cli.main()
    assert "Phase 1: generated 4 new runs" in capsys.readouterr().out
    updated = doe.cli._load_matrix(results_dir)
    assert updated is not None
    new = _points([r for r in updated.runs if r.run_id > 16])
    assert len(new) == 4
    # Before DOE-004 all four sat beside (10, 10), the worst point measured.
    assert _near_lowest(new), new


# ---------------------------------------------------------------------------
# refine
# ---------------------------------------------------------------------------

def test_refine_minimize_centres_on_lowest(tmp_path):
    points = _next(tmp_path, [COST_MIN], "refine")
    assert len(points) == 4
    assert _near_lowest(points), points


def test_refine_maximize_centres_on_highest(tmp_path):
    points = _next(tmp_path, [COST_MAX], "refine")
    assert len(points) == 4
    assert _near_highest(points), points


def test_refine_without_optimize_maximises(tmp_path):
    """A response that gives no ``optimize`` is maximised, as before."""
    default = _next(tmp_path / "default", [COST_DEFAULT], "refine")
    maximize = _next(tmp_path / "maximize", [COST_MAX], "refine")
    assert _near_highest(default), default
    assert default == maximize


# ---------------------------------------------------------------------------
# balanced, and model_guided's fallback to refine
# ---------------------------------------------------------------------------

def test_balanced_refine_half_follows_direction(tmp_path):
    lowest = _next(tmp_path / "min", [COST_MIN], "balanced")
    highest = _next(tmp_path / "max", [COST_MAX], "balanced")
    assert len(lowest) == len(highest) == 4
    # batch_size 4: the first two are refine's, the last two explore's.
    assert _near_lowest(lowest[:2]), lowest
    assert _near_highest(highest[:2]), highest
    # The direction changes refine's half and nothing else.
    assert lowest[2:] == highest[2:]


@pytest.mark.parametrize("response, near", [
    (COST_MIN, _near_lowest),
    (COST_MAX, _near_highest),
])
def test_model_guided_fallback_follows_direction(tmp_path, monkeypatch, response, near):
    """``fit_rsm`` failing sends ``model_guided`` to ``refine``."""
    monkeypatch.setattr("doe.rsm.fit_rsm", _raise)
    points = _next(tmp_path, [response], "model_guided")
    assert len(points) == 4
    assert near(points), points


def test_bayesian_fallback_chain_follows_direction(tmp_path, monkeypatch):
    """GP fit fails -> ``model_guided``; its fit fails too -> ``refine``."""
    monkeypatch.setattr("doe.bo.fit_gp", _raise)
    monkeypatch.setattr("doe.rsm.fit_rsm", _raise)
    points = _next(tmp_path, [COST_MIN], "bayesian")
    assert len(points) == 4
    assert _near_lowest(points), points


# ---------------------------------------------------------------------------
# Several responses: the direction is the chosen response's
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("responses, response_name, near", [
    # No response_name: the first response is used, with its own direction.
    ([THROUGHPUT_MAX, COST_MIN], None, _near_highest),
    ([COST_MIN, THROUGHPUT_MAX], None, _near_lowest),
    # response_name picks the response, and its direction comes with it.
    ([THROUGHPUT_MAX, COST_MIN], "cost", _near_lowest),
    ([COST_MIN, THROUGHPUT_MAX], "throughput", _near_highest),
])
def test_direction_follows_the_chosen_response(tmp_path, responses, response_name, near):
    points = _next(tmp_path, responses, "refine", response_name=response_name)
    assert len(points) == 4
    assert near(points), points


# ---------------------------------------------------------------------------
# _refine_strategy itself
# ---------------------------------------------------------------------------

class TestRefineStrategyDirection:
    """A categorical factor stays at the centre run's level, which names it."""

    FACTORS = [
        Factor(name="num", levels=["0", "10"], type="continuous"),
        Factor(name="cat", levels=["a", "b"], type="categorical"),
    ]
    RUNS = [
        ExperimentRun(run_id=1, block_id=1, factor_values={"num": "0", "cat": "a"}),
        ExperimentRun(run_id=2, block_id=1, factor_values={"num": "10", "cat": "b"}),
    ]
    RESPONSES = {1: 1.0, 2: 9.0}

    def _refine(self, **kwargs):
        cfg = DOEConfig(
            factors=self.FACTORS, fixed_factors={},
            responses=[ResponseVar(name="y")], block_count=1, test_script="",
            operation="full_factorial", processed_directory="", out_directory="")
        matrix = DesignMatrix(runs=[], factor_names=["num", "cat"], operation="x")
        return _refine_strategy(
            self.RUNS, self.RESPONSES, cfg, matrix, batch_size=3,
            rng=np.random.default_rng(0), start_run_id=2, **kwargs)

    def test_minimize_centres_on_the_smallest_response(self):
        out = self._refine(direction="minimize")
        assert [r.run_id for r in out] == [3, 4, 5]
        assert all(r.factor_values["cat"] == "a" for r in out)
        assert all(float(r.factor_values["num"]) <= 2.5 for r in out)

    def test_maximize_centres_on_the_largest_response(self):
        out = self._refine(direction="maximize")
        assert all(r.factor_values["cat"] == "b" for r in out)
        assert all(float(r.factor_values["num"]) >= 7.5 for r in out)

    def test_direction_defaults_to_maximize(self):
        default = self._refine()
        maximize = self._refine(direction="maximize")
        assert [r.factor_values for r in default] == [r.factor_values for r in maximize]
