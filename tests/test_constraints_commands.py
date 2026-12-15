# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Constraints apply to every command that proposes runs (DOE-019).

Before DOE-019 only ``generate`` applied ``constraints``: ``next-batch``,
``augment`` and ``optimize`` proposed runs that broke them, and a constraint
naming a fixed factor failed with "unknown factor".

The set-up throughout: two factors ``x`` and ``y`` over 0..10, a fixed
factor ``z = 2``, and the constraint ``x + y + z <= 10``. The initial design
is generated without the constraint (it is added "in flight", as in the
book's example) and ``gain = -(x-10)^2 - (y-10)^2`` is maximised: its
unconstrained optimum (10, 10) breaks the constraint, and its optimum
within it is (4, 4), where ``gain`` is -72.
"""

import json
import os
import sys

import pytest

import doe.cli
from doe.adaptive import AdaptiveConfig, _feasible_batch, plan_next_batch
from doe.config import load_config
from doe.constraints import broken_constraint, feasibility_check, filter_runs, parse_constraints
from doe.design import augment_design, generate_design
from doe.models import ExperimentRun, Factor
from doe.rsm import RSMModel, optimize_surface

CONSTRAINT = "x + y + z <= 10"
FIXED = {"z": "2"}


def _gain(x, y):
    return -(x - 10) ** 2 - (y - 10) ** 2


def _feasible(run_or_values):
    values = getattr(run_or_values, "factor_values", run_or_values)
    return float(values["x"]) + float(values["y"]) + 2 <= 10


def _write_config(tmp_path, constraints, operation="central_composite", levels=("0", "10")):
    script = tmp_path / "t.sh"
    script.write_text("#!/bin/sh\n")
    cfg = {
        "factors": [
            {"name": "x", "type": "continuous", "levels": list(levels)},
            {"name": "y", "type": "continuous", "levels": list(levels)},
        ],
        "fixed_factors": FIXED,
        "responses": [
            {"name": "gain", "optimize": "maximize"},
            {"name": "cost", "optimize": "minimize"},
        ],
        "constraints": constraints,
        "settings": {
            "operation": operation,
            "test_script": str(script),
            "out_directory": str(tmp_path / "results"),
        },
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return str(path)


def _write_results(results_dir, runs):
    os.makedirs(results_dir, exist_ok=True)
    for run in runs:
        x = float(run.factor_values["x"])
        y = float(run.factor_values["y"])
        with open(os.path.join(results_dir, f"run_{run.run_id}.json"), "w") as f:
            json.dump({"gain": _gain(x, y), "cost": x + 2 * y}, f)


def _in_flight(tmp_path, constraints=(CONSTRAINT,), operation="central_composite"):
    """The initial design and its results without the constraint, and the
    config with it."""
    initial = load_config(_write_config(tmp_path, [], operation=operation))
    matrix = generate_design(initial, seed=1)
    _write_results(initial.out_directory, matrix.runs)
    doe.cli._save_matrix(matrix, initial.out_directory)
    cfg = load_config(_write_config(tmp_path, list(constraints), operation=operation))
    return cfg, matrix


# ---------------------------------------------------------------------------
# Constraints may name fixed factors
# ---------------------------------------------------------------------------

def test_broken_constraint_binds_fixed_factors():
    parsed = parse_constraints([CONSTRAINT])
    assert broken_constraint({"x": "4", "y": "4"}, parsed, FIXED) is None
    assert broken_constraint({"x": "5", "y": "4"}, parsed, FIXED) == CONSTRAINT
    # The fixed value is the one the runner passes last, so it wins.
    assert broken_constraint({"x": "4", "y": "4", "z": "0"}, parsed, {"z": "9"}) == CONSTRAINT


def test_feasibility_check_is_none_without_constraints():
    assert feasibility_check([], FIXED) is None
    assert feasibility_check(None) is None


def test_filter_runs_with_fixed_factor():
    runs = [ExperimentRun(1, 1, {"x": "4", "y": "4"}), ExperimentRun(2, 1, {"x": "5", "y": "5"})]
    kept, dropped = filter_runs(runs, [CONSTRAINT], FIXED)
    assert [r.run_id for r in kept] == [1] and [r.run_id for r in dropped] == [2]


def test_generate_with_constraint_naming_a_fixed_factor(tmp_path, capsys):
    """Before DOE-019: ConstraintError, "references unknown factor: name 'z'"."""
    cfg = load_config(_write_config(tmp_path, [CONSTRAINT], operation="full_factorial",
                                    levels=("0", "4", "10")))
    matrix = generate_design(cfg, seed=1)
    assert matrix.runs and all(_feasible(r) for r in matrix.runs)
    assert "Constraints removed" in capsys.readouterr().err  # a message: stderr


# ---------------------------------------------------------------------------
# next-batch
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("strategy", [
    "refine", "explore", "balanced", "model_guided", "bayesian", "multi_objective",
])
def test_next_batch_proposes_only_feasible_runs(tmp_path, strategy):
    cfg, matrix = _in_flight(tmp_path)
    new, state = plan_next_batch(
        matrix, cfg, AdaptiveConfig(strategy=strategy, batch_size=6), seed=7)
    assert not state.should_stop
    assert len(new.runs) == 6, new.runs
    assert all(_feasible(r) for r in new.runs), [r.factor_values for r in new.runs]
    first = max(r.run_id for r in matrix.runs)
    assert [r.run_id for r in new.runs] == list(range(first + 1, first + 7))


def test_next_batch_without_constraints_is_unchanged(tmp_path):
    """No constraints: the same seeded batch as before, nothing dropped."""
    cfg, matrix = _in_flight(tmp_path, constraints=())
    new, _ = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="explore", batch_size=4), seed=7)
    assert new.metadata["n_infeasible_dropped"] == 0
    assert len(new.runs) == 4


def test_next_batch_reports_when_no_replacement_is_found(tmp_path, capsys):
    cfg, matrix = _in_flight(tmp_path, constraints=("x < -1",))
    new, _ = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="balanced", batch_size=2), seed=7)
    assert new.runs == []
    assert new.metadata["n_infeasible_dropped"] == 2
    out = capsys.readouterr().err
    assert "Constraints removed 2 proposed run(s)" in out
    assert "no feasible replacement found for the other 2" in out


def test_feasible_batch_draws_replacements_and_reports(tmp_path, capsys):
    """A strategy that cannot redraw (model_guided proposes its optimum each
    time): the infeasible runs are replaced from larger draws, the repeated
    optimum is not added twice, and seeded strategies get a new seed."""
    seeds = []
    good = {"x": "1", "y": "1"}

    def propose(n, first_id, seed):
        seeds.append(seed)
        runs = [ExperimentRun(first_id + 1, 1, dict(good))]
        runs += [ExperimentRun(first_id + 2 + i, 1, {"x": str(i % 4), "y": "9" if i % 2 else "0"})
                 for i in range(n - 1)]
        return runs

    feasible = feasibility_check([CONSTRAINT], FIXED)
    proposed = [ExperimentRun(11, 1, dict(good)), ExperimentRun(12, 1, {"x": "9", "y": "9"}),
                ExperimentRun(13, 1, {"x": "9", "y": "0"})]
    kept, dropped = _feasible_batch(propose, proposed, feasible, 3, 10, 5)
    assert dropped == 2
    assert [r.run_id for r in kept] == [11, 12, 13]
    assert all(_feasible(r) for r in kept)
    assert len({tuple(sorted(r.factor_values.items())) for r in kept}) == 3
    assert seeds[0] == 6
    kept, _ = _feasible_batch(propose, proposed, feasible, 3, 10, None)
    assert seeds[-1] is None


def test_next_batch_cli_reports_dropped_runs(tmp_path, monkeypatch, capsys):
    cfg, _matrix = _in_flight(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "doe", "next-batch", "--config", str(tmp_path / "config.json"),
        "--strategy", "model_guided", "--batch-size", "4", "--seed", "3",
        "--output", str(tmp_path / "nb.sh")])
    doe.cli.main()
    assert "Phase 1: generated 4 new runs" in capsys.readouterr().out
    updated = doe.cli._load_matrix(cfg.out_directory)
    new = [r for r in updated.runs if r.run_id > len(_matrix.runs)]
    assert len(new) == 4 and all(_feasible(r) for r in new)


# ---------------------------------------------------------------------------
# augment
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("augment_type", ["fold_over", "star_points", "center_points"])
def test_augment_drops_and_reports_infeasible_runs(tmp_path, capsys, augment_type):
    cfg, matrix = _in_flight(tmp_path, constraints=("x + y + z <= 9",),
                             operation="full_factorial")
    capsys.readouterr()
    # Rotatable star points leave 0..10; clamped, the ones that break the
    # constraint are dropped (DOE-015 refuses them by default).
    extra = {"out_of_range": "clamp"} if augment_type == "star_points" else {}
    augmented = augment_design(matrix, cfg, augment_type=augment_type, **extra)
    added = augmented.runs[len(matrix.runs):]
    assert all(float(r.factor_values["x"]) + float(r.factor_values["y"]) + 2 <= 9 for r in added)
    assert augmented.metadata["n_infeasible_dropped"] > 0
    assert augmented.metadata["n_augmented_runs"] == len(added)
    assert f"new {augment_type} run(s)" in capsys.readouterr().err
    assert [r.run_id for r in added] == list(range(len(matrix.runs) + 1,
                                                   len(matrix.runs) + 1 + len(added)))


def test_augment_d_optimal_chooses_only_feasible_candidates(tmp_path, capsys):
    cfg, matrix = _in_flight(tmp_path, operation="full_factorial")
    capsys.readouterr()
    augmented = augment_design(matrix, cfg, augment_type="d_optimal")
    added = augmented.runs[len(matrix.runs):]
    assert added and all(_feasible(r) for r in added)
    assert augmented.metadata["n_infeasible_dropped"] == 0
    assert "Constraints removed" not in capsys.readouterr().out


def test_augment_feasible_runs_are_kept_untouched(tmp_path):
    cfg, matrix = _in_flight(tmp_path, constraints=("x + y + z <= 100",),
                             operation="full_factorial")
    augmented = augment_design(matrix, cfg, augment_type="center_points")
    assert augmented.metadata["n_infeasible_dropped"] == 0
    assert augmented.metadata["n_augmented_runs"] == 3


# ---------------------------------------------------------------------------
# optimize
# ---------------------------------------------------------------------------

FACTORS = [Factor("x", ["0", "10"], "continuous"), Factor("y", ["0", "10"], "continuous")]
# gain in coded units c (x = 5 + 5c): -(5c - 5)^2 for each factor.
GAIN = RSMModel("gain", {"intercept": -50.0, "x": 50.0, "y": 50.0,
                         "x^2": -25.0, "y^2": -25.0, "x*y": 0.0}, 1.0, 1.0, {}, 0.0)


def test_optimize_surface_searches_only_the_feasible_region():
    r = optimize_surface(GAIN, ["x", "y"], FACTORS,
                         constraints=[CONSTRAINT], fixed_factors=FIXED)
    assert r["accepted"] and not r["converged"]
    assert r["optimal_settings"] == {"x": "4", "y": "4"}
    assert r["predicted_value"] == pytest.approx(-72.0)
    assert r["unconstrained_settings"] == {"x": "10", "y": "10"}
    assert r["broken_constraint"] == CONSTRAINT
    assert "breaks the constraint" in str(r["reason"])


def test_optimize_surface_follows_a_slanted_boundary():
    """Non-whole-number factors: the pattern search slides along x + y = 8."""
    factors = [Factor("x", ["0", "10"], "continuous", dtype="float"),
               Factor("y", ["0", "10"], "continuous", dtype="float")]
    r = optimize_surface(GAIN, ["x", "y"], factors,
                         constraints=[CONSTRAINT], fixed_factors=FIXED)
    x, y = (float(r["optimal_settings"][k]) for k in ("x", "y"))
    assert x + y <= 8 + 1e-9
    assert x == pytest.approx(4.0, abs=1e-2) and y == pytest.approx(4.0, abs=1e-2)


def test_optimize_surface_feasible_optimum_is_unchanged():
    plain = optimize_surface(GAIN, ["x", "y"], FACTORS)
    r = optimize_surface(GAIN, ["x", "y"], FACTORS,
                         constraints=["x + y + z <= 30"], fixed_factors=FIXED)
    assert r == plain


def test_optimize_surface_with_no_feasible_point():
    r = optimize_surface(GAIN, ["x", "y"], FACTORS, constraints=["x < -1"])
    assert not r["accepted"] and r["optimal_settings"] == {}
    assert "no sampled point" in str(r["reason"])


# A factor coded by its three levels: optimize_surface searches each level's
# surface, so the constraint is tested on the full settings, levels included.
SCHED = Factor("sched", ["a", "b", "c"], "categorical")
SCHED_GAIN = RSMModel("gain", {"intercept": -25.0, "x": 50.0, "x^2": -25.0,
                               "sched[b]": 5.0, "sched[c]": 10.0}, 1.0, 1.0, {}, 0.0)


def test_optimize_surface_constraint_with_indicator_coded_factor():
    """At level c no x is feasible, so the best feasible point is level b
    at x = 4: -(5(-0.2) - 5)^2 + 5 = -31."""
    r = optimize_surface(SCHED_GAIN, ["x", "sched"], [FACTORS[0], SCHED],
                         constraints=["sched != 'c' and x + z <= 6"], fixed_factors=FIXED)
    assert r["accepted"] and not r["converged"]
    assert r["unconstrained_settings"] == {"x": "10", "sched": "c"}
    assert r["optimal_settings"] == {"x": "4", "sched": "b"}
    assert r["predicted_value"] == pytest.approx(-31.0)
    assert "breaks the constraint" in str(r["reason"])


def test_optimize_surface_constraint_on_levels_alone():
    model = RSMModel("gain", {"intercept": 0.0, "sched[b]": 5.0, "sched[c]": 10.0},
                     1.0, 1.0, {}, 0.0)
    r = optimize_surface(model, ["sched"], [SCHED], constraints=["sched == 'a'"])
    assert r["optimal_settings"] == {"sched": "a"} and r["accepted"]
    assert r["predicted_value"] == pytest.approx(-15.0)
    none = optimize_surface(model, ["sched"], [SCHED], constraints=["sched == 'd'"])
    assert none["optimal_settings"] == {} and not none["accepted"]
    assert "no sampled point" in str(none["reason"])


def _optimize_cli(tmp_path, monkeypatch, *extra):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "doe", "optimize", "--config", str(tmp_path / "config.json"), *extra])
    doe.cli.main()


def test_optimize_cli_reports_the_constrained_optimum(tmp_path, monkeypatch, capsys):
    _in_flight(tmp_path)
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--response", "gain")
    out = capsys.readouterr().out
    assert "Surface optimum within the constraints" in out
    assert "The unconstrained optimum (x=10, y=10) breaks the constraint" in out
    section = out.split("Surface optimum within the constraints")[1]
    assert "x = 4" in section and "y = 4" in section


def test_optimize_multi_recommends_only_feasible_settings(tmp_path, monkeypatch, capsys):
    _in_flight(tmp_path)
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--multi")
    out = capsys.readouterr().out
    settings = out.split("Recommended settings:")[1].split("\n\n")[0]
    values = dict(line.strip().split(" = ") for line in settings.splitlines()
                  if " = " in line)
    assert float(values["x"]) + float(values["y"]) + 2 <= 10


def test_optimize_multi_notes_infeasible_unconstrained_optimum(tmp_path, monkeypatch, capsys):
    """Only ``gain`` matters (cost's weight is tiny), so the best grid point
    without the constraint is (10, 10)."""
    _in_flight(tmp_path)
    path = tmp_path / "config.json"
    raw = json.loads(path.read_text())
    raw["responses"][1]["weight"] = 0.001
    path.write_text(json.dumps(raw))
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--multi")
    assert "the unconstrained optimum (D = " in capsys.readouterr().out


def test_optimize_steepest_stops_at_the_constraint(tmp_path, monkeypatch, capsys):
    """The path starts at the centre, (5, 5), so the constraint is looser here."""
    _in_flight(tmp_path, constraints=("x + y + z <= 16",))
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--steepest")
    out = capsys.readouterr().out
    assert "Path stops: step" in out and "x + y + z <= 16" in out
    gain = out.split("Steepest Ascent: gain")[1].split("Path stops")[0]
    rows = [line.split() for line in gain.splitlines() if line[:1].isdigit()]
    assert rows and all(float(r[1]) + float(r[2]) + 2 <= 16 for r in rows)


def test_optimize_steepest_without_constraints_runs_the_whole_path(tmp_path, monkeypatch, capsys):
    _in_flight(tmp_path, constraints=())
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--steepest")
    assert "Path stops" not in capsys.readouterr().out


def test_optimize_multi_with_no_feasible_settings(tmp_path, monkeypatch, capsys):
    _in_flight(tmp_path, constraints=("x + y + z <= 1",))
    capsys.readouterr()
    _optimize_cli(tmp_path, monkeypatch, "--multi")
    out = capsys.readouterr().out
    assert "there are no settings to recommend" in out
    assert "Recommended settings:" not in out
