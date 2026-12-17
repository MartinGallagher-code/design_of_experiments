# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Settings are decoded over a factor's whole range (DOE-008).

The fit codes a numeric factor from its lowest level (coded -1) to its
highest (+1), however many levels it has and in whatever order they are
written. ``doe optimize``, ``doe next-batch``, ``augment`` and the other
places that turn a coded value back into a setting used the first two levels
instead. So on a full factorial over iodepth ``["1", "4", "16", "32"]`` and
numjobs ``["1", "2", "4", "8"]`` whose surface peaks at iodepth 24, numjobs 6,
``doe optimize`` printed the right value at iodepth 3.22581, numjobs 1.71429,
and ``next-batch`` proposed points only inside 1..4 x 1..2.

``rsm._factor_range`` (the lowest and highest level), ``_encode_factor_value``
and its inverses ``_decode_factor_value`` and ``_decode_categorical`` are now
the one place that range and coding are worked out. These tests hold the
reproduction, each decoder with three- and four-level factors, two-level
factors unchanged, and the cases that were wrong besides: a two-level factor
written high level first, and a categorical factor whose levels are not
written in sorted order.

Deterministic (seeded) and hermetic (all IO under tmp_path).
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
import pytest

import doe.cli
import doe.sensitivity
from doe.adaptive import AdaptiveConfig, _decoded_run, _FactorEncoder, plan_next_batch
from doe.design import _centre_setting, augment_design, generate_design
from doe.models import DOEConfig, Factor, ResponseVar
from doe.optimize import _grid_ends
from doe.rsm import (
    RSMModel, _decode_categorical, _decode_factor_value, _encode_factor_value,
    _factor_range, characterize_stationary_point, optimize_surface, steepest_ascent,
)

# The reproduction: continuous on purpose (``dtype: "float"``), so that the
# settings printed are the surface's own and not rounded to whole numbers.
IODEPTH = ["1", "4", "16", "32"]
NUMJOBS = ["1", "2", "4", "8"]
STRATEGIES = ["refine", "explore", "balanced", "model_guided", "bayesian",
              "multi_objective"]


def _factor(name, levels, type="continuous", dtype="float"):
    return Factor(name=name, levels=list(levels), type=type, dtype=dtype)


def _repro_factors():
    return [_factor("iodepth", IODEPTH), _factor("numjobs", NUMJOBS)]


def _y(iodepth, numjobs):
    """The reproduction's response: 1000 at iodepth 24, numjobs 6."""
    return 1000 - (iodepth - 24) ** 2 - 10 * (numjobs - 6) ** 2


def _cfg(operation, factors, out_directory="", responses=None):
    return DOEConfig(factors=factors, fixed_factors={},
                     responses=responses or [ResponseVar("y", optimize="maximize")],
                     block_count=1, test_script="", operation=operation,
                     processed_directory="", out_directory=out_directory)


def _model(coefficients):
    return RSMModel(response_name="y", coefficients=dict(coefficients),
                    r_squared=1.0, adj_r_squared=1.0, predicted_optimum={},
                    predicted_value=0.0)


def _peak_model(names, coded_peak):
    """A quadratic surface in coded units whose maximum is at *coded_peak*."""
    coefs = {"intercept": 0.0}
    for name, c in zip(names, coded_peak):
        coefs[name] = 2.0 * c
        coefs[f"{name}^2"] = -1.0
    return _model(coefs)


# ---------------------------------------------------------------------------
# The helpers: one range, one coding, and its inverses
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("levels, expected", [
    (IODEPTH, (1.0, 32.0)),
    (["100", "400", "1000"], (100.0, 1000.0)),
    (["8", "1", "4"], (1.0, 8.0)),          # not monotonic: still 1..8
    (["32", "1"], (1.0, 32.0)),             # high level first
    (["-5.5", "20.25"], (-5.5, 20.25)),
])
def test_factor_range_is_lowest_to_highest_level(levels, expected):
    assert _factor_range(_factor("x", levels)) == expected


def test_factor_range_refuses_levels_that_are_not_numbers():
    with pytest.raises(ValueError):
        _factor_range(_factor("rw", ["read", "write"]))
    with pytest.raises(ValueError, match="has no levels"):
        _factor_range(Factor(name="empty", levels=[], type="continuous"))


