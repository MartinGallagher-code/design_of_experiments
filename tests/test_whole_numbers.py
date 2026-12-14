# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Whole-number factors stay whole wherever doe computes a value (DOE-005).

A factor such as fio's ``numjobs`` (1..8) or ``iodepth`` (1..32) counts
things, and a tool given ``--numjobs=4.5`` refuses it or truncates it. The
central composite design already rounded such a factor's middle; Box-Behnken
did not, and gave iodepth {1, 16.5, 32} and numjobs {1, 4.5, 8}, and
``doe optimize`` printed ``numjobs = 3.14201``.

``doe.levels.is_whole_number`` now decides, once, which factors are
whole-number (``dtype: "int"``; or no dtype, every level a whole number and a
whole number strictly between the ends), and ``doe.levels.format_level``
writes every computed value. The reproduction is the one the bug was found
with: iodepth 1..32, numjobs 1..8 and bs 4..128, continuous, no dtype.
"""

import json
import os
import sys

import numpy as np
import pytest

import doe.cli
from doe.adaptive import AdaptiveConfig, plan_next_batch
from doe.design import augment_design, generate_design
from doe.levels import format_level, is_whole_number
from doe.models import DOEConfig, Factor, ResponseVar
from doe.optimize import multi_objective
from doe.rsm import (
    RSMModel, characterize_stationary_point, optimize_surface, steepest_ascent,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _factors(dtype=""):
    return [Factor("iodepth", ["1", "32"], type="continuous", dtype=dtype),
            Factor("numjobs", ["1", "8"], type="continuous", dtype=dtype),
            Factor("bs", ["4", "128"], type="continuous", dtype=dtype)]


def _fractional():
    return [Factor("a", ["0.5", "2.5"], type="continuous"),
            Factor("b", ["0.1", "0.9"], type="continuous"),
            Factor("c", ["1.5", "7.5"], type="continuous")]


def _cfg(operation, factors, responses=None, out_directory="", **kw):
    return DOEConfig(factors=factors, fixed_factors={},
                     responses=responses or [ResponseVar("r")], block_count=1,
                     test_script="", operation=operation, processed_directory="",
                     out_directory=out_directory, **kw)


def _levels(matrix, name):
    return sorted({r.factor_values[name] for r in matrix.runs}, key=float)


def _is_whole(value):
    return value.lstrip("-").isdigit()


def _whole_within(matrix, factors):
    """Every value of every factor a whole number inside its levels."""
    for run in matrix.runs:
        for f in factors:
            v = run.factor_values[f.name]
            lo, hi = sorted(float(lv) for lv in f.levels)[::len(f.levels) - 1]
            if not (_is_whole(v) and lo <= int(v) <= hi):
                return False
    return True


def _model(coefficients):
    return RSMModel(response_name="y", coefficients=dict(coefficients),
                    r_squared=1.0, adj_r_squared=1.0, predicted_optimum={},
                    predicted_value=0.0)


# ---------------------------------------------------------------------------
# The rule: is_whole_number
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("levels, dtype, expected", [
    (["1", "8"], "", True),            # numjobs: whole ends, whole middles
    (["1", "4", "8"], "", True),       # a given middle, whole
    (["1.0", "8.0"], "", True),        # written as floats, still whole
    (["-1", "1"], "", True),           # coded units: say "float" to keep them continuous
    (["0", "1"], "", False),           # no whole number strictly between the ends
    (["0.5", "2.5"], "", False),       # fractional ends
    (["1", "4.5", "8"], "", False),    # a fractional middle
    (["a", "b"], "", False),           # not numbers
    (["1", "inf"], "", False),         # not finite
    ([], "", False),                   # nothing to go on
    (["0", "1"], "int", True),         # dtype decides when given
    (["1", "8"], "float", False),
    (["1", "8"], " INT ", True),
    (["1", "8"], "double", False),     # any dtype but "int" is continuous
])
def test_is_whole_number(levels, dtype, expected):
    assert is_whole_number(Factor("f", levels, type="continuous", dtype=dtype)) is expected


def test_format_level_rounds_and_clamps():
    f = Factor("iodepth", ["1", "32"], type="continuous")
    # int(round()) takes a half to the even neighbour, as the CCD always did.
    assert format_level(f, 16.5) == "16"
    assert format_level(f, 17.5) == "18"
    assert format_level(f, 3.7) == "4"
    assert format_level(f, -5.0) == "1"
    assert format_level(f, 100.0) == "32"
    # A point meant to leave the range keeps its distance.
    assert format_level(f, -5.0, clamp=False) == "-5"
    assert format_level(f, 100.0, clamp=False) == "100"


def test_format_level_clamps_inside_fractional_ends():
    """dtype "int" with ends 0.5..2.5: the whole numbers inside are 1 and 2."""
    f = Factor("n", ["0.5", "2.5"], type="continuous", dtype="int")
    assert format_level(f, 0.4) == "1"
    assert format_level(f, 2.6) == "2"
    # No whole number inside 0.2..0.8: rounded, not clamped.
    g = Factor("n", ["0.2", "0.8"], type="continuous", dtype="int")
    assert format_level(g, 0.6) == "1"


def test_format_level_leaves_others_alone():
    assert format_level(Factor("r", ["0.5", "2.5"], type="continuous"), 1.23456789) == "1.23457"
    assert format_level(Factor("t", ["100", "200"], dtype="float"), 123.45678) == "123.457"
    whole = Factor("n", ["1", "8"], type="continuous")
    assert format_level(whole, float("nan")) == "nan"
    assert format_level(whole, float("inf")) == "inf"


def test_format_level_writes_large_whole_numbers_in_full():
    """%.6g would write 1e+06; a whole number is written out."""
    f = Factor("bytes", ["0", "2000000"], type="continuous")
    assert format_level(f, 1_000_000.0) == "1000000"


# ---------------------------------------------------------------------------
# Designs
# ---------------------------------------------------------------------------

def test_box_behnken_reproduction_matches_central_composite():
    """The reproduction: Box-Behnken's middles are the CCD's (16, 4, 66)."""
    bb = generate_design(_cfg("box_behnken", _factors()), seed=1)
    ccd = generate_design(_cfg("central_composite", _factors()), seed=1)
    assert len(bb.runs) == 15
    assert _levels(bb, "iodepth") == ["1", "16", "32"]   # was 16.5
    assert _levels(bb, "numjobs") == ["1", "4", "8"]     # was 4.5
    assert _levels(bb, "bs") == ["4", "66", "128"]
    for name in ("iodepth", "numjobs", "bs"):
        assert _levels(bb, name) == _levels(ccd, name)


def test_box_behnken_through_the_cli(tmp_path, monkeypatch):
    """``doe generate`` with ``"operation": "box_behnken"``, as found."""
    monkeypatch.chdir(tmp_path)
    script = tmp_path / "t.sh"
    script.write_text("#!/bin/sh\n")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "factors": [{"name": f.name, "type": "continuous", "levels": f.levels}
                    for f in _factors()],
        "responses": [{"name": "r"}],
        "settings": {"operation": "box_behnken", "test_script": str(script),
                     "out_directory": str(tmp_path / "results")},
    }))
    monkeypatch.setattr(sys, "argv", ["doe", "generate", "--config", str(config),
                                      "--seed", "1", "--output", str(tmp_path / "run.sh")])
    doe.cli.main()
    matrix = doe.cli._load_matrix(str(tmp_path / "results"))
    assert matrix is not None
    assert _levels(matrix, "iodepth") == ["1", "16", "32"]
    assert _levels(matrix, "numjobs") == ["1", "4", "8"]


def test_box_behnken_float_dtype_keeps_the_middle():
    bb = generate_design(_cfg("box_behnken", _factors("float")), seed=1)
    assert _levels(bb, "iodepth") == ["1", "16.5", "32"]
    assert _levels(bb, "numjobs") == ["1", "4.5", "8"]


def test_box_behnken_fractional_factors_unchanged():
    """The values Box-Behnken wrote before DOE-005, run for run."""
    import pyDOE3
    factors = _fractional()
    old = []
    for row in pyDOE3.bbdesign(3, center=3):
        values = []
        for f, code in zip(factors, row):
            low, high = float(f.levels[0]), float(f.levels[1])
            values.append(f"{(low + high) / 2.0 + code * (high - low) / 2.0:.6g}")
        old.append(tuple(values))
    bb = generate_design(_cfg("box_behnken", factors), seed=1)
    new = [tuple(r.factor_values[f.name] for f in factors) for r in bb.runs]
    assert sorted(new) == sorted(old)
    assert _levels(bb, "a") == ["0.5", "1.5", "2.5"]


@pytest.mark.parametrize("operation", ["box_behnken", "central_composite"])
def test_zero_to_one_keeps_its_middle(operation):
    """0..1 has no whole-number middle, so it stays continuous (the CCD once
    rounded its middle onto 0)."""
    factors = [Factor(n, ["0", "1"], type="continuous") for n in ("x", "y", "z")]
    m = generate_design(_cfg(operation, factors), seed=1)
    assert _levels(m, "x") == ["0", "0.5", "1"]


def test_definitive_screening_whole():
    m = generate_design(_cfg("definitive_screening", _factors()), seed=1)
    assert _levels(m, "iodepth") == ["1", "16", "32"]
    assert _levels(m, "numjobs") == ["1", "4", "8"]


def test_latin_hypercube_whole_within_range():
    m = generate_design(_cfg("latin_hypercube", _factors(), lhs_samples=20), seed=1)
    assert _whole_within(m, _factors())
    cont = generate_design(_cfg("latin_hypercube", _factors("float"), lhs_samples=20), seed=1)
    assert not all(_is_whole(r.factor_values["numjobs"]) for r in cont.runs)


def test_linear_sweep_rounds_and_drops_repeats():
    iodepth = [Factor("iodepth", ["1", "32"], type="continuous")]
    m = generate_design(_cfg("linear_sweep", iodepth, sweep_points=8), seed=1)
    assert _levels(m, "iodepth") == ["1", "5", "10", "14", "19", "23", "28", "32"]
    # 1..3 in 8 points rounds onto 1, 2 and 3: one run each.
    few = generate_design(_cfg("linear_sweep", [Factor("n", ["1", "3"], type="continuous")],
                               sweep_points=8), seed=1)
    assert sorted(r.factor_values["n"] for r in few.runs) == ["1", "2", "3"]
    # dtype "int" still sweeps every whole number; "float" keeps the points.
    every = generate_design(_cfg("linear_sweep", [Factor("n", ["1", "5"], type="continuous",
                                                         dtype="int")]), seed=1)
    assert _levels(every, "n") == ["1", "2", "3", "4", "5"]
    cont = generate_design(_cfg("linear_sweep", [Factor("n", ["1", "3"], type="continuous",
                                                        dtype="float")], sweep_points=5), seed=1)
    assert _levels(cont, "n") == ["1", "1.5", "2", "2.5", "3"]


def test_log_sweep_whole():
    bs = [Factor("bs", ["4", "128"], type="continuous")]
    m = generate_design(_cfg("log_sweep", bs, sweep_points=8), seed=1)
    expected = sorted({int(round(v)) for v in np.logspace(np.log10(4), np.log10(128), 8)})
    assert _levels(m, "bs") == [str(v) for v in expected]
    cont = generate_design(_cfg("log_sweep", [Factor("bs", ["4", "128"], type="continuous", dtype="float")],
                                sweep_points=8), seed=1)
    assert not all(_is_whole(v) for v in _levels(cont, "bs"))


def test_center_point_replicates_whole():
    factors = _factors()[:2]
    m = generate_design(_cfg("full_factorial", factors, replicate_center=2), seed=1)
    centres = [r for r in m.runs if r.factor_values["iodepth"] not in ("1", "32")]
    assert len(centres) == 2
    assert all(r.factor_values == {"iodepth": "16", "numjobs": "4"} for r in centres)


def test_d_optimal_candidates_whole():
    m = generate_design(_cfg("d_optimal", _factors(), lhs_samples=12), seed=1)
    assert _whole_within(m, _factors())
    assert set(_levels(m, "numjobs")) <= {"1", "4", "8"}


def test_mixture_proportions_are_not_rounded():
    """Mixture values are proportions; rounding one would break the sum."""
    factors = [Factor(n, ["0", "100"], type="continuous") for n in ("a", "b", "c")]
    m = generate_design(_cfg("mixture_simplex_centroid", factors), seed=1)
    assert "33.3333" in _levels(m, "a")
    for run in m.runs:
        assert abs(sum(float(v) for v in run.factor_values.values()) - 100) < 1e-3


# ---------------------------------------------------------------------------
# augment
# ---------------------------------------------------------------------------

def _base():
    cfg = _cfg("full_factorial", _factors())
    return cfg, generate_design(cfg, seed=1)


def test_augment_star_points_whole_and_outside():
    cfg, base = _base()
    m = augment_design(base, cfg, "star_points", out_of_range="clamp")
    new = m.runs[len(base.runs):]
    assert len(new) == 6 + 2
    for run in new:
        assert all(_is_whole(v) for v in run.factor_values.values()), run.factor_values
    # The rotatable alpha, 8 ** (1/4) = 1.682, puts a star point past the
    # range on purpose: 16.5 +/- 26.07. The low one, -10, is below 1, so it
    # is clamped to the lowest level, with a warning.
    star = sorted(int(r.factor_values["iodepth"]) for r in new
                  if r.factor_values["iodepth"] != "16")
    assert star == [1, 43]
    assert len(m.metadata["warnings"]) == 3
    assert "iodepth = -10" in m.metadata["warnings"][0]
    # The other factors sit at their (rounded) centre.
    assert {r.factor_values["numjobs"] for r in new if r.factor_values["iodepth"] != "16"} == {"4"}


def test_augment_center_points_whole():
    cfg, base = _base()
    m = augment_design(base, cfg, "center_points")
    for run in m.runs[len(base.runs):]:
        assert run.factor_values == {"iodepth": "16", "numjobs": "4", "bs": "66"}


def test_augment_d_optimal_whole():
    cfg, base = _base()
    cfg.lhs_samples = 4
    m = augment_design(base, cfg, "d_optimal")
    assert _whole_within(m, _factors())


# ---------------------------------------------------------------------------
# doe optimize: the surface optimum, the stationary point, steepest ascent
# ---------------------------------------------------------------------------

# f = 1 - (x - 0.13)^2 - (y + 0.31)^2 in coded units: the continuous optimum
# is iodepth 18.515, numjobs 3.415.
SURFACE = {"intercept": 1 - 0.13 ** 2 - 0.31 ** 2, "iodepth": 0.26, "numjobs": -0.62,
           "iodepth^2": -1.0, "numjobs^2": -1.0}


def _surface(x, y):
    return 1 - (x - 0.13) ** 2 - (y + 0.31) ** 2


def test_optimize_surface_whole_and_predicted_there():
    r = optimize_surface(_model(SURFACE), ["iodepth", "numjobs"], _factors()[:2])
    assert r["accepted"] is True
    assert r["optimal_settings"] == {"iodepth": "19", "numjobs": "3"}
    # The value predicted is the surface's at the settings printed.
    x, y = (19 - 16.5) / 15.5, (3 - 4.5) / 3.5
    assert r["predicted_value"] == pytest.approx(_surface(x, y), abs=1e-12)


def test_optimize_surface_continuous_unchanged():
    r = optimize_surface(_model(SURFACE), ["iodepth", "numjobs"], _factors("float")[:2])
    assert r["optimal_settings"] == {"iodepth": "18.515", "numjobs": "3.415"}
    assert r["predicted_value"] == pytest.approx(1.0, abs=1e-9)


def test_optimize_through_the_cli_prints_whole_numbers(tmp_path, monkeypatch, capsys):
    """``doe optimize`` on a CCD over iodepth and numjobs (the QD-077 shape)."""
    monkeypatch.chdir(tmp_path)
    script = tmp_path / "t.sh"
    script.write_text("#!/bin/sh\n")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "factors": [{"name": f.name, "type": "continuous", "levels": f.levels}
                    for f in _factors()[:2]],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "central_composite", "test_script": str(script),
                     "out_directory": str(tmp_path / "results")},
    }))
    monkeypatch.setattr(sys, "argv", ["doe", "generate", "--config", str(config),
                                      "--seed", "1", "--output", str(tmp_path / "run.sh")])
    doe.cli.main()
    results = str(tmp_path / "results")
    matrix = doe.cli._load_matrix(results)
    for run in matrix.runs:
        x = (float(run.factor_values["iodepth"]) - 16.5) / 15.5
        y = (float(run.factor_values["numjobs"]) - 4.5) / 3.5
        with open(os.path.join(results, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"y": _surface(x, y)}, fh)
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["doe", "optimize", "--config", str(config)])
    doe.cli.main()
    out = capsys.readouterr().out
    assert "Surface optimum" in out
    surface = out.split("Surface optimum", 1)[1]
    assert "iodepth = 19" in surface and "numjobs = 3" in surface
    assert "3.4" not in surface and "18.5" not in surface


def test_stationary_point_whole_and_not_clamped():
    """x* = 3 coded (iodepth 63), outside the region: rounded, not moved in."""
    sp = characterize_stationary_point(
        _model({"intercept": 0.0, "iodepth": 6.0, "iodepth^2": -1.0,
                "numjobs": 0.0, "numjobs^2": -1.0}),
        ["iodepth", "numjobs"], _factors()[:2])
    assert sp is not None and sp.inside_design_region is False
    assert sp.natural_location == {"iodepth": "63", "numjobs": "4"}


def test_steepest_ascent_whole_and_leaves_the_range():
    path = steepest_ascent(_model({"intercept": 0.0, "iodepth": 1.0, "numjobs": 0.5}),
                           ["iodepth", "numjobs"], _factors()[:2], n_steps=10)
    for step in path:
        assert all(_is_whole(v) for v in step["settings"].values())
    # Step 10 is 5 coded units along iodepth: 16.5 + 5 * 15.5 = 94.
    assert path[-1]["settings"]["iodepth"] == "94"


def _multi_cfg(tmp_path, factors):
    responses = [ResponseVar("r1", optimize="maximize"), ResponseVar("r2", optimize="minimize")]
    cfg = _cfg("central_composite", factors, responses=responses,
               out_directory=str(tmp_path / "results"))
    matrix = generate_design(cfg, seed=1)
    os.makedirs(cfg.out_directory, exist_ok=True)
    for run in matrix.runs:
        d = (float(run.factor_values["iodepth"]) - 11) ** 2 \
            + (float(run.factor_values["numjobs"]) - 6) ** 2
        with open(os.path.join(cfg.out_directory, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"r1": 100 - d, "r2": d + 1}, fh)
    return cfg, matrix


def _recommended(out):
    block = out.split("Recommended settings:", 1)[1].split("(from", 1)
    assert "RSM model prediction" in block[1].splitlines()[0]
    return dict(line.strip().split(" = ") for line in block[0].strip().splitlines())


def test_multi_objective_grid_whole(tmp_path, capsys):
    cfg, matrix = _multi_cfg(tmp_path, _factors()[:2])
    multi_objective(matrix, cfg)
    settings = _recommended(capsys.readouterr().out)
    assert _is_whole(settings["iodepth"]) and _is_whole(settings["numjobs"]), settings


def test_multi_objective_sampled_grid_whole(tmp_path, capsys):
    """More than three factors: the grid is sampled, and rounded per factor.

    ``size`` is there because %.4g writes a whole number from 10,000 up as
    ``3.686e+04``; a whole-number factor is printed in full.
    """
    factors = _factors()[:2] + [Factor("size", ["4096", "1048576"], type="continuous"),
                                Factor("ratio", ["0.5", "2.5"], type="continuous")]
    cfg, matrix = _multi_cfg(tmp_path, factors)
    np.random.seed(0)
    multi_objective(matrix, cfg)
    settings = _recommended(capsys.readouterr().out)
    for name in ("iodepth", "numjobs", "size"):
        assert _is_whole(settings[name]), settings
    assert 4096 <= int(settings["size"]) <= 1048576
    assert not _is_whole(settings["ratio"]), settings


# ---------------------------------------------------------------------------
# doe next-batch: every strategy
# ---------------------------------------------------------------------------

def _next_batch(tmp_path, strategy, factors):
    # Two responses, so that multi_objective runs as itself rather than
    # falling back to bayesian; the others work on the first, "y".
    cfg = _cfg("central_composite", factors,
               responses=[ResponseVar("y", optimize="maximize"),
                          ResponseVar("cost", optimize="minimize")],
               out_directory=str(tmp_path / "results"))
    matrix = generate_design(cfg, seed=1)
    os.makedirs(cfg.out_directory, exist_ok=True)
    for run in matrix.runs:
        x = (float(run.factor_values["iodepth"]) - 16.5) / 15.5
        y = (float(run.factor_values["numjobs"]) - 4.5) / 3.5
        with open(os.path.join(cfg.out_directory, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"y": _surface(x, y), "cost": (x + 1) ** 2 + (y - 1) ** 2}, fh)
    new, _state = plan_next_batch(matrix, cfg,
                                  AdaptiveConfig(strategy=strategy, batch_size=6),
                                  results_dir=cfg.out_directory, seed=3)
    return new


STRATEGIES = ["refine", "explore", "balanced", "model_guided", "bayesian",
              "multi_objective"]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_next_batch_whole_within_range(tmp_path, strategy):
    new = _next_batch(tmp_path, strategy, _factors()[:2])
    assert len(new.runs) == 6
    assert _whole_within(new, _factors()[:2]), [r.factor_values for r in new.runs]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_next_batch_continuous_unchanged(tmp_path, strategy):
    new = _next_batch(tmp_path, strategy, _factors("float")[:2])
    values = [r.factor_values[n] for r in new.runs for n in ("iodepth", "numjobs")]
    assert not all(_is_whole(v) for v in values), values
