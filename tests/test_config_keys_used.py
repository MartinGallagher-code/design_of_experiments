# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Every config key does something (DOE-024).

In 0.6.2 ``adaptive.stopping_power_threshold`` was parsed and never used,
``runner.result_file`` was parsed and written into new configs and never
read, and factor and response ``description`` were stored and shown
nowhere. ``stopping_effect_threshold`` compared level means, so every new
adaptive setting became a single-run "level" of its own and the spread only
grew; and a ``next-batch`` call that recommended stopping counted as a
phase. These tests hold each key to what the manual says it does.
"""

from __future__ import annotations

import json
import math
import sys

import pytest
from scipy.stats import nct, t as t_dist

from doe.adaptive import (
    AdaptiveConfig, AdaptiveState, FittedEffect, _check_stopping,
    _fitted_effects, _load_state, _save_state, plan_next_batch,
)
from doe.config import load_config
from doe.models import (
    DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar,
)


def _runs(factor, values):
    return [
        ExperimentRun(run_id=i + 1, block_id=1, factor_values={factor: str(v)})
        for i, v in enumerate(values)
    ]


def _cfg(factors, out_dir=""):
    return DOEConfig(
        factors=factors, fixed_factors={}, responses=[ResponseVar(name="y")],
        block_count=1, test_script="", operation="full_factorial",
        processed_directory="", out_directory=out_dir,
    )


def _experiment(tmp_path, values, ys):
    """A one-factor experiment (A continuous over 0..10) with results on disk."""
    factor = Factor(name="A", levels=["0", "10"], type="continuous")
    runs = _runs("A", values)
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    for run, y in zip(runs, ys):
        (results_dir / f"run_{run.run_id}.json").write_text(json.dumps({"y": y}))
    cfg = _cfg([factor], str(results_dir))
    matrix = DesignMatrix(runs=runs, factor_names=["A"], operation="full_factorial")
    return cfg, matrix, str(results_dir)


# --- the fitted effect -------------------------------------------------------

def test_numeric_effect_is_the_fitted_change_over_the_range():
    # A = 0, 5, 10 is coded -1, 0, +1; y = 1, 4, 7 has slope 3 per coded
    # unit, so the change from the lowest level to the highest is 6.
    factor = Factor(name="A", levels=["0", "10"], type="continuous")
    runs = _runs("A", [0, 5, 10])
    effects = _fitted_effects(runs, {1: 1.0, 2: 4.0, 3: 7.0}, ["A"], [factor])
    assert len(effects) == 1
    assert effects[0].effect == pytest.approx(6.0)
    assert effects[0].power == 1.0   # a perfect fit: no noise


def test_categorical_effect_is_the_spread_of_fitted_level_effects():
    factor = Factor(name="B", levels=["a", "b", "c"], type="categorical")
    runs = _runs("B", ["a", "a", "b", "b", "c", "c"])
    ys = {1: 1.0, 2: 1.0, 3: 4.0, 4: 4.0, 5: 2.0, 6: 2.0}
    (effect,) = _fitted_effects(runs, ys, ["B"], [factor])
    assert effect.effect == pytest.approx(3.0)   # level means 1, 4, 2


def test_continuous_factor_with_text_levels_is_coded_as_categorical():
    factor = Factor(name="A", levels=["low", "high"], type="continuous")
    runs = _runs("A", ["low", "high", "low", "high"])
    ys = {1: 1.0, 2: 3.0, 3: 1.5, 4: 3.5}
    (effect,) = _fitted_effects(runs, ys, ["A"], [factor])
    # Indicator for "low" (sorted after "high"): means high 3.25, low 1.25.
    assert effect.effect == pytest.approx(2.0)


def test_single_run_levels_do_not_inflate_the_effect(tmp_path):
    # Eleven adaptive settings 0..10, one run each, around a flat response:
    # y = 5 + (-1)^i. Level means spread over 2 (4 to 6); the fitted slope
    # is close to nothing.
    values = list(range(11))
    ys = [5.0 + (-1) ** i for i in values]
    factor = Factor(name="A", levels=["0", "10"], type="continuous")
    (effect,) = _fitted_effects(
        _runs("A", values), {i + 1: y for i, y in enumerate(ys)}, ["A"], [factor],
    )
    assert abs(effect.effect) < 0.5

    cfg, matrix, results_dir = _experiment(tmp_path, values, ys)
    ac = AdaptiveConfig(strategy="explore", batch_size=2, stopping_effect_threshold=1.0)
    _, state = plan_next_batch(matrix, cfg, ac, results_dir=results_dir, seed=0)
    assert state.should_stop
    assert "below threshold" in state.stop_reason


def test_power_is_that_of_the_t_test_for_a_one_df_factor():
    # Two-level factor, three runs at each end: means 2 and 5, so the
    # coefficient is 1.5 and the effect 3. SSE = 2 + 2 = 4 on 6 - 2 = 4 df,
    # MSE = 1; X'X for the coded column is 6, so se(beta) = 1/sqrt(6).
    factor = Factor(name="A", levels=["0", "10"], type="continuous")
    runs = _runs("A", [0, 0, 0, 10, 10, 10])
    ys = {1: 1.0, 2: 2.0, 3: 3.0, 4: 4.0, 5: 6.0, 6: 5.0}
    (effect,) = _fitted_effects(runs, ys, ["A"], [factor])
    assert effect.effect == pytest.approx(3.0)
    delta = 1.5 * math.sqrt(6.0)
    crit = t_dist.ppf(0.975, 4)
    expected = nct.sf(crit, 4, delta) + nct.cdf(-crit, 4, delta)
    assert effect.power == pytest.approx(expected, rel=1e-6)


def test_no_power_without_error_degrees_of_freedom():
    factor = Factor(name="A", levels=["0", "10"], type="continuous")
    (effect,) = _fitted_effects(_runs("A", [0, 10]), {1: 1.0, 2: 3.0}, ["A"], [factor])
    assert effect.power is None


def test_unestimable_model_gives_no_effects():
    # Every run at the same setting: the factor's column is constant.
    factor = Factor(name="A", levels=["0", "10"], type="continuous")
    runs = _runs("A", [10, 10, 10])
    assert _fitted_effects(runs, {1: 1.0, 2: 2.0, 3: 3.0}, ["A"], [factor]) == []
    assert _check_stopping(
        AdaptiveConfig(stopping_effect_threshold=1.0, stopping_power_threshold=0.5),
        AdaptiveState(phase=0, total_runs=3), [],
    ) == (False, "")


# --- stopping_power_threshold ------------------------------------------------

def test_power_threshold_stops_when_reached():
    ac = AdaptiveConfig(stopping_power_threshold=0.8)
    state = AdaptiveState(phase=1, total_runs=8)
    effects = [FittedEffect("A", 0.5, 0.3), FittedEffect("B", -4.0, 0.85)]
    stop, reason = _check_stopping(ac, state, effects)
    assert stop
    assert reason.startswith("Power (0.8500) for the largest effect (B: 4.0000)")


def test_power_threshold_not_reached_or_not_known():
    ac = AdaptiveConfig(stopping_power_threshold=0.9)
    state = AdaptiveState(phase=1, total_runs=8)
    assert _check_stopping(ac, state, [FittedEffect("A", 2.0, 0.85)]) == (False, "")
    assert _check_stopping(ac, state, [FittedEffect("A", 2.0, None)]) == (False, "")


def test_power_threshold_through_next_batch(tmp_path):
    cfg, matrix, results_dir = _experiment(
        tmp_path, [0, 0, 0, 10, 10, 10], [1.0, 2.0, 1.5, 9.0, 10.0, 9.5],
    )
    ac = AdaptiveConfig(strategy="explore", batch_size=2, stopping_power_threshold=0.8)
    new, state = plan_next_batch(matrix, cfg, ac, results_dir=results_dir, seed=0)
    assert state.should_stop
    assert state.stop_reason.startswith("Power (1.0000) for the largest effect (A:")
    assert new.runs == []


# --- phase counts ------------------------------------------------------------

def test_stopping_call_is_not_a_phase(tmp_path):
    cfg, matrix, results_dir = _experiment(tmp_path, [0, 5, 10, 0], [1.0, 2.0, 3.5, 1.2])
    ac = AdaptiveConfig(strategy="explore", batch_size=2, stopping_max_phases=2)
    phases = []
    for _ in range(4):
        new, state = plan_next_batch(matrix, cfg, ac, results_dir=results_dir, seed=0)
        phases.append((state.phase, len(new.runs), state.should_stop))
    # Two batches, then stop; the stopping calls leave the count at 2.
    assert phases == [(1, 2, False), (2, 2, False), (2, 0, True), (2, 0, True)]
    saved = _load_state(results_dir)
    assert saved.phase == 2
    assert [p["phase"] for p in saved.completed_phases] == [1, 2]


def test_stop_flag_clears_when_a_later_call_does_not_stop(tmp_path):
    cfg, matrix, results_dir = _experiment(tmp_path, [0, 5, 10, 0], [1.0, 2.0, 3.5, 1.2])
    _save_state(AdaptiveState(phase=3, total_runs=4, should_stop=True,
                              stop_reason="Maximum phases reached (3)"), results_dir)
    ac = AdaptiveConfig(strategy="explore", batch_size=2, stopping_max_phases=5)
    new, state = plan_next_batch(matrix, cfg, ac, results_dir=results_dir, seed=0)
    assert len(new.runs) == 2
    assert state.phase == 4
    assert not state.should_stop
    assert state.stop_reason == ""


# --- runner.result_file ------------------------------------------------------

def test_result_file_is_gone_but_old_configs_still_load(tmp_path, capsys):
    from doe.codegen import _blank_config_template
    assert "result_file" not in _blank_config_template()["runner"]
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "factors": [{"name": "A", "levels": ["1", "2"],
                     "type": "categorical"}],
        "runner": {"arg_style": "env", "result_file": "json"},
        "settings": {"operation": "full_factorial"},
    }))
    cfg = load_config(str(path), strict=False, strict_keys=False)
    assert cfg.runner.arg_style == "env"
    assert not hasattr(cfg.runner, "result_file")
    assert ("Warning: unknown key 'result_file' in runner; it is ignored."
            in capsys.readouterr().out)
    with pytest.raises(ValueError, match="unknown key 'result_file' in runner"):
        load_config(str(path), strict=False, strict_keys=True)


# --- descriptions ------------------------------------------------------------

def _described_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "factors": [
            {"name": "temp", "levels": ["100", "200"], "type": "continuous",
             "description": "Reactor jacket temp"},
            {"name": "cat", "levels": ["x", "y"]},
        ],
        "responses": [{"name": "yield", "unit": "%", "description": "Mol % converted"}],
        "settings": {"operation": "full_factorial"},
    }))
    return str(path)


def test_info_prints_descriptions(tmp_path, monkeypatch, capsys):
    from doe.cli import main
    monkeypatch.setattr(sys, "argv", ["doe", "info", "--config", _described_config(tmp_path)])
    main()
    out = capsys.readouterr().out
    assert "Descriptions:\n  temp: Reactor jacket temp\n  yield: Mol % converted\n" in out
    assert "  cat:" not in out


def test_report_design_summary_shows_descriptions(tmp_path):
    from doe.design import generate_design
    from doe.report import _build_design_summary
    cfg = load_config(_described_config(tmp_path), strict=False)
    html = _build_design_summary(generate_design(cfg, seed=1), cfg)
    assert "<th>Description</th>" in html
    assert "<td>Reactor jacket temp</td>" in html
    assert "<h3>Responses</h3>" in html
    assert "<td>yield</td><td>maximize</td><td>%</td><td>Mol % converted</td>" in html