@pytest.mark.parametrize("levels", [
    ["1", "32"], ["32", "1"], ["100", "400", "1000"], IODEPTH, NUMJOBS,
    ["8", "1", "4"], ["-5.5", "0", "20.25"],
])
def test_encode_then_decode_is_the_identity(levels):
    f = _factor("x", levels)
    low, high = _factor_range(f)
    assert _encode_factor_value(str(low), f) == -1.0
    assert _encode_factor_value(str(high), f) == 1.0
    for value in np.linspace(low - (high - low), high + (high - low), 37):
        coded = _encode_factor_value(repr(float(value)), f)
        assert _decode_factor_value(coded, f) == pytest.approx(value, rel=1e-12, abs=1e-12)


def test_two_level_decode_is_bit_for_bit_what_it_was():
    """Levels written low first: the same float arithmetic as before."""
    rng = np.random.default_rng(0)
    for _ in range(500):
        lo, hi = sorted(rng.uniform(-1e4, 1e4, size=2))
        f = _factor("x", [repr(float(lo)), repr(float(hi))])
        coded = float(rng.uniform(-3, 3))
        l0, l1 = float(f.levels[0]), float(f.levels[1])
        before = (l0 + l1) / 2.0 + coded * ((l1 - l0) / 2.0)
        assert _decode_factor_value(coded, f) == before


def test_decode_categorical_is_the_fit_s_config_order():
    # The levels in the order the config lists them (DOE-034 follow-up).
    two = _factor("rw", ["seqread", "randread"], type="categorical", dtype="")
    assert _encode_factor_value("seqread", two) == -1.0  # listed first
    assert _decode_categorical(0.7, two) == "randread"
    assert _decode_categorical(-0.7, two) == "seqread"
    three = _factor("io", ["sync", "aio", "uring"], type="categorical", dtype="")
    for level in three.levels:
        assert _decode_categorical(_encode_factor_value(level, three), three) == level
    assert _decode_categorical(5.0, three) == "uring"     # clamped to the ends
    assert _decode_categorical(-5.0, three) == "sync"
    one = _factor("only", ["x"], type="categorical", dtype="")
    assert _decode_categorical(0.9, one) == "x"


# ---------------------------------------------------------------------------
# The rsm decoders with three- and four-level factors
# ---------------------------------------------------------------------------

def _multi_level_factors():
    return [_factor("iodepth", IODEPTH), _factor("bs", ["100", "400", "1000"])]


def test_optimize_surface_decodes_over_the_whole_range():
    factors = _multi_level_factors()
    peak = [_encode_factor_value("24", factors[0]), _encode_factor_value("700", factors[1])]
    r = optimize_surface(_peak_model(["iodepth", "bs"], peak), ["iodepth", "bs"], factors)
    assert r["accepted"]
    assert r["optimal_settings"] == {"iodepth": "24", "bs": "700"}


def test_an_ordinal_factor_with_numeric_levels_is_optimised_as_a_range():
    """DOE-035's decision: an ordinal factor with numeric levels is a range
    (docs/config.md), as in its centre, star and next-batch points, so its
    surface optimum can lie between levels: 4 for levels 1, 3 and 5."""
    factors = [_factor("gear", ["1", "3", "5"], type="ordinal", dtype="")]
    peak = [_encode_factor_value("4", factors[0])]
    r = optimize_surface(_peak_model(["gear"], peak), ["gear"], factors)
    assert r["accepted"]
    assert r["optimal_settings"] == {"gear": "4"}


def test_an_ordinal_factor_with_text_levels_is_optimised_at_a_level():
    """With text levels its settings are the levels only, and the optimum
    is the best of them: medium, not something between fine and coarse."""
    factors = [_factor("grade", ["fine", "medium", "coarse"], type="ordinal", dtype="")]
    model = _model({"intercept": 1.0, "grade[medium]": 2.0, "grade[coarse]": -0.5})
    r = optimize_surface(model, ["grade"], factors)
    assert r["optimal_settings"] == {"grade": "medium"}
    assert r["predicted_value"] == pytest.approx(3.0)


def test_stationary_point_decodes_over_the_whole_range():
    factors = _multi_level_factors()
    peak = [_encode_factor_value("24", factors[0]), _encode_factor_value("700", factors[1])]
    sp = characterize_stationary_point(_peak_model(["iodepth", "bs"], peak),
                                       ["iodepth", "bs"], factors)
    assert sp is not None and sp.nature == "maximum" and sp.inside_design_region
    assert sp.natural_location == {"iodepth": "24", "bs": "700"}


