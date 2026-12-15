# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-032: assertions that kill mutmut's surviving mutants in ``doe/adaptive.py``.

The stopping statistics (fitted effects, their power, the replicate noise)
are checked on small designs worked by hand; the batch planner on a 2²
factorial with a centre run.  docs/validation.md lists the mutants left as
equivalent.
"""

import json
import os

import numpy as np
import pytest
from scipy.stats import f as f_dist, ncf

from doe.adaptive import (
    AdaptiveConfig, AdaptiveState, FittedEffect, _build_candidate_X, _check_stopping,
    _decoded_run, _feasible_batch, _fitted_effects, _load_state,
    _MAX_REPLACEMENT_ROUNDS, _model_guided_strategy, _per_point_noise_from_replicates,
    _refine_draw, _refine_strategy, plan_next_batch,
)
from doe.models import DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar


def _run(run_id, **values):
    return ExperimentRun(run_id, 1, {k: str(v) for k, v in values.items()})


class TestFittedEffects:
    def test_effect_and_power_with_one_error_df(self):
        """2² factorial, y = 10 + 2a + b + 0.5ab (coded a, b).

        The first-order fit leaves the interaction as residual: ±0.5 at each
        run, SSE = 1 on 4 - 3 = 1 df, MSE = 1.  Effects are twice the
        coefficients: A 4, B 2.  Each coefficient's variance factor is 1/4,
        so A's non-centrality is 2² / (1/4) / 1 = 16 and B's 4.
        """
        factors = [Factor("A", ["0", "1"], type="continuous"),
                   Factor("B", ["0", "1"], type="continuous")]
        runs, ys = [], {}
        for i, (a, b) in enumerate([(-1, -1), (1, -1), (-1, 1), (1, 1)], 1):
            runs.append(_run(i, A=(a + 1) // 2, B=(b + 1) // 2))
            ys[i] = 10 + 2 * a + b + 0.5 * a * b
        eff = _fitted_effects(runs, ys, ["A", "B"], factors)
        crit = f_dist.ppf(0.95, 1, 1)
        assert [e.factor_name for e in eff] == ["A", "B"]
        assert eff[0].effect == pytest.approx(4.0)
        assert eff[1].effect == pytest.approx(2.0)
        assert eff[0].power == pytest.approx(ncf.sf(crit, 1, 1, 16.0))
        assert eff[1].power == pytest.approx(ncf.sf(crit, 1, 1, 4.0))


class TestCheckStopping:
    @staticmethod
    def _stop(max_phases=10, effect=0.0, power=0.0, phase=0, effects=()):
        cfg = AdaptiveConfig(stopping_max_phases=max_phases,
                             stopping_effect_threshold=effect,
                             stopping_power_threshold=power)
        return _check_stopping(cfg, AdaptiveState(phase=phase, total_runs=0), list(effects))

    def test_zero_max_phases_is_no_limit(self):
        assert self._stop(max_phases=0, phase=0) == (False, "")

    def test_one_phase_limit_stops_after_one_batch(self):
        assert self._stop(max_phases=1, phase=1) == (True, "Maximum phases reached (1)")

    def test_effect_at_the_threshold_does_not_stop(self):
        """The rule is 'below the threshold'."""
        assert self._stop(effect=0.5, effects=[FittedEffect("A", 0.5, None)]) == (False, "")

    def test_power_at_the_threshold_stops(self):
        """The rule is 'reached the threshold'."""
        stop, reason = self._stop(power=0.8, effects=[FittedEffect("A", -2.0, 0.8),
                                                      FittedEffect("B", 1.0, 0.99)])
        assert stop
        assert reason == ("Power (0.8000) for the largest effect (A: 2.0000) "
                          "reached threshold (0.8)")


class TestPerPointNoise:
    def test_pair_and_singleton(self):
        """A singleton first, then a pair (4, 6): variance 2, pooled 2 too."""
        runs = [_run(1, x=0), _run(2, x=1), _run(3, x=1)]
        noise = _per_point_noise_from_replicates(runs, {1: 5.0, 2: 4.0, 3: 6.0}, ["x"])
        assert list(noise) == [2.0, 2.0, 2.0]

    def test_two_groups_pool_for_the_singletons(self):
        """Groups (1, 3) and (10, 12, 14): variances 2 and 4; pooled
        (2 + 8) / (1 + 2) = 10/3 for the singleton."""
        runs = [_run(1, x=0), _run(2, x=0), _run(3, x=1), _run(4, x=1), _run(5, x=1),
                _run(6, x=2)]
        ys = {1: 1.0, 2: 3.0, 3: 10.0, 4: 12.0, 5: 14.0, 6: 7.0}
        noise = _per_point_noise_from_replicates(runs, ys, ["x"])
        assert list(noise) == pytest.approx([2.0, 2.0, 4.0, 4.0, 4.0, 10.0 / 3.0])


class TestFeasibleBatch:
    def test_replacement_requests_and_rounds(self):
        """Batch 4 with 1 feasible run: ask for (4 - 1) x 2^round runs a round;
        the replacements come only in the last round."""
        calls = []

        def propose(n, first_id, seed):
            calls.append((n, seed))
            ok = seed - 100 == _MAX_REPLACEMENT_ROUNDS
            return [_run(0, x=f"{seed}-{i}", ok=int(ok)) for i in range(n)]

        def feasible(values):
            return values["ok"] == "1"

        proposed = [_run(0, x="a", ok=1)] + [_run(0, x=f"b{i}", ok=0) for i in range(3)]
        kept, dropped = _feasible_batch(propose, proposed, feasible, 4, 20, 100)
        assert dropped == 3
        assert [r.run_id for r in kept] == [21, 22, 23, 24]
        assert calls[0] == (6, 101)
        assert calls[1] == (12, 102)
        assert len(calls) == _MAX_REPLACEMENT_ROUNDS

    def test_no_round_beyond_the_last(self):
        """Replacements that would come only after the last round never do."""
        calls = []

        def propose(n, first_id, seed):
            calls.append(seed)
            ok = seed - 100 > _MAX_REPLACEMENT_ROUNDS
            return [_run(0, x=f"{seed}-{i}", ok=int(ok)) for i in range(n)]

        kept, _ = _feasible_batch(propose, [_run(0, x="b", ok=0)],
                                  lambda v: v["ok"] == "1", 1, 0, 100)
        assert kept == []
        assert len(calls) == _MAX_REPLACEMENT_ROUNDS

    def test_a_full_batch_asks_for_nothing(self):
        def propose(n, first_id, seed):  # pragma: no cover - must not be called
            raise AssertionError("asked for replacements")

        kept, dropped = _feasible_batch(propose, [_run(0, x=1), _run(0, x=2)],
                                        lambda v: True, 2, 5, 0)
        assert dropped == 0
        assert [r.run_id for r in kept] == [6, 7]


def test_build_candidate_x_quadratic():
    """Row for coded (0.5, -1): 1, a, b, ab, a², b²."""
    got = _build_candidate_X(np.array([[0.5, -1.0]]), "quadratic", 2)
    assert got.tolist() == [[1.0, 0.5, -1.0, -0.5, 0.25, 1.0]]


def test_decoded_run_is_in_block_one():
    f = [Factor("A", ["0", "10"], type="continuous")]
    run = _decoded_run(7, np.array([0.0]), ["A"], f)
    assert (run.run_id, run.block_id, run.factor_values) == (7, 1, {"A": "5"})


def _cfg(tmp_path, factors, constraints=(), responses=None):
    return DOEConfig(factors=factors, fixed_factors={},
                     responses=responses or [ResponseVar("y", "maximize")],
                     block_count=1, test_script="t.sh", operation="full_factorial",
                     processed_directory="", out_directory=str(tmp_path),
                     constraints=list(constraints))


class TestRefine:
    def test_draws_stay_within_a_quarter_of_the_range(self):
        """Range 10..20: a quarter is 2.5, so draws about 15 stay in 12.5..17.5."""
        f = Factor("A", ["10", "20"], type="continuous", dtype="float")
        cfg = _cfg(".", [f])
        rng = np.random.default_rng(3)
        best = _run(1, A=15)
        vals = [float(_refine_draw(best, ["A"], cfg, rng)["A"]) for _ in range(200)]
        assert min(vals) >= 12.5
        assert max(vals) <= 17.5
        assert max(vals) - min(vals) > 4.0

    def test_new_runs_are_in_block_one(self):
        f = Factor("A", ["0", "10"], type="continuous")
        cfg = _cfg(".", [f])
        matrix = DesignMatrix([_run(1, A=0)], ["A"], "full_factorial")
        runs = _refine_strategy([_run(1, A=0)], {1: 1.0}, cfg, matrix, 2,
                                np.random.default_rng(0), 1)
        assert [r.block_id for r in runs] == [1, 1]


class TestExplore:
    def test_runs_fill_the_gaps_between_existing_points(self):
        """Corners and centre of 0..10 x 0..10 are taken: in the unit square no
        point is more than 0.5 from all of them (the edge midpoints).  Each
        new run is the farthest of its candidates from the points so far, so
        the first lies at least 0.4 from every existing point."""
        from doe.adaptive import _explore_strategy
        factors = [Factor("A", ["0", "10"], type="continuous", dtype="float"),
                   Factor("B", ["0", "10"], type="continuous", dtype="float")]
        cfg = _cfg(".", factors)
        pts = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 5)]
        runs = [_run(i, A=a, B=b) for i, (a, b) in enumerate(pts, 1)]
        matrix = DesignMatrix(runs, ["A", "B"], "full_factorial")
        new = _explore_strategy(runs, cfg, matrix, 3, np.random.default_rng(5), 5)
        assert [(r.run_id, r.block_id) for r in new] == [(6, 1), (7, 1), (8, 1)]
        first = (float(new[0].factor_values["A"]) / 10, float(new[0].factor_values["B"]) / 10)
        dists = [np.hypot(first[0] - a / 10, first[1] - b / 10) for a, b in pts]
        assert 0.4 <= min(dists) <= 0.5

    def test_categorical_levels_are_spread(self):
        """One three-level categorical factor, every run so far at 'a'
        (coded 0): the farthest candidates are near 1, level 'c'; the rest
        of the batch then fills in 'b'."""
        from doe.adaptive import _explore_strategy
        f = Factor("C", ["a", "b", "c"])
        cfg = _cfg(".", [f])
        runs = [_run(1, C="a"), _run(2, C="a")]
        matrix = DesignMatrix(runs, ["C"], "full_factorial")
        new = _explore_strategy(runs, cfg, matrix, 2, np.random.default_rng(0), 2)
        assert [r.factor_values["C"] for r in new] == ["c", "b"]

    def test_two_level_categorical_codes_its_levels_zero_and_one(self):
        """Every run at 'y' (coded 1): the farthest candidate is near 0, 'x'."""
        from doe.adaptive import _explore_strategy
        f = Factor("C", ["x", "y"])
        cfg = _cfg(".", [f])
        runs = [_run(1, C="y")]
        matrix = DesignMatrix(runs, ["C"], "full_factorial")
        new = _explore_strategy(runs, cfg, matrix, 1, np.random.default_rng(0), 1)
        assert new[0].factor_values["C"] == "x"


class TestModelGuided:
    def test_uncertainty_runs_go_to_the_corners(self, tmp_path):
        """2² factorial plus a centre run, linear model: X'X = diag(5, 4, 4),
        so a point's leverage 1/5 + (a² + b²)/4 is largest at the corners.
        The runs after the model optimum are the highest-leverage
        candidates, each far from the centre."""
        factors = [Factor("A", ["0", "10"], type="continuous", dtype="float"),
                   Factor("B", ["0", "10"], type="continuous", dtype="float")]
        cfg = _cfg(tmp_path, factors)
        runs = [_run(i, A=a, B=b) for i, (a, b) in
                enumerate([(0, 0), (10, 0), (0, 10), (10, 10), (5, 5)], 1)]
        ys = {1: 1.0, 2: 3.0, 3: 2.0, 4: 4.5, 5: 2.4}
        matrix = DesignMatrix(runs, ["A", "B"], "full_factorial")
        batch = _model_guided_strategy(runs, ys, cfg.responses[0], cfg, matrix, 4,
                                       np.random.default_rng(0), 5)
        assert len(batch) == 4
        for run in batch[1:]:
            a = (float(run.factor_values["A"]) - 5) / 5
            b = (float(run.factor_values["B"]) - 5) / 5
            assert a * a + b * b > 1.2


class TestPlanNextBatch:
    _FACTORS = [Factor("A", ["0", "10"], type="continuous"),
                Factor("B", ["0", "10"], type="continuous")]
    _POINTS = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 5)]

    def _study(self, tmp_path, missing=(), constraints=(), responses=None):
        cfg = _cfg(tmp_path, self._FACTORS, constraints, responses)
        runs = [_run(i, A=a, B=b) for i, (a, b) in enumerate(self._POINTS, 1)]
        for run, (a, b) in zip(runs, self._POINTS):
            if run.run_id in missing:
                continue
            with open(os.path.join(tmp_path, f"run_{run.run_id}.json"), "w") as f:
                json.dump({"y": 1 + 0.2 * a + 0.1 * b + 0.01 * a * b,
                           "z": 5 - 0.1 * a + 0.3 * b}, f)
        return DesignMatrix(runs, ["A", "B"], "full_factorial"), cfg

    def test_named_state_is_read_back_and_a_missing_result_is_skipped(self, tmp_path):
        """Run 5's result is missing: the batch is planned from the other four,
        and the second call reads the named state its first call wrote."""
        matrix, cfg = self._study(tmp_path, missing={5})
        acfg = AdaptiveConfig(strategy="refine", batch_size=2, stopping_max_phases=10)
        new, state = plan_next_batch(matrix, cfg, acfg, seed=1, state_name="b")
        assert state.total_runs == 4
        assert os.path.exists(os.path.join(tmp_path, "adaptive_state_b.json"))
        assert (new.factor_names, new.operation) == (["A", "B"], "adaptive_phase_1")
        assert new.metadata["n_blocks"] == 1
        assert [r.run_id for r in new.runs] == [6, 7]
        new, state = plan_next_batch(matrix, cfg, acfg, seed=1, state_name="b")
        assert state.phase == 2
        assert _load_state(str(tmp_path), "b").phase == 2
        assert _load_state(str(tmp_path)) is None

    def test_stopping_returns_an_empty_adaptive_batch(self, tmp_path):
        matrix, cfg = self._study(tmp_path)
        acfg = AdaptiveConfig(strategy="refine", batch_size=2, stopping_max_phases=1)
        with open(os.path.join(tmp_path, "adaptive_state_s.json"), "w") as f:
            json.dump({"phase": 1}, f)
        new, state = plan_next_batch(matrix, cfg, acfg, state_name="s")
        assert state.should_stop
        assert (new.runs, new.factor_names, new.operation, new.metadata) == \
            ([], ["A", "B"], "adaptive", {})
        saved = _load_state(str(tmp_path), "s")
        assert (saved.phase, saved.should_stop, saved.total_runs) == (1, True, 5)

    @pytest.mark.parametrize("strategy", ["explore", "balanced"])
    def test_sampling_strategies_draw_feasible_runs_themselves(self, tmp_path, capsys,
                                                               strategy):
        """With a constraint, explore and balanced redraw broken runs, so the
        planner has nothing to drop."""
        matrix, cfg = self._study(tmp_path, constraints=["A + B <= 8"])
        acfg = AdaptiveConfig(strategy=strategy, batch_size=4, stopping_max_phases=10)
        new, _ = plan_next_batch(matrix, cfg, acfg, seed=2)
        assert "Constraints removed" not in capsys.readouterr().out
        assert all(float(r.factor_values["A"]) + float(r.factor_values["B"]) <= 8
                   for r in new.runs)

    @pytest.mark.parametrize("strategy, responses", [
        ("bayesian", None),
        ("multi_objective", [ResponseVar("y", "maximize"), ResponseVar("z", "minimize")]),
    ])
    def test_seeded_strategies_repeat(self, tmp_path, strategy, responses):
        """The seed reaches the seeded strategies: the same seed, the same batch."""
        batches = []
        for _ in range(2):
            matrix, cfg = self._study(tmp_path, responses=responses)
            acfg = AdaptiveConfig(strategy=strategy, batch_size=3, stopping_max_phases=10)
            new, _ = plan_next_batch(matrix, cfg, acfg, seed=11)
            batches.append([r.factor_values for r in new.runs])
            os.remove(os.path.join(tmp_path, "adaptive_state.json"))
        assert batches[0] == batches[1]

    def test_constraint_replacements_are_reported(self, tmp_path, capsys):
        """model_guided does not see the constraints: its high-leverage runs
        go to the corners, and A + B <= 4 breaks two of them, which the
        planner replaces."""
        matrix, cfg = self._study(tmp_path, constraints=["A + B <= 4"])
        acfg = AdaptiveConfig(strategy="model_guided", batch_size=3, stopping_max_phases=10)
        new, _ = plan_next_batch(matrix, cfg, acfg, seed=4)
        assert capsys.readouterr().err.strip() == (
            "Constraints removed 2 proposed run(s) that broke them; 3 feasible run(s) "
            "kept (replacements drawn).")
        assert new.metadata["n_infeasible_dropped"] == 2
        assert all(float(r.factor_values["A"]) + float(r.factor_values["B"]) <= 4
                   for r in new.runs)


def test_load_state_defaults(tmp_path):
    with open(os.path.join(tmp_path, "adaptive_state.json"), "w") as f:
        json.dump({}, f)
    assert _load_state(str(tmp_path)) == AdaptiveState(
        phase=0, total_runs=0, completed_phases=[], should_stop=False, stop_reason="")