def test_steepest_ascent_decodes_over_the_whole_range():
    factors = _multi_level_factors()
    path = steepest_ascent(_model({"intercept": 0.0, "iodepth": 1.0, "bs": 0.5}),
                           ["iodepth", "bs"], factors, n_steps=4)
    # Step 0 is the centre of each whole range; step 2 is coded (1, 0.5):
    # iodepth's highest level, 32 (not its second, 4), and bs 550 + 225.
    assert path[0]["settings"] == {"iodepth": "16.5", "bs": "550"}
    assert path[2]["settings"] == {"iodepth": "32", "bs": "775"}
    for step in path:
        coded = [_encode_factor_value(step["settings"][f.name], f) for f in factors]
        assert coded == pytest.approx([0.5 * step["step"], 0.25 * step["step"]])


def test_a_two_level_factor_written_high_first_decodes_like_the_fit():
    """["32", "1"] is coded as 1..32 by the fit; it was decoded mirrored."""
    rising = [_factor("iodepth", ["1", "32"]), _factor("numjobs", ["1", "8"])]
    falling = [_factor("iodepth", ["32", "1"]), _factor("numjobs", ["8", "1"])]
    peak = [_encode_factor_value("24", rising[0]), _encode_factor_value("6", rising[1])]
    model = _peak_model(["iodepth", "numjobs"], peak)
    names = ["iodepth", "numjobs"]
    for factors in (rising, falling):
        assert optimize_surface(model, names, factors)["optimal_settings"] == \
            {"iodepth": "24", "numjobs": "6"}
        assert characterize_stationary_point(model, names, factors).natural_location == \
            {"iodepth": "24", "numjobs": "6"}
    assert steepest_ascent(model, names, falling) == steepest_ascent(model, names, rising)


def test_categorical_optimum_and_path_take_the_fit_s_level():
    """Levels not in sorted order: the fit codes "randread", the second level
    written, +1 (the config's order, DOE-034 follow-up), so it is the one a
    positive coefficient favours. A three-level factor has effect-coded
    columns (DOE-014): "uring" has the largest effect here."""
    factors = [_factor("rw", ["seqread", "randread"], type="categorical", dtype=""),
               _factor("io", ["sync", "aio", "uring"], type="categorical", dtype="")]
    model = _model({"intercept": 0.0, "rw": 1.0, "io[sync]": 0.0, "io[uring]": 1.0})
    r = optimize_surface(model, ["rw", "io"], factors)
    assert r["optimal_settings"] == {"rw": "randread", "io": "uring"}
    # Both are held at that level on every step of a path over a numeric
    # factor (DOE-034 F20: a categorical factor is never stepped).
    factors.append(_factor("bs", ["4", "64"]))
    model.coefficients["bs"] = 1.0
    path = steepest_ascent(model, ["rw", "io", "bs"], factors, n_steps=2)
    assert [(p["settings"]["rw"], p["settings"]["io"]) for p in path] == [
        ("randread", "uring")] * 3


# ---------------------------------------------------------------------------
# The reproduction, through the CLI and through next-batch
# ---------------------------------------------------------------------------

def _write_results(results_dir, matrix):
    for run in matrix.runs:
        x = float(run.factor_values["iodepth"])
        n = float(run.factor_values["numjobs"])
        with open(os.path.join(results_dir, f"run_{run.run_id}.json"), "w") as fh:
            json.dump({"y": _y(x, n), "cost": x + n}, fh)


def _surface_block(out):
    assert "Surface optimum" in out
    return out.split("Surface optimum", 1)[1].split("Predicted value", 1)[0]


def _run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["doe", *argv])
    doe.cli.main()


def test_optimize_through_the_cli_finds_the_surface_maximum(tmp_path, monkeypatch, capsys):
    """The reproduction: printed at iodepth 3.22581, numjobs 1.71429 before."""
    monkeypatch.chdir(tmp_path)
    script = tmp_path / "t.sh"
    script.write_text("#!/bin/sh\n")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "factors": [{"name": f.name, "type": "continuous", "dtype": "float",
                     "levels": f.levels} for f in _repro_factors()],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "test_script": str(script),
                     "out_directory": str(tmp_path / "results")},
    }))
    _run_cli(monkeypatch, "generate", "--config", str(config), "--seed", "1",
             "--output", str(tmp_path / "run.sh"))
    results = str(tmp_path / "results")
    matrix = doe.cli._load_matrix(results)
    assert len(matrix.runs) == 16
    _write_results(results, matrix)
    capsys.readouterr()
    _run_cli(monkeypatch, "optimize", "--config", str(config))
    out = capsys.readouterr().out
    surface = _surface_block(out)
    assert "iodepth = 24\n" in surface and "numjobs = 6\n" in surface
    assert "Predicted value: 1000.0000" in out


def _next_batch(tmp_path, strategy, factors, operation="full_factorial", seed=3):
    # Two responses, so that multi_objective runs as itself rather than
    # falling back to bayesian; the others work on the first, "y".
    cfg = _cfg(operation, factors, out_directory=str(tmp_path / "results"),
               responses=[ResponseVar("y", optimize="maximize"),
                          ResponseVar("cost", optimize="minimize")])
    matrix = generate_design(cfg, seed=1)
    os.makedirs(cfg.out_directory, exist_ok=True)
    _write_results(cfg.out_directory, matrix)
    new, _state = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy=strategy, batch_size=4),
                                  results_dir=cfg.out_directory, seed=seed)
    return [(float(r.factor_values["iodepth"]), float(r.factor_values["numjobs"]))
            for r in new.runs]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_next_batch_proposes_across_the_whole_range(tmp_path, strategy):
    points = _next_batch(tmp_path, strategy, _repro_factors())
    assert len(points) == 4
    # Inside the whole range, 1..32 x 1..8 ...
    assert all(1 <= x <= 32 and 1 <= n <= 8 for x, n in points), points
    # ... and not only inside the first two levels' box, 1..4 x 1..2, which
    # is where every strategy put them (but refine, which copied a run).
    assert any(x > 4 for x, _ in points), points
    assert any(n > 2 for _, n in points), points
    outside = [p for p in points if p[0] > 4 or p[1] > 2]
    assert len(outside) >= len(points) / 2, points
    # refine copied the best run four times: its window was worked out from
    # the second level (4), which put it upside down and made rng.uniform fail.
    assert len(set(points)) == len(points), points


def test_refine_and_explore_with_a_two_level_factor_written_high_first(tmp_path):
    """["32", "1"]: refine copied the best run, and explore put every run it
    had at 0.5, because the range came out upside down."""
    falling = [_factor("iodepth", ["32", "1"]), _factor("numjobs", ["8", "1"])]
    for strategy in ("refine", "explore"):
        points = _next_batch(tmp_path / strategy, strategy, falling,
                             operation="central_composite")
        assert all(1 <= x <= 32 and 1 <= n <= 8 for x, n in points), points
        assert len(set(points)) == len(points), points
    explore = _next_batch(tmp_path / "e", "explore", falling, operation="central_composite")
    rising = [_factor("iodepth", ["1", "32"]), _factor("numjobs", ["1", "8"])]
    assert explore == _next_batch(tmp_path / "r", "explore", rising,
                                  operation="central_composite")


def test_decoded_run_spans_the_whole_range():
    """model_guided's high-uncertainty points: coded ±1 are the ends."""
    names = ["iodepth", "numjobs", "rw"]
    factors = _repro_factors() + [
        _factor("rw", ["seqread", "randread"], type="categorical", dtype="")]
    run = _decoded_run(1, np.array([1.0, -1.0, 0.5]), names, factors)
    assert run.factor_values == {"iodepth": "32", "numjobs": "1", "rw": "randread"}
    run = _decoded_run(2, np.array([0.0, 0.0, -0.5]), names, factors)
    assert run.factor_values == {"iodepth": "16.5", "numjobs": "4.5", "rw": "seqread"}


def test_gp_encoder_bounds_are_the_whole_range():
    enc = _FactorEncoder._build(
        ["iodepth", "numjobs", "depth"],
        _repro_factors() + [_factor("depth", ["32", "1"], type="ordinal", dtype="")])
    assert enc is not None
    assert enc.numeric_bounds == [(1.0, 32.0), (1.0, 8.0), (1.0, 32.0)]


# ---------------------------------------------------------------------------
# A three-level central composite design
# ---------------------------------------------------------------------------

def _ccd_factors():
    return [_factor("iodepth", ["1", "32"]), _factor("bs", ["100", "400", "1000"])]


def test_three_level_ccd_optimum_is_on_the_fit_s_scale(tmp_path):
    """bs ["100", "400", "1000"] was decoded as if its high end were 400."""
    cfg = _cfg("central_composite", _ccd_factors(), out_directory=str(tmp_path))
    matrix = generate_design(cfg, seed=1)
    assert {r.factor_values["bs"] for r in matrix.runs} == {"100", "400", "1000"}
    from doe.rsm import fit_rsm
    responses = {r.run_id: 1000 - (float(r.factor_values["iodepth"]) - 20) ** 2
                 - ((float(r.factor_values["bs"]) - 700) / 30) ** 2
                 for r in matrix.runs}
    model = fit_rsm(matrix.runs, responses, matrix.factor_names, cfg.factors,
                    model_type="quadratic")
    assert model.r_squared == pytest.approx(1.0)
    r = optimize_surface(model, matrix.factor_names, cfg.factors)
    assert r["optimal_settings"] == {"iodepth": "20", "bs": "700"}
    assert r["predicted_value"] == pytest.approx(1000.0)


def test_augment_on_a_three_level_ccd_factor_sits_on_its_centre():
    cfg = _cfg("central_composite", _ccd_factors())
    matrix = generate_design(cfg, seed=1)
    n = len(matrix.runs)

    centre = augment_design(matrix, cfg, "center_points").runs[n:]
    assert [r.factor_values for r in centre] == [{"iodepth": "16.5", "bs": "550"}] * 3

    # The new block's run order is randomised: drop its 2 centre runs and
    # sort the star points into factor order.
    centre_vals = {"iodepth": "16.5", "bs": "550"}
    star = sorted((r for r in augment_design(matrix, cfg, "star_points",
                                             out_of_range="allow").runs[n:]
                   if r.factor_values != centre_vals),
                  key=lambda r: (r.factor_values["iodepth"] == "16.5",
                                 sum(float(v) for v in r.factor_values.values())))
    alpha = np.sqrt(2)  # the rotatable alpha for two factors, 4 ** (1/4)
    assert [r.factor_values for r in star] == [
        {"iodepth": f"{16.5 - alpha * 15.5:.6g}", "bs": "550"},
        {"iodepth": f"{16.5 + alpha * 15.5:.6g}", "bs": "550"},
        {"iodepth": "16.5", "bs": f"{550 - alpha * 450:.6g}"},
        {"iodepth": "16.5", "bs": f"{550 + alpha * 450:.6g}"},
    ]
    # Each star point is at coded ±alpha on the scale the fit uses.
    bs = cfg.factors[1]
    assert _encode_factor_value(star[3].factor_values["bs"], bs) == pytest.approx(alpha, rel=1e-5)


def test_centre_setting_keeps_the_first_level_without_a_numeric_range():
    assert _centre_setting(_factor("rw", ["write", "read"], type="categorical", dtype="")) == "write"
    assert _centre_setting(Factor(name="one", levels=["7"], type="continuous")) == "7"
    assert _centre_setting(_factor("x", ["8", "1", "4"])) == "4.5"
    # A categorical factor has no middle, even with numbers for levels.
    assert _centre_setting(_factor("n", ["1", "2"], type="categorical")) == "1"


# ---------------------------------------------------------------------------
# Sensitivity and the --multi grid
# ---------------------------------------------------------------------------

def test_sensitivity_samples_the_whole_range(tmp_path, monkeypatch, capsys):
    cfg = _cfg("full_factorial", _repro_factors(), out_directory=str(tmp_path))
    matrix = generate_design(cfg, seed=1)
    _write_results(str(tmp_path), matrix)
    seen = []
    real = doe.sensitivity.make_rsm_predictor

    def spy(coefs, names, bounds):
        seen.append(list(bounds))
        return real(coefs, names, bounds)

    monkeypatch.setattr(doe.sensitivity, "make_rsm_predictor", spy)
    args = type("Args", (), {"response": None, "partial": False, "n_samples": 64,
                             "seed": 1, "csv": None, "html": None})()
    doe.cli._handle_sensitivity(matrix, cfg, str(tmp_path), args)
    assert seen == [[(1.0, 32.0), (1.0, 8.0)]]
    assert "iodepth" in capsys.readouterr().out


@pytest.mark.parametrize("levels, ends", [
    (["1", "32"], (1.0, 32.0)),
    (["32", "1"], (32.0, 1.0)),                 # the direction it was written
    (IODEPTH, (1.0, 32.0)),
    (["32", "16", "4", "1"], (32.0, 1.0)),
    (["8", "1", "4"], (8.0, 1.0)),              # was 8..4, missing 1..4
    (["4", "1", "8"], (1.0, 8.0)),              # was 4..8, missing 1..4
])
def test_multi_grid_ends_span_the_whole_range(levels, ends):
    assert _grid_ends(_factor("x", levels)) == ends
