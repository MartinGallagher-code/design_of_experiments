# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-040, second pass: hand-checked values for the survivors of the fresh
mutation run on 0.9.2's code.

Each test names what it pins and works the expected value out in its
comment. docs/mutation-survivors.txt lists the survivors left, with the
reason each is equivalent, presentation or search.
"""

import json
import math
import os

import pytest

from doe.adaptive import AdaptiveState, _load_state, _save_state, _state_filename
from doe.models import Factor
from doe.rsm import RSMModel, optimize_surface

# gain in coded units c (x = 5 + 5c): -(5c - 5)^2 for each factor, highest
# (0) at x = y = 10 (test_constraints_commands' surface).
_XY = [Factor("x", ["0", "10"], "continuous"), Factor("y", ["0", "10"], "continuous")]
_GAIN = {"intercept": -50.0, "x": 50.0, "y": 50.0, "x^2": -25.0, "y^2": -25.0, "x*y": 0.0}


class TestAdaptiveStateFile:
    def test_stop_reason_survives_a_save_and_load(self, tmp_path):
        state = AdaptiveState(phase=2, total_runs=7,
                              completed_phases=[{"phase": 1, "n_runs": 3}],
                              should_stop=True, stop_reason="Maximum phases reached (2)")
        _save_state(state, str(tmp_path))
        assert _load_state(str(tmp_path)) == state

    def test_the_file_is_indented_json(self, tmp_path):
        _save_state(AdaptiveState(phase=1, total_runs=3), str(tmp_path))
        text = (tmp_path / "adaptive_state.json").read_text()
        assert text == json.dumps({"phase": 1, "total_runs": 3, "completed_phases": [],
                                   "should_stop": False, "stop_reason": ""}, indent=2)

    def test_an_x_at_either_end_of_the_name_is_kept(self):
        """Only underscores are stripped from the ends of the safe name."""
        assert _state_filename("Xray_X") == "adaptive_state_Xray_X.json"
        assert _state_filename("_x_") == "adaptive_state_x.json"


class TestOptimizeSurfaceResults:
    """The whole dictionary ``optimize_surface`` returns on each of its
    paths, not only the settings."""

    def test_pooled_curvature_has_no_optimum(self):
        """Squared terms estimated only in total (centre points): no
        located optimum, and the model's own note says why."""
        model = RSMModel("gain", dict(_GAIN), 1.0, 1.0, {}, 0.0,
                         pooled_squares=["x^2", "y^2"], curvature_df=1)
        assert optimize_surface(model, ["x", "y"], _XY) == {
            "optimal_settings": {}, "predicted_value": 0.0,
            "converged": False, "accepted": False,
            "reason": model.curvature_note()}

    def test_constrained_optimum(self):
        """x + y + z <= 10 with z = 2: the best point with x + y <= 8 is
        x = y = 4, where each factor gives -(5(-0.2) - 5)^2 = -36."""
        model = RSMModel("gain", dict(_GAIN), 1.0, 1.0, {}, 0.0)
        r = optimize_surface(model, ["x", "y"], _XY,
                             constraints=["x + y + z <= 10"], fixed_factors={"z": "2"})
        assert r == {
            "optimal_settings": {"x": "4", "y": "4"},
            "predicted_value": pytest.approx(-72.0),
            "converged": False, "accepted": True,
            "reason": ("The unconstrained optimum (x=10, y=10) breaks the constraint "
                       "'x + y + z <= 10'; this is the best point found that "
                       "satisfies every constraint"),
            "unconstrained_settings": {"x": "10", "y": "10"},
            "broken_constraint": "x + y + z <= 10"}

    def test_no_feasible_point(self):
        model = RSMModel("gain", dict(_GAIN), 1.0, 1.0, {}, 0.0)
        assert optimize_surface(model, ["x", "y"], _XY, constraints=["x < -1"]) == {
            "optimal_settings": {}, "predicted_value": 0.0,
            "converged": False, "accepted": False,
            "reason": ("The unconstrained optimum (x=10, y=10) breaks the constraint "
                       "'x < -1', and no sampled point in the factor ranges "
                       "satisfies every constraint"),
            "unconstrained_settings": {"x": "10", "y": "10"},
            "broken_constraint": "x < -1"}


# ---------------------------------------------------------------------------
# adaptive._mixture_batch and _mixture_model_guided (DOE-034 F18)
# ---------------------------------------------------------------------------

def _blend_cfg(constraints=()):
    from doe.models import DOEConfig, ResponseVar
    factors = [Factor(n, ["0", "100"], type="continuous", dtype="float") for n in "abc"]
    return DOEConfig(factors=factors, fixed_factors={},
                     responses=[ResponseVar("y", "maximize"), ResponseVar("z", "minimize")],
                     block_count=1, test_script="", operation="mixture_simplex_centroid",
                     processed_directory="", out_directory="", constraints=list(constraints))


# The seven simplex-centroid blends, as proportions of a, b, c.
_CENTROID = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (.5, .5, 0), (.5, 0, .5), (0, .5, .5),
             (1 / 3, 1 / 3, 1 / 3)]


def _blend_runs(blends):
    from doe.models import ExperimentRun
    return [ExperimentRun(i, 1, {n: f"{100 * p:.6g}" for n, p in zip("abc", b)})
            for i, b in enumerate(blends, start=1)]


def _y(b):
    a, bb, c = b
    return 10 * a + 12 * bb + 8 * c + 20 * a * bb + 5 * a * c - 10 * bb * c


def _z(b):
    a, bb, c = b
    return 3 * a + bb + 2 * c + 4 * a * bb


def _settings(cfg, shares):
    from doe.design import _mixture_settings
    return _mixture_settings(cfg, list(shares))


def _explore_picks(known, n, rng, feasible=None, cfg=None):
    """explore as its docstring has it: for each run, of uniformly random
    blends (max(100, 20 n) of them), the one farthest from every blend so
    far; with a constraint, the farthest one that satisfies it."""
    import numpy as np
    points, picks = np.array(known, dtype=float), []
    for _ in range(n):
        cand = rng.dirichlet(np.ones(3), size=max(100, n * 20))
        nearest = np.array([min(np.linalg.norm(c - p) for p in points) for c in cand])
        order = sorted(range(len(cand)), key=lambda j: -nearest[j])
        pick = order[0]
        if feasible is not None:
            pick = next((j for j in order if feasible(_settings(cfg, cand[j]))), pick)
        picks.append(cand[pick])
        points = np.vstack([points, cand[pick]])
    return picks


def _refine_picks(best, n, rng, feasible=None, cfg=None):
    """refine: each run (1 - s) best + s d, s uniform on [0, 0.25] and d a
    uniform blend, redrawn (up to 50 times) until it satisfies the
    constraints."""
    import numpy as np
    picks = []
    for _ in range(n):
        for _draw in range(50):
            s = rng.uniform(0.0, 0.25)
            shares = (1 - s) * np.array(best) + s * rng.dirichlet(np.ones(3))
            if feasible is None or feasible(_settings(cfg, shares)):
                break
        picks.append(shares)
    return picks


class TestMixtureNextBatch:
    def _batch(self, strategy, n, seed=3, constraints=(), resp=0, blends=_CENTROID,
               values=None):
        import numpy as np
        from doe.adaptive import _mixture_batch
        from doe.constraints import broken_constraint, parse_constraints
        cfg = _blend_cfg(constraints)
        runs = _blend_runs(blends)
        f = _y if resp == 0 else _z
        responses = {r.run_id: (values[i] if values else f(b))
                     for i, (r, b) in enumerate(zip(runs, blends))}
        feasible = None
        if constraints:
            parsed = parse_constraints(list(constraints))
            feasible = lambda s: broken_constraint(s, parsed, {}) is None  # noqa: E731
        out = _mixture_batch(strategy, runs, responses, cfg.responses[resp], cfg, n,
                             np.random.default_rng(seed), 10, feasible, seed)
        return out, cfg, runs, responses, feasible

    def test_explore_takes_the_farthest_blend_each_time(self):
        """Six runs, so 120 candidates each (20 n > 100)."""
        import numpy as np
        out, cfg, *_ = self._batch("explore", 6)
        expected = _explore_picks(_CENTROID, 6, np.random.default_rng(3))
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]
        assert [(r.run_id, r.block_id) for r in out] == [(i, 1) for i in range(11, 17)]

    def test_explore_skips_blends_that_break_a_constraint(self):
        import numpy as np
        out, cfg, _, _, feasible = self._batch("explore", 3, constraints=["c <= 20"])
        expected = _explore_picks(_CENTROID, 3, np.random.default_rng(3), feasible, cfg)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]
        assert all(float(r.factor_values["c"]) <= 20 for r in out)

    def test_explore_with_no_feasible_blend_keeps_the_farthest(self):
        """No blend has a + b + c above 100: the farthest blend is kept,
        for plan_next_batch to drop and report."""
        import numpy as np
        out, cfg, *_ = self._batch("explore", 2, constraints=["a + b + c > 101"])
        expected = _explore_picks(_CENTROID, 2, np.random.default_rng(3))
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]

    def test_refine_steps_from_the_best_blend(self):
        """y is highest at the a-b edge midpoint (0.5, 0.5, 0): 16."""
        import numpy as np
        out, cfg, *_ = self._batch("refine", 8)
        expected = _refine_picks((.5, .5, 0), 8, np.random.default_rng(3))
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]
        assert [(r.run_id, r.block_id) for r in out] == [(i, 1) for i in range(11, 19)]
        # Each proposal is at most a quarter of the way to another blend.
        for r in out:
            shares = [float(r.factor_values[n]) / 100 for n in "abc"]
            assert max(abs(s - b) for s, b in zip(shares, (.5, .5, 0))) <= .25 + 1e-6

    def test_refine_minimises_from_the_lowest_blend(self):
        """z (minimise) is lowest at the b vertex (0, 1, 0): 1."""
        import numpy as np
        out, cfg, *_ = self._batch("refine", 4, resp=1)
        expected = _refine_picks((0, 1, 0), 4, np.random.default_rng(3))
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]

    def test_refine_centres_on_the_best_feasible_blend(self):
        """b <= 40 rules out the blends with b = 0.5 or 1, the best among
        them (0.5, 0.5, 0) included. Of the rest the centroid is best:
        y = 10 + 15/9 = 11.67, over (0.5, 0, 0.5) at 10.25, a at 10 and c
        at 8. (The centroid's run is written 33.3333, so that is its blend.)"""
        import numpy as np
        out, cfg, _, _, feasible = self._batch("refine", 3, constraints=["b <= 40"])
        best = (.333333, .333333, .333333)
        assert _y(best) == pytest.approx(11.667, abs=1e-3)
        expected = _refine_picks(best, 3, np.random.default_rng(3), feasible, cfg)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]

    def test_refine_with_no_feasible_run_centres_on_the_best(self):
        import numpy as np
        out, cfg, _, _, feasible = self._batch("refine", 2, constraints=["a > 101"])
        expected = _refine_picks((.5, .5, 0), 2, np.random.default_rng(3), feasible, cfg)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]

    @pytest.mark.parametrize("n, n_refine", [(1, 1), (2, 1), (4, 2), (5, 2)])
    def test_balanced_is_half_refine_then_explore(self, n, n_refine):
        """refine for n // 2 runs (at least 1), explore for the rest (at
        least 1), from one random stream: a batch of 1 gets one of each."""
        import numpy as np
        out, cfg, *_ = self._batch("balanced", n)
        rng = np.random.default_rng(3)
        refined = _refine_picks((.5, .5, 0), n_refine, rng)
        explored = _explore_picks(_CENTROID, max(1, n - n_refine), rng)
        assert [r.factor_values for r in out] == [_settings(cfg, p)
                                                  for p in refined + explored]
        assert [r.run_id for r in out] == list(range(11, 11 + len(refined) + len(explored)))

    def test_bayesian_proposes_by_expected_improvement(self, capsys):
        import numpy as np
        from doe.adaptive import _propose_ei_batch
        from doe.bo import fit_gp
        out, cfg, runs, responses, _ = self._batch("bayesian", 3, seed=4)
        known = np.array(_CENTROID, dtype=float)
        y = np.array([responses[r.run_id] for r in runs])
        gp = fit_gp(known, y, seed=4)
        chosen = _propose_ei_batch(gp, 3, lambda k, g: g.dirichlet(np.ones(3), size=k),
                                   direction="maximize", seed=4)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in chosen]
        assert [(r.run_id, r.block_id) for r in out] == [(11, 1), (12, 1), (13, 1)]
        assert capsys.readouterr().out == ""

    def test_bayesian_minimises(self, capsys):
        import numpy as np
        from doe.adaptive import _propose_ei_batch
        from doe.bo import fit_gp
        out, cfg, runs, responses, _ = self._batch("bayesian", 2, seed=4, resp=1)
        gp = fit_gp(np.array(_CENTROID, dtype=float),
                    np.array([responses[r.run_id] for r in runs]), seed=4)
        chosen = _propose_ei_batch(gp, 2, lambda k, g: g.dirichlet(np.ones(3), size=k),
                                   direction="minimize", seed=4)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in chosen]

    def test_bayesian_that_cannot_fit_explores_and_says_so(self, capsys, monkeypatch):
        import numpy as np
        from doe import bo

        def fail(*a, **k):
            raise np.linalg.LinAlgError("singular")
        monkeypatch.setattr(bo, "fit_gp", fail)
        out, cfg, *_ = self._batch("bayesian", 2, seed=4)
        assert capsys.readouterr().out == (
            "Note: bayesian could not fit its Gaussian process (singular); "
            "these runs come from the explore strategy instead.\n")
        expected = _explore_picks(_CENTROID, 2, np.random.default_rng(4))
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]


class TestMixtureModelGuided:
    def _batch(self, n, resp=0, blends=_CENTROID, seed=7):
        return TestMixtureNextBatch()._batch("model_guided", n, seed=seed, resp=resp,
                                             blends=blends)

    def _expected(self, cfg, runs, responses, resp, n, seed, blends):
        """The Scheffé optimum, then the candidates (max(200, 50 n) uniform
        blends) in order of prediction variance x'(X'X)^-1 x, each kept if
        more than 0.2 from every blend kept, then explore for any left."""
        import numpy as np
        from doe.mixture import fit_scheffe, optimize_on_simplex, scheffe_form, scheffe_row
        model = fit_scheffe(runs, responses, list("abc"),
                            model_form=scheffe_form(3, len(runs)))
        opt = optimize_on_simplex(model, cfg.factors, cfg.responses[resp].optimize)
        rng = np.random.default_rng(seed)
        X = np.array([scheffe_row(list(b), model.model_form) for b in blends])
        inv = np.linalg.pinv(X.T @ X)
        cand = rng.dirichlet(np.ones(3), size=max(200, n * 50))
        var = [scheffe_row(list(c), model.model_form) @ inv
               @ scheffe_row(list(c), model.model_form) for c in cand]
        kept = [np.array(opt.proportions)]
        for j in sorted(range(len(cand)), key=lambda j: -var[j]):
            if len(kept) == n:
                break
            if all(np.linalg.norm(cand[j] - k) > 0.2 for k in kept):
                kept.append(cand[j])
        kept += _explore_picks(blends, n - len(kept), rng) if len(kept) < n else []
        return model, opt, kept

    def test_optimum_then_the_most_uncertain_blends(self, capsys):
        out, cfg, runs, responses, _ = self._batch(4)
        model, opt, kept = self._expected(cfg, runs, responses, 0, 4, 7, _CENTROID)
        assert model.model_form == "quadratic"
        assert out[0].factor_values == {"a": "45", "b": "55", "c": "0"}
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in kept]
        assert [r.run_id for r in out] == [11, 12, 13, 14]
        assert capsys.readouterr().out == ""

    def test_minimise_starts_at_the_lowest_blend(self):
        """z = 3a + b + 2c + 4ab is lowest at the b vertex: 1."""
        out, cfg, runs, responses, _ = self._batch(2, resp=1)
        assert out[0].factor_values == {"a": "0", "b": "100", "c": "0"}
        _, _, kept = self._expected(cfg, runs, responses, 1, 2, 7, _CENTROID)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in kept]

    def test_too_few_runs_for_a_quadratic_fit_the_linear_form(self, capsys):
        """Four blends leave no degree of freedom over the quadratic form's
        six terms, so the linear form (three terms) is fitted
        (``scheffe_form``) and the batch starts at its optimum."""
        blends = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (1 / 3, 1 / 3, 1 / 3)]
        out, cfg, runs, responses, _ = self._batch(2, blends=blends)
        model, opt, kept = self._expected(cfg, runs, responses, 0, 2, 7, blends)
        assert model.model_form == "linear"
        assert capsys.readouterr().out == ""
        assert out[0].factor_values == _settings(cfg, opt.proportions)
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in kept]

    def test_a_batch_larger_than_the_spaced_blends_is_topped_up_by_explore(self):
        out, cfg, runs, responses, _ = self._batch(30)
        _, _, kept = self._expected(cfg, runs, responses, 0, 30, 7, _CENTROID)
        assert len(kept) == 30
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in kept]
        assert [r.run_id for r in out] == list(range(11, 41))

    def test_without_a_model_of_every_term_it_explores_and_says_so(self, capsys):
        """Every blend has a = 0, so a's term cannot be estimated."""
        import numpy as np
        blends = [(0, 1, 0), (0, .5, .5), (0, 0, 1), (0, .25, .75)]
        out, cfg, *_ = self._batch(2, blends=blends)
        assert capsys.readouterr().out == (
            "Note: model_guided has no Scheffé model that estimates every term from "
            "these runs; these runs come from the explore strategy instead.\n")
        expected = _explore_picks(blends, 2, np.random.default_rng(7))
        assert [r.factor_values for r in out] == [_settings(cfg, p) for p in expected]


# ---------------------------------------------------------------------------
# design: the mixture candidates and efficiencies, Resolution V generators,
# the categorical signs of a definitive screening design
# ---------------------------------------------------------------------------

def test_mixture_candidates_of_three_components():
    """Every vertex, every edge midpoint, the centroid, then the axial
    blends: (q + 1) / 2q = 2/3 of one component and 1/2q = 1/6 of each other."""
    from doe.design import _mixture_candidates
    third, sixth = 1 / 3, 1 / 6
    expected = [[1, 0, 0], [0, 1, 0], [0, 0, 1],
                [.5, .5, 0], [.5, 0, .5], [0, .5, .5],
                [third, third, third],
                [2 / 3, sixth, sixth], [sixth, 2 / 3, sixth], [sixth, sixth, 2 / 3]]
    got = _mixture_candidates(3)
    assert len(got) == len(expected)
    for point, want in zip(got, expected):
        assert point == pytest.approx(want)


@pytest.mark.parametrize("k, n_extra, generators", [
    # 2^(8-2): G = ABCD, H = ABEF; the words ABCDG, ABEFH and CDEFGH are
    # all five letters or more, so it is Resolution V.
    (6, 2, ["abcd", "abef"]),
    # 2^(11-4): columns 15, 51, 85 and 106 of the 128-run base.
    (7, 4, ["abcd", "abef", "aceg", "bdfg"]),
])
def test_resolution_v_generators_name_only_their_letters(k, n_extra, generators):
    from doe.design import _resolution_generators
    assert _resolution_generators(list("abcdefg"[:k]), n_extra) == generators


class TestMixtureDesignEfficiency:
    """``_evaluate_mixture_design`` scores the blends as proportions,
    whatever units the components are written in."""

    def _eval(self, blends, low, high):
        from doe.design import _evaluate_mixture_design
        from doe.models import DesignMatrix, DOEConfig, ExperimentRun
        factors = [Factor(n, [str(low), str(high)], type="continuous", dtype="float")
                   for n in "abc"]
        cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[], block_count=1,
                        test_script="", operation="mixture_simplex_lattice",
                        processed_directory="", out_directory="")
        runs = [ExperimentRun(i, 1, {n: str(low + p * (high - low)) for n, p in zip("abc", b)})
                for i, b in enumerate(blends, start=1)]
        return _evaluate_mixture_design(DesignMatrix(runs, list("abc"), "x"), cfg)

    def test_the_lattice_twice_scores_100_percent(self):
        """The {3, 2} lattice run twice (12 runs) is fitted with the
        quadratic form (p = 6) and is its own reference: M = M*, so D is
        100%; every point has leverage 6/12, so G = 6 / (12 x 0.5) = 100%."""
        lattice = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (.5, .5, 0), (.5, 0, .5), (0, .5, .5)]
        for low, high in [(0, 1), (10, 30), (0, 100)]:
            m = self._eval(lattice * 2, low, high)
            assert m == {"scheffe_terms": 6.0, "d_efficiency": pytest.approx(100.0),
                         "g_efficiency": pytest.approx(100.0)}

    def test_the_centroid_design_in_any_units(self):
        """The 7-run simplex-centroid design scores the same in 10..30 as
        in proportions: the quadratic form's |X'X/7| over the lattice's."""
        centroid = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (.5, .5, 0), (.5, 0, .5), (0, .5, .5),
                    (1 / 3, 1 / 3, 1 / 3)]
        base = self._eval(centroid, 0, 1)
        assert base["scheffe_terms"] == 6.0 and 0 < base["d_efficiency"] < 100
        assert self._eval(centroid, 10, 30) == pytest.approx(base)


class TestCategoricalZeroSigns:
    def _score(self, c, cols, signs):
        import itertools
        return sum(signs[j] * c[j, k] + signs[k] * c[k, j] > 0
                   for j, k in itertools.combinations(cols, 2))

    def test_up_to_twelve_columns_the_first_best_assignment(self):
        """Every assignment is tried, in itertools.product order, and the
        first with the fewest bad pairs wins."""
        import itertools
        from doe.conference import conference_matrix
        from doe.design import _categorical_zero_signs
        c = conference_matrix(14)
        cols = list(range(12))
        signs = _categorical_zero_signs(c, cols, {j: j for j in cols})
        first_best = min((dict(zip(cols, combo))
                          for combo in itertools.product((1.0, -1.0), repeat=12)),
                         key=lambda s: self._score(c, cols, s))
        assert signs == first_best

    @pytest.mark.parametrize("n_cols", [13, 14])
    def test_past_twelve_single_flips_until_none_helps(self, n_cols):
        """Signs of +-1 that no single flip improves."""
        from doe.conference import conference_matrix
        from doe.design import _categorical_zero_signs
        c = conference_matrix(14)
        cols = list(range(n_cols))
        signs = _categorical_zero_signs(c, cols, {j: j for j in cols})
        assert sorted(signs) == cols
        assert set(signs.values()) <= {1.0, -1.0}
        score = self._score(c, cols, signs)
        for j in cols:
            flipped = {**signs, j: -signs[j]}
            assert self._score(c, cols, flipped) >= score

    def test_flips_continue_until_a_pass_changes_nothing(self):
        """A symmetric +-1 matrix (seed 0) where the first pass of flips
        leaves a flip that still helps: a later pass must make it."""
        import numpy as np
        from doe.design import _categorical_zero_signs
        a = np.random.default_rng(0).choice([-1.0, 1.0], size=(14, 14))
        c = np.triu(a, 1)
        c = c + c.T
        cols = list(range(14))
        signs = _categorical_zero_signs(c, cols, {j: j for j in cols})
        score = self._score(c, cols, signs)
        assert all(self._score(c, cols, {**signs, j: -signs[j]}) >= score for j in cols)


class TestDOptimalAugmentExchange:
    def _cfg(self, factors, operation="full_factorial"):
        from doe.models import DOEConfig
        return DOEConfig(factors=factors, fixed_factors={}, responses=[], block_count=1,
                         test_script="t.sh", operation=operation, processed_directory="",
                         out_directory="")

    @pytest.mark.parametrize("n_new, seed", [(3, 0), (4, 2), (5, 0)])
    def test_swaps_continue_until_none_helps(self, n_new, seed):
        """From (0, 0), the added runs are such that no single run swapped
        for another candidate (the 3 x 3 grid) raises det(X'X); these
        starts need more than one pass of swaps to get there."""
        import itertools
        import numpy as np
        from doe.design import _d_optimal_augment
        from doe.models import ExperimentRun
        from doe.rsm import _build_design_matrix
        f = [Factor(n, ["0", "10"], "continuous") for n in "AB"]

        def det(runs):
            X, _ = _build_design_matrix(runs, ["A", "B"], f, model_type="linear")
            return np.linalg.det(X.T @ X)
        existing = [ExperimentRun(1, 1, {"A": "0", "B": "0"})]
        out = _d_optimal_augment(existing, self._cfg(f), n_new, 1, 1, seed=seed)
        new, best = out[1:], det(out)
        for i, c in itertools.product(range(n_new),
                                      itertools.product(("0", "5", "10"), repeat=2)):
            trial = new[:i] + [ExperimentRun(0, 2, dict(zip("AB", c)))] + new[i + 1:]
            assert det(existing + trial) <= best * (1 + 1e-9)

    def test_a_mixture_is_scored_on_the_quadratic_form_when_it_fits(self):
        """The three vertices plus four blends make seven runs, enough for
        the quadratic Scheffé form (six terms and one to spare). Its three
        cross terms need blends with two components, so the edge midpoints
        must all be among the added runs (the linear form would not need
        them: more vertices score higher there)."""
        from doe.design import _d_optimal_augment
        from doe.models import ExperimentRun
        f = [Factor(n, ["0", "100"], type="continuous", dtype="float") for n in "abc"]
        existing = [ExperimentRun(i, 1, dict(zip("abc", v))) for i, v in
                    enumerate([("100", "0", "0"), ("0", "100", "0"), ("0", "0", "100")], 1)]
        out = _d_optimal_augment(existing, self._cfg(f, "mixture_simplex_lattice"), 4, 3, 1,
                                 mixture=True)
        added = [tuple(r.factor_values[n] for n in "abc") for r in out[3:]]
        for midpoint in [("50", "50", "0"), ("50", "0", "50"), ("0", "50", "50")]:
            assert midpoint in added


class TestAugmentMessages:
    """The wording of augment_design's refusals, notes and warnings, and
    the bound on the number of centre runs."""

    def _square(self, operation="full_factorial"):
        import itertools
        from .test_mutation_design import _cfg, _cont, _matrix
        f = [_cont("A", "1", "3", dtype="float"), _cont("B", "1", "3", dtype="float")]
        m = _matrix(list(itertools.product((1, 3), repeat=2)), "AB")
        return m, _cfg(f, operation)

    def _blends(self):
        from .test_mutation_design import _cfg, _matrix
        f = [Factor(n, ["0", "100"], type="continuous", dtype="float") for n in "abc"]
        m = _matrix([(100, 0, 0), (0, 100, 0), (0, 0, 100), (50, 50, 0)], "abc")
        return m, _cfg(f, "mixture_simplex_centroid")

    def test_centre_runs_up_to_the_run_limit(self, monkeypatch):
        from doe import design
        from doe.design import augment_design
        monkeypatch.setattr(design, "MAX_RUNS", 3)
        m, cfg = self._square()
        out = augment_design(m, cfg, "center_points", n_center=3, seed=1)
        assert out.metadata["n_augmented_runs"] == 3
        with pytest.raises(ValueError) as err:
            augment_design(m, cfg, "center_points", n_center=4, seed=1)
        assert str(err.value) == "--center 4 is more runs than doe builds (3)."

    def test_no_centre_runs_is_refused(self):
        from doe.design import augment_design
        m, cfg = self._square()
        with pytest.raises(ValueError) as err:
            augment_design(m, cfg, "center_points", n_center=0)
        assert str(err.value) == "center_points needs at least one centre run"

    def test_an_unknown_type_is_refused(self):
        from doe.design import augment_design
        m, cfg = self._square()
        with pytest.raises(ValueError) as err:
            augment_design(m, cfg, "mirror")
        assert str(err.value) == ("Unknown augment_type: mirror. Choose from: "
                                  "fold_over, star_points, center_points, d_optimal")

    def test_star_points_need_a_numeric_factor(self):
        from doe.design import augment_design
        from .test_mutation_design import _cfg, _matrix
        f = [Factor("T", ["x", "y"], type="categorical")]
        with pytest.raises(ValueError) as err:
            augment_design(_matrix([("x",), ("y",)], "T"), _cfg(f), "star_points")
        assert str(err.value) == ("star_points needs at least one continuous or ordinal "
                                  "factor with numeric levels")

    def test_a_new_block_of_centre_points_is_confounded_with_curvature(self):
        """The 2^2 factorial has no centre run, so a block of centre runs
        is the only place curvature shows: the block's shift and the
        squared terms cannot be told apart."""
        from doe.design import augment_design
        m, cfg = self._square()
        out = augment_design(m, cfg, "center_points", seed=1)
        assert out.metadata["warnings"] == [
            "block 2 is confounded with curvature: a quadratic fit cannot tell the new "
            "block's shift from the squared terms, so neither can be estimated. Centre "
            "points in the earlier block(s) separate them (doe generate "
            "--replicate-center N)"]

    def test_a_mixture_cannot_be_folded_over(self):
        from doe.design import augment_design
        m, cfg = self._blends()
        with pytest.raises(ValueError) as err:
            augment_design(m, cfg, "fold_over")
        assert str(err.value) == (
            "fold_over is not defined for a mixture design: mirroring a blend's "
            "components does not give a blend (they would no longer add to 100%). "
            "Use center_points, star_points (axial check blends) or d_optimal")

    def test_a_mixture_is_starred_with_its_axial_blends(self):
        """Three axial blends (2/3 of one component, 1/6 of each other)
        and the two default centre runs at the centroid."""
        from doe.design import augment_design
        m, cfg = self._blends()
        out = augment_design(m, cfg, "star_points", seed=1)
        assert out.metadata["notes"] == [
            "mixture design: the star points are the axial check blends, halfway from "
            "the centroid to each vertex (--alpha and --out-of-range do not apply)"]
        assert out.metadata["warnings"] == []
        assert sorted(tuple(r.factor_values.values()) for r in out.runs[4:]) == [
            ("16.6667", "16.6667", "66.6667"), ("16.6667", "66.6667", "16.6667"),
            ("33.3333", "33.3333", "33.3333"), ("33.3333", "33.3333", "33.3333"),
            ("66.6667", "16.6667", "16.6667")]


# ---------------------------------------------------------------------------
# optimize: the mixture report (recommend) and multi-objective search
# ---------------------------------------------------------------------------

def _abc_study(tmp_path, points, ys, responses):
    from .test_mutation_optimize import _mixture_study
    return _mixture_study(tmp_path, points, ys, responses)


_ABC_CENTROID = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (.5, .5, 0), (.5, 0, .5), (0, .5, .5),
                 (1 / 3, 1 / 3, 1 / 3)]


def test_mixture_optimum_names_its_model_after_the_response():
    """The Scheffé model mixture_optimum returns carries the response's name."""
    from doe.models import ExperimentRun, Factor
    from doe.optimize import mixture_optimum
    runs = [ExperimentRun(i, 1, dict(zip("ABC", map(repr, b))))
            for i, b in enumerate(_ABC_CENTROID, 1)]
    ys = {r.run_id: float(i) for i, r in enumerate(runs, 1)}
    factors = [Factor(n, ["0", "1"], type="continuous") for n in "ABC"]
    model, _point = mixture_optimum(runs, ys, list("ABC"), factors, "Y1", "maximize")
    assert model.response_name == "Y1"


class TestRecommendMixtureReport:
    def _report(self, tmp_path, capsys, points, ys):
        from doe.models import ResponseVar
        from doe.optimize import _recommend_mixture
        matrix, cfg = _abc_study(tmp_path, points, [{"Y": y} for y in ys],
                                 [ResponseVar("Y", "maximize")])
        _recommend_mixture(matrix.runs, {r.run_id: y for r, y in zip(matrix.runs, ys)},
                           list("ABC"), cfg, "Y", "maximize")
        return capsys.readouterr().out

    def test_a_negative_coefficient_has_no_plus_sign(self, tmp_path, capsys):
        """y = A + 2B + 3C - 8AC exactly: the A*C coefficient is -8."""
        ys = [a + 2 * b + 3 * c - 8 * a * c for a, b, c in _ABC_CENTROID]
        out = self._report(tmp_path, capsys, _ABC_CENTROID, ys)
        lines = out.splitlines()
        assert f"    {'A':30s} +1.0000" in lines
        assert f"    {'A*C':30s} -8.0000" in lines

    def test_terms_after_one_that_is_not_estimable_are_listed(self, tmp_path, capsys):
        """No run contains A, so A, A*B and A*C are not estimable; B, C and
        B*C still are (y = 2B + 3C + 4BC on the B-C edge, run at four
        points: one degree of freedom over the three terms)."""
        points = [(0, 1, 0), (0, 0, 1), (0, .5, .5), (0, .25, .75)] * 2
        ys = [2 * b + 3 * c + 4 * b * c for _, b, c in points]
        out = self._report(tmp_path, capsys, points, ys)
        coefs = out.split("  Coefficients:\n")[1].split("\n\n")[0].splitlines()
        assert [line.split()[0] for line in coefs] == ["A", "B", "C", "A*B", "A*C", "B*C"]
        assert [line.split(None, 1)[1] for line in coefs] == [
            "not estimable", "+2.0000", "+3.0000", "not estimable", "not estimable",
            "+4.0000"]
        assert ("  Mixture optimum not found (Scheffé quadratic model):\n"
                "    A, A*B, A*C cannot be estimated from these runs (no run varies it "
                "on its own), so the model cannot say which blend is best; add runs "
                "that contain it.\n\n") in out

    def test_no_runs_no_model(self, tmp_path, capsys):
        from doe.models import ResponseVar
        from doe.optimize import _recommend_mixture
        _, cfg = _abc_study(tmp_path, _ABC_CENTROID, [{"Y": 1.0}] * 7,
                            [ResponseVar("Y", "maximize")])
        _recommend_mixture([], {}, list("ABC"), cfg, "Y", "maximize")
        assert capsys.readouterr().out == (
            "  No Scheffé model could be fitted to these runs, so there is no "
            "predicted optimum.\n\n")


class TestMultiObjectiveMixtureEdges:
    def test_a_response_whose_model_cannot_rank_is_skipped_and_the_rest_used(
            self, tmp_path, capsys):
        """Y1 is measured only at the B vertex, so its (linear) model has A
        and C terms no run estimates and it is skipped; Y2 and Y3, measured
        everywhere, are still optimised together."""
        from doe.models import ResponseVar
        from doe.optimize import multi_objective
        ys = []
        for a, b, c in _ABC_CENTROID:
            y = {"Y2": a + 2 * b + 3 * c, "Y3": 3 * a + 2 * b + c}
            if b == 1:
                y["Y1"] = 5.0
            ys.append(y)
        matrix, cfg = _abc_study(tmp_path, _ABC_CENTROID, ys,
                                 [ResponseVar("Y1", "maximize"), ResponseVar("Y2", "maximize"),
                                  ResponseVar("Y3", "maximize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert out.startswith(
            "Warning: response 'Y1': A, C cannot be estimated from these runs, so its "
            "model cannot rank the blends; skipping.\n")
        assert "MULTI-OBJECTIVE OPTIMIZATION (mixture)" in out
        assert "Not enough responses" not in out

    def test_no_constraint_note_without_constraints(self, tmp_path, capsys):
        """Bounds no blend reaches make every desirability 0: D = 0 is
        reported, and with no constraint there is nothing to note."""
        from doe.models import ResponseVar
        from doe.optimize import multi_objective
        ys = [{"Y1": a + 2 * b + 3 * c, "Y2": 3 * a + 2 * b + c} for a, b, c in _ABC_CENTROID]
        matrix, cfg = _abc_study(tmp_path, _ABC_CENTROID, ys,
                                 [ResponseVar("Y1", "maximize", bounds=[100.0, 200.0]),
                                  ResponseVar("Y2", "maximize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Overall desirability: D = 0.0000\n" in out
        assert "Note:" not in out


# ---------------------------------------------------------------------------
# analysis.export_csv: every file it writes, row by row
# ---------------------------------------------------------------------------

def _full_report():
    """A report with every section export_csv writes, the values chosen so
    each prints as a short literal."""
    from doe.models import (
        AchievedPower, AchievedPowerEntry, AliasEntry, AliasStructure, AnalysisReport,
        AnovaRow, AnovaTable, CrossValidation, CrossValidationFold, EffectResult,
        InteractionEffect, LenthAnalysis, LenthEffect, ModelAdequacy, OrdinalTrendResult,
        ResponseAnalysis, SignalToNoise, SNEffect, SNSetting, StationaryPoint)
    alias = AliasStructure(
        "fractional_factorial", 3,
        main_effects=[AliasEntry("A"), AliasEntry("B", [("A*C", 1.0), ("C*D", 0.5)])],
        two_factor_interactions=[AliasEntry("A*B"), AliasEntry("A*C", [("B", 1.0)])])
    anova = AnovaTable(
        rows=[AnovaRow("A", 1, 8.0, 8.0, 32.0, 0.01), AnovaRow("B", 1, 2.0, 2.0)],
        error_row=AnovaRow("Error", 2, 0.5, 0.25),
        total_row=AnovaRow("Total", 4, 10.5, 2.625),
        lack_of_fit_row=AnovaRow("Lack of Fit", 1, 0.3, 0.3, 1.5, 0.4),
        pure_error_row=AnovaRow("Pure Error", 1, 0.2, 0.2),
        lenth=LenthAnalysis(0.75, 1.0, 3, margin_of_error=2.5, simultaneous_margin=None,
                            effects=[LenthEffect("A", 4.0, 5.0, 0.02, True, False),
                                     LenthEffect("B", 1.0)]),
        aliased_terms=["C"])
    first = ResponseAnalysis(
        "y/a b",
        effects=[EffectResult("A", 4.0, 0.5, 80.0, 3.0, 5.0),
                 EffectResult("T", 1.5, None, 20.0)],
        summary_stats={"A": {"0": {"n": 2, "mean": 1.0, "std": 0.5, "min": 0.5, "max": 1.5}}},
        interactions=[InteractionEffect("A", "B", 0.5, 2.0)],
        anova_table=anova,
        ordinal_trends=[OrdinalTrendResult("O", "y", 1.25, 3.0, None, None, -0.5, 0.25,
                                           2.0, 0.3, 0.6, 0.7)],
        model_adequacy=ModelAdequacy("linear", 8, 3, 0.9, 0.85, 0.8, 1.5,
                                     durbin_watson=2.1, max_leverage=0.6,
                                     leverage_threshold=0.75, high_leverage_run_ids=[3, 5],
                                     max_cooks_distance=0.4, cooks_threshold=0.5),
        stationary_point=StationaryPoint(
            "rising_ridge", {"A": 0.5}, {"A": "12"}, 7.5, [-1.0, 0.000123456789],
            [[1.0, 0.0], [0.0, 1.0]], ["A", "B"], False, ridge_direction={"B": 1.0}),
        achieved_power=AchievedPower(8, 4, 0.25, 0.5, 0.05, 1.0, 0.8, per_factor=[
            AchievedPowerEntry("A", 2, 0.9, 0.7, "Residual"),
            AchievedPowerEntry("B", 3, 0.1, float("inf"), "Whole-Plot Error")]),
        cross_validation=CrossValidation("linear", 2, 4, 0.5, 0.4, 0.75, folds=[
            CrossValidationFold(1, [1, 2], [1.0, 2.5], [1.5, 2.0]),
            CrossValidationFold(2, [3], [3.0], [3.0])], seed=11),
        signal_to_noise=SignalToNoise(
            "larger_the_better", "-10 log10 mean(1/y^2)",
            settings=[SNSetting([1, 4], {"A": "0"}, 2, 2.0, 0.5, 5.5),
                      SNSetting([2], {"A": "1"}, 1, 3.0, None, 9.5)],
            effects=[SNEffect("A", {"0": 5.5, "1": 9.5}, 4.0, 1, "1")]))
    pure = AnovaRow("Pure Error", 1, 0.25, 0.25)
    second = ResponseAnalysis("z", effects=[], summary_stats={},
                              anova_table=AnovaTable(
                                  rows=[AnovaRow("A", 1, 1.0, 1.0, 4.0, 0.2)],
                                  error_row=pure, pure_error_row=pure,
                                  total_row=None, error_method="replicates"),
                              signal_to_noise=SignalToNoise("nominal_the_best", "",
                                                            refusal="no replicates"))
    return AnalysisReport({"y/a b": first, "z": second}, alias_structure=alias)


class TestExportCsv:
    def _rows(self, path):
        import csv
        with open(path, newline="") as f:
            return list(csv.reader(f))

    def test_every_file_and_row(self, tmp_path):
        import os
        from doe.analysis import export_csv
        out = str(tmp_path / "csv")
        created = export_csv(_full_report(), out)
        names = ["alias_structure", "main_effects_y_a_b", "summary_stats_y_a_b",
                 "anova_y_a_b", "lenth_y_a_b", "interactions_y_a_b", "ordinal_trends_y_a_b",
                 "model_adequacy_y_a_b", "achieved_power_y_a_b", "cross_validation_y_a_b",
                 "sn_ratios_y_a_b", "sn_effects_y_a_b", "stationary_point_y_a_b",
                 "main_effects_z", "summary_stats_z", "anova_z"]
        assert created == [os.path.join(out, n + ".csv") for n in names]
        assert sorted(os.listdir(out)) == sorted(n + ".csv" for n in names)
        rows = {n: self._rows(os.path.join(out, n + ".csv")) for n in names}
        assert rows["alias_structure"] == [
            ["effect_kind", "effect", "aliased_with", "abs_correlation"],
            ["main", "A", "", ""],
            ["main", "B", "A*C", "1.000000"], ["main", "B", "C*D", "0.500000"],
            ["two_factor", "A*C", "B", "1.000000"]]
        assert rows["main_effects_y_a_b"] == [
            ["factor_name", "main_effect", "std_error", "pct_contribution", "ci_low", "ci_high"],
            ["A", "4.0", "0.5", "80.0", "3.0", "5.0"],
            ["T", "1.5", "", "20.0", "", ""]]
        assert rows["summary_stats_y_a_b"] == [
            ["factor", "level", "n", "mean", "std", "min", "max"],
            ["A", "0", "2", "1.0", "0.5", "0.5", "1.5"]]
        assert rows["anova_y_a_b"] == [
            ["source", "df", "ss", "ms", "f_value", "p_value"],
            ["A", "1", "8.0", "8.0", "32.0", "0.01"], ["B", "1", "2.0", "2.0", "", ""],
            ["Lack of Fit", "1", "0.3", "0.3", "1.5", "0.4"],
            ["Pure Error", "1", "0.2", "0.2", "", ""],
            ["Error", "2", "0.5", "0.25", "", ""], ["Total", "4", "10.5", "2.625", "", ""],
            ["C (aliased)", "", "", "", "", ""]]
        assert rows["lenth_y_a_b"] == [
            ["term", "effect", "t_ratio", "p_value", "active", "simultaneously_active"],
            ["__summary__", "", "", "", "", ""],
            ["pse", "0.75", "", "", "", ""], ["df", "1.0", "", "", "", ""],
            ["n_effects", "3", "", "", "", ""], ["margin_of_error", "2.5", "", "", "", ""],
            ["simultaneous_margin", "", "", "", "", ""],
            ["A", "4.0", "5.0", "0.02", "True", "False"],
            ["B", "1.0", "", "", "False", "False"]]
        assert rows["interactions_y_a_b"] == [
            ["factor_a", "factor_b", "interaction_effect", "pct_contribution"],
            ["A", "B", "0.5", "2.0"]]
        assert rows["ordinal_trends_y_a_b"] == [
            ["factor", "linear_coefficient", "linear_ss", "linear_f", "linear_p",
             "quadratic_coefficient", "quadratic_ss", "quadratic_f", "quadratic_p",
             "r_squared_linear", "r_squared_quadratic"],
            ["O", "1.25", "3.0", "", "", "-0.5", "0.25", "2.0", "0.3", "0.6", "0.7"]]
        assert rows["model_adequacy_y_a_b"] == [
            ["metric", "value"], ["model_type", "linear"], ["n_observations", "8"],
            ["n_parameters", "3"], ["r_squared", "0.9"], ["adj_r_squared", "0.85"],
            ["predicted_r_squared", "0.8"], ["press", "1.5"], ["shapiro_w", ""],
            ["shapiro_p", ""], ["durbin_watson", "2.1"], ["runorder_drift_slope", ""],
            ["runorder_drift_p", ""], ["max_leverage", "0.6"], ["leverage_threshold", "0.75"],
            ["high_leverage_run_ids", "3;5"], ["max_cooks_distance", "0.4"],
            ["cooks_threshold", "0.5"], ["high_influence_run_ids", ""]]
        assert rows["achieved_power_y_a_b"] == [
            ["scope", "factor", "n_levels", "power_at_delta", "mde_at_target", "error_term"],
            ["__summary__", "", "", "", "", ""],
            ["n_runs", "", "", "8", "", ""], ["df_error", "", "", "4", "", ""],
            ["sigma", "", "", "0.5", "", ""], ["residual_ms", "", "", "0.25", "", ""],
            ["alpha", "", "", "0.05", "", ""], ["delta", "", "", "1.0", "", ""],
            ["target_power", "", "", "0.8", "", ""],
            ["per_factor", "A", "2", "0.9", "0.7", "Residual"],
            ["per_factor", "B", "3", "0.1", "", "Whole-Plot Error"]]
        assert rows["cross_validation_y_a_b"] == [
            ["scope", "fold", "run_id", "predicted", "actual", "absolute_error"],
            ["__summary__", "", "", "", "", ""],
            ["model_type", "", "", "linear", "", ""], ["k", "", "", "2", "", ""],
            ["seed", "", "", "11", "", ""], ["n_observations", "", "", "4", "", ""],
            ["rmse_cv", "", "", "0.5", "", ""], ["mae_cv", "", "", "0.4", "", ""],
            ["r_squared_cv", "", "", "0.75", "", ""],
            ["fold", "1", "1", "1.0", "1.5", "0.5"], ["fold", "1", "2", "2.5", "2.0", "0.5"],
            ["fold", "2", "3", "3.0", "3.0", "0.0"]]
        assert rows["sn_ratios_y_a_b"] == [
            ["run_ids", "A", "n", "mean", "std", "sn_ratio_db"],
            ["1;4", "0", "2", "2.0", "0.5", "5.5"], ["2", "1", "1", "3.0", "", "9.5"]]
        assert rows["sn_effects_y_a_b"] == [
            ["sn_type", "factor", "level", "mean_sn_db", "delta", "rank", "best_level"],
            ["larger_the_better", "A", "0", "5.5", "4.0", "1", "1"],
            ["larger_the_better", "A", "1", "9.5", "4.0", "1", "1"]]
        assert rows["stationary_point_y_a_b"] == [
            ["metric", "value"], ["nature", "rising_ridge"], ["predicted_value", "7.5"],
            ["inside_design_region", "False"], ["eigenvalues", "-1;0.000123457"],
            ["coded[A]", "0.5"], ["natural[A]", "12"], ["coded[B]", "0.0"],
            ["natural[B]", ""], ["ridge_axis[B]", "1.0"]]
        assert rows["main_effects_z"] == [
            ["factor_name", "main_effect", "std_error", "pct_contribution", "ci_low", "ci_high"]]
        assert rows["summary_stats_z"] == [["factor", "level", "n", "mean", "std", "min", "max"]]
        # Error estimated from replicates is the pure-error row: not repeated.
        assert rows["anova_z"] == [["source", "df", "ss", "ms", "f_value", "p_value"],
                                   ["A", "1", "1.0", "1.0", "4.0", "0.2"],
                                   ["Pure Error", "1", "0.25", "0.25", "", ""]]

    def test_no_row_ends_in_two_carriage_returns_where_text_mode_translates(
            self, tmp_path, monkeypatch):
        r"""csv ends every row with \r\n itself. On Windows a file opened in
        text mode without newline="" writes each \n as \r\n, so rows
        would end \r\r\n; this opens files that way and checks none do."""
        import builtins

        import doe.analysis
        from doe.analysis import export_csv
        real = builtins.open

        def windows_open(file, mode="r", *args, newline=None, **kwargs):
            if "b" not in mode and newline is None:
                newline = "\r\n"
            return real(file, mode, *args, newline=newline, **kwargs)
        monkeypatch.setattr(doe.analysis, "open", windows_open, raising=False)
        created = export_csv(_full_report(), str(tmp_path))
        assert len(created) == 16
        for path in created:
            with real(path, "rb") as f:
                data = f.read()
            assert data.endswith(b"\r\n") and b"\r\r\n" not in data, path

    def test_diagnostics_that_are_set_and_a_single_sn_setting(self, tmp_path):
        """Every optional adequacy diagnostic set but Durbin-Watson, an
        ordinal trend with only its linear test, and S/N ratios from one
        setting (its two factors name the columns)."""
        import os

        from doe.analysis import export_csv
        from doe.models import (
            AnalysisReport, ModelAdequacy, OrdinalTrendResult, ResponseAnalysis,
            SignalToNoise, SNSetting)
        analysis = ResponseAnalysis(
            "y", effects=[], summary_stats={},
            ordinal_trends=[OrdinalTrendResult("O", "y", 1.25, 3.0, 4.5, 0.0625,
                                               -0.5, 0.25, None, None, 0.6, 0.7)],
            model_adequacy=ModelAdequacy("quadratic", 9, 6, 0.95, 0.9, 0.75, 2.5,
                                         shapiro_w=0.96, shapiro_p=0.5,
                                         runorder_drift_slope=-0.125,
                                         runorder_drift_p=0.25,
                                         high_influence_run_ids=[2, 7]),
            signal_to_noise=SignalToNoise(
                "larger_the_better", "-10 log10 mean(1/y^2)",
                settings=[SNSetting([1, 2], {"A": "0", "B": "x"}, 2, 2.0, 0.5, 5.5)]))
        export_csv(AnalysisReport({"y": analysis}), str(tmp_path))

        def rows(name):
            return self._rows(os.path.join(tmp_path, name + ".csv"))
        assert rows("ordinal_trends_y")[1:] == [
            ["O", "1.25", "3.0", "4.5", "0.0625", "-0.5", "0.25", "", "", "0.6", "0.7"]]
        assert rows("model_adequacy_y") == [
            ["metric", "value"], ["model_type", "quadratic"], ["n_observations", "9"],
            ["n_parameters", "6"], ["r_squared", "0.95"], ["adj_r_squared", "0.9"],
            ["predicted_r_squared", "0.75"], ["press", "2.5"], ["shapiro_w", "0.96"],
            ["shapiro_p", "0.5"], ["durbin_watson", ""], ["runorder_drift_slope", "-0.125"],
            ["runorder_drift_p", "0.25"], ["max_leverage", "0.0"],
            ["leverage_threshold", "0.0"], ["high_leverage_run_ids", ""],
            ["max_cooks_distance", "0.0"], ["cooks_threshold", "0.0"],
            ["high_influence_run_ids", "2;7"]]
        assert rows("sn_ratios_y") == [
            ["run_ids", "A", "B", "n", "mean", "std", "sn_ratio_db"],
            ["1;2", "0", "x", "2", "2.0", "0.5", "5.5"]]


def test_fit_scheffe_notes_the_terms_it_cannot_estimate():
    """No run contains A: A, A*B and A*C are not estimable, and the note
    names all three."""
    from doe.mixture import fit_scheffe
    from doe.models import ExperimentRun
    blends = [(0, 1, 0), (0, 0, 1), (0, .5, .5), (0, .25, .75)] * 2
    runs = [ExperimentRun(i, 1, dict(zip("ABC", map(str, b)))) for i, b in enumerate(blends, 1)]
    model = fit_scheffe(runs, {r.run_id: 1.0 + i for i, r in enumerate(runs)}, list("ABC"))
    assert model.not_estimable == ["A", "A*B", "A*C"]
    assert model.notes[0] == (
        "A, A*B, A*C: not estimable, because the runs do not vary it on its own (a "
        "component no run contains, or a pair no run blends); the coefficient shown "
        "is not an estimate, and the model cannot predict blends that depend on it.")


class TestSplitPlotStrata:
    def _anova(self, cells, factors, names):
        """cells: (block, whole plot, settings, y) per run."""
        from doe.analysis import _compute_split_plot_anova
        from doe.models import ExperimentRun
        runs = [ExperimentRun(i, b, s, whole_plot_id=wp)
                for i, (b, wp, s, _) in enumerate(cells, start=1)]
        y = {i: v for i, (*_, v) in enumerate(cells, start=1)}
        return _compute_split_plot_anova(runs, y, names, factors)

    def test_one_degree_of_freedom_of_subplot_error(self):
        """A 2^3 factorial in W (whole plot, one per level), S and T, with
        y = 10 + 3W + 2S + T + 0.5WS + WST in +-1 coding, plus U held at one
        level. Each two-level term's SS is 8 b^2: W 72, S 32, T 8, W*S 2,
        W*T and S*T 0; W*S*T (8) is the subplot error, on 1 df. F(S) =
        32/8 = 4, F(T) = 1, F(W*S) = 0.25; W has no whole-plot error df, so
        no F. U and its interactions have no df and an MS of 0."""
        import itertools
        from scipy.stats import f as f_dist
        factors = [Factor("W", ["-1", "1"], role="whole_plot"), Factor("S", ["-1", "1"]),
                   Factor("T", ["-1", "1"]), Factor("U", ["5", "6"])]
        cells = []
        for w, s, t in itertools.product((-1, 1), repeat=3):
            y = 10 + 3 * w + 2 * s + t + .5 * w * s + w * s * t
            cells.append((1, 1 if w < 0 else 2, {"W": str(w), "S": str(s), "T": str(t),
                                                 "U": "5"}, y))
        table = self._anova(cells, factors, ["W", "S", "T", "U"])
        rows = {r.source: r for r in table.rows}
        assert (rows["W (whole-plot)"].ss, rows["W (whole-plot)"].f_value) == (
            pytest.approx(72.0), None)
        assert rows["Whole-Plot Error"].df == 0
        for name, ss in [("S", 32.0), ("T", 8.0), ("W*S", 2.0), ("W*T", 0.0), ("S*T", 0.0)]:
            assert (rows[name].df, rows[name].ss) == (1, pytest.approx(ss, abs=1e-9))
            assert rows[name].f_value == pytest.approx(ss / 8, abs=1e-9)
            assert rows[name].p_value == pytest.approx(f_dist.sf(ss / 8, 1, 1))
        for name in ("U", "W*U", "S*U", "T*U"):
            assert (rows[name].df, rows[name].ms) == (0, 0.0)
        assert (table.error_row.df, table.error_row.ss, table.error_row.ms) == (
            1, pytest.approx(8.0), pytest.approx(8.0))
        assert (table.total_row.df, table.total_row.ss) == (7, pytest.approx(122.0))

    def test_three_blocks(self):
        """Three blocks, each a whole plot at W = 9 and at W = 10, split
        over S. y = 10 + (block - 2) + W term + S term: the block means are
        9, 10 and 11, so SS(Block) = 4 (1 + 0 + 1) = 8 on 2 df, MS 4."""
        factors = [Factor("W", ["9", "10"], role="whole_plot"), Factor("S", ["1", "2"])]
        cells = []
        for block in (1, 2, 3):
            for wp, w in ((1, "9"), (2, "10")):
                for s in ("1", "2"):
                    y = 10 + (block - 2) + (2 if w == "10" else 0) + (1 if s == "2" else 0)
                    cells.append((block, wp, {"W": w, "S": s}, y))
        rows = {r.source: r for r in self._anova(cells, factors, ["W", "S"]).rows}
        assert (rows["Block"].df, rows["Block"].ss, rows["Block"].ms) == (
            2, pytest.approx(8.0), pytest.approx(4.0))
        assert rows["Block"].f_value is None

    @pytest.mark.parametrize("n, ms", [(1, 0.0), (2, 2.0)])
    def test_total_mean_square_of_one_and_two_runs(self, n, ms):
        """y = 3 and 5: the total SS is 2 on 1 df; one run has no df and MS 0."""
        factors = [Factor("W", ["9", "10"], role="whole_plot"), Factor("S", ["1", "2"])]
        cells = [(1, 1, {"W": "9", "S": "1"}, 3.0), (1, 2, {"W": "10", "S": "1"}, 5.0)][:n]
        total = self._anova(cells, factors, ["W", "S"]).total_row
        assert (total.df, total.ms) == (n - 1, ms)


    def test_a_large_common_offset_changes_no_sum_of_squares(self):
        """Two replicates of a 2^3 in W (whole plot), S and T, one run
        missing so no column is balanced: adding 1e9 to every response
        moves no row's SS, because the fit works on deviations from the
        mean."""
        import itertools
        factors = [Factor("W", ["-1", "1"], role="whole_plot"), Factor("S", ["-1", "1"]),
                   Factor("T", ["-1", "1"])]

        def table(offset):
            cells = []
            for rep in (1, 2):
                for w, s, t in itertools.product((-1, 1), repeat=3):
                    if (rep, w, s, t) == (2, 1, 1, 1):
                        continue
                    y = offset + 10 + 3 * w + 2 * s + t + .5 * w * s + w * s * t
                    cells.append((1, (1 if w < 0 else 2) + 2 * (rep - 1),
                                  {"W": str(w), "S": str(s), "T": str(t)},
                                  y + (.25 * t if rep == 2 else 0)))
            tab = self._anova(cells, factors, ["W", "S", "T"])
            return [(r.source, r.df, r.ss) for r in tab.rows + [tab.error_row]]
        base, shifted = table(0.0), table(1e9)
        assert [r[:2] for r in shifted] == [r[:2] for r in base]
        assert [r[2] for r in shifted] == pytest.approx([r[2] for r in base], rel=1e-9)

# model_guided on a 3 x 3 grid in 0..10 (coded x = (A - 5) / 5, z likewise)
# with y = 10 + 2x - z - 3x^2 - 2z^2 + xz.  Its peak solves 2 - 6x + z = 0
# and -1 - 4z + x = 0: x = 7/23, z = -4/23, so A = 150/23, B = 95/23.  Its
# lowest point is the corner x = -1, z = 1 (y = 1): A = 0, B = 10.
_MG_FACTORS = [Factor("A", ["0", "10"], "continuous", dtype="float"),
               Factor("B", ["0", "10"], "continuous", dtype="float")]
_MG_GRID = [(a, b) for a in (0, 5, 10) for b in (0, 5, 10)]


def _mg_study(points=_MG_GRID, direction="maximize", constraints=(), fixed=None):
    from doe.models import DesignMatrix, DOEConfig, ExperimentRun, ResponseVar
    cfg = DOEConfig(factors=_MG_FACTORS, fixed_factors=dict(fixed or {}),
                    responses=[ResponseVar("y", direction)], block_count=1,
                    test_script="t.sh", operation="full_factorial",
                    processed_directory="", out_directory=".",
                    constraints=list(constraints))
    runs = [ExperimentRun(i, 1, {"A": str(a), "B": str(b)})
            for i, (a, b) in enumerate(points, 1)]
    ys = {}
    for run, (a, b) in zip(runs, points):
        x, z = (a - 5) / 5, (b - 5) / 5
        ys[run.run_id] = 10 + 2 * x - z - 3 * x * x - 2 * z * z + x * z
    return runs, ys, cfg, DesignMatrix(runs, ["A", "B"], "full_factorial")


def _mg_variance_picks(n, seed):
    """The quadratic model's highest-variance candidates, worked out apart
    from adaptive.py: max(200, 50n) uniform draws in the coded square,
    ranked by f(x)'(X'X)^-1 f(x) with f = (1, x, z, xz, x^2, z^2) over the
    grid, taken greedily more than 0.4 apart, as (A, B)."""
    import numpy as np

    def f(x, z):
        return [1, x, z, x * z, x * x, z * z]
    grid = np.array([f((a - 5) / 5, (b - 5) / 5) for a, b in _MG_GRID])
    inv = np.linalg.inv(grid.T @ grid)
    cands = np.random.default_rng(seed).uniform(-1, 1, size=(max(200, 50 * n), 2))
    lev = [np.array(f(*c)) @ inv @ np.array(f(*c)) for c in cands]
    chosen: list[int] = []
    for i in np.argsort(lev)[::-1]:
        if all(np.hypot(*(cands[i] - cands[j])) > 0.4 for j in chosen):
            chosen.append(int(i))
            if len(chosen) == n:
                break
    assert len(chosen) == n
    return [(5 + 5 * cands[i][0], 5 + 5 * cands[i][1]) for i in chosen]


def _points(runs):
    """Every run's A and B, flattened (A1, B1, A2, B2, ...) for pytest.approx."""
    return [float(r.factor_values[f]) for r in runs for f in ("A", "B")]


class TestModelGuidedStrategy:
    @pytest.mark.parametrize("n, model_type", [(6, "linear"), (7, "quadratic")])
    def test_quadratic_needs_one_run_more_than_its_six_terms(self, monkeypatch, n,
                                                             model_type):
        """Two factors: a quadratic has 1 + 2*2 + 1 = 6 terms, so it is fitted
        from 7 runs; 6 runs get a linear model."""
        import numpy as np

        import doe.rsm
        from doe.adaptive import _model_guided_strategy
        real, seen = doe.rsm.fit_rsm, []

        def spy(*args, **kwargs):
            seen.append(kwargs["model_type"])
            return real(*args, **kwargs)
        monkeypatch.setattr(doe.rsm, "fit_rsm", spy)
        runs, ys, cfg, matrix = _mg_study(_MG_GRID[:n])
        _model_guided_strategy(runs, ys, cfg.responses[0], cfg, matrix, 2,
                               np.random.default_rng(0), n)
        assert seen == [model_type]

    @pytest.mark.parametrize("direction, constraints, fixed, optimum, batch", [
        ("maximize", (), None, (150 / 23, 95 / 23), 10),
        ("minimize", (), None, (0, 10), 4),
        # T is fixed at 6, so A + T <= 8 is A <= 2: on x = -0.6 the surface
        # is highest where -1.6 - 4z = 0, z = -0.4, B = 3.
        ("maximize", ["A + T <= 8"], {"T": "6"}, (2, 3), 4),
    ])
    def test_the_optimum_then_the_highest_variance_runs(self, direction, constraints,
                                                        fixed, optimum, batch):
        """The batch is the model's optimum (run 10, block 1), then the
        highest-variance candidates (runs 11 on)."""
        import numpy as np

        from doe.adaptive import _model_guided_strategy
        runs, ys, cfg, matrix = _mg_study(direction=direction, constraints=constraints,
                                          fixed=fixed)
        out = _model_guided_strategy(runs, ys, cfg.responses[0], cfg, matrix, batch,
                                     np.random.default_rng(1), 9)
        assert [(r.run_id, r.block_id) for r in out] == [(9 + i, 1) for i in range(1, batch + 1)]
        got = _points(out)
        assert got[:2] == pytest.approx(optimum, abs=0.01)
        picks = [v for point in _mg_variance_picks(batch - 1, 1) for v in point]
        assert got[2:] == pytest.approx(picks, rel=1e-5, abs=1e-5)

    def test_without_the_variance_step_explore_fills_the_batch(self, monkeypatch, capsys):
        """X'X cannot be inverted: the optimum is run 10, and explore draws
        the other 7 from run 11 on."""
        import numpy as np

        import doe.adaptive
        from doe.adaptive import _explore_strategy, _model_guided_strategy

        def fail(_m):
            raise np.linalg.LinAlgError("singular")
        monkeypatch.setattr(doe.adaptive, "_safe_pinv", fail)
        runs, ys, cfg, matrix = _mg_study()
        out = _model_guided_strategy(runs, ys, cfg.responses[0], cfg, matrix, 8,
                                     np.random.default_rng(3), 9)
        assert capsys.readouterr().out == (
            "Note: model_guided found 1 of 8 run(s) from its model; "
            "the rest come from the explore strategy.\n")
        explore = _explore_strategy(runs, cfg, matrix, 7, np.random.default_rng(3), 10)
        assert [r.run_id for r in out] == list(range(10, 18))
        assert _points(out[:1]) == pytest.approx([150 / 23, 95 / 23], abs=0.01)
        assert [r.factor_values for r in out[1:]] == [r.factor_values for r in explore]

    def test_with_nothing_from_the_model_explore_starts_after_the_last_run(
            self, monkeypatch, capsys):
        """No optimum and no variance step: the whole batch is explore's,
        numbered from run 10."""
        import numpy as np

        import doe.adaptive
        import doe.rsm
        from doe.adaptive import _explore_strategy, _model_guided_strategy

        def fail(*_a, **_k):
            raise np.linalg.LinAlgError("singular")
        monkeypatch.setattr(doe.adaptive, "_safe_pinv", fail)
        monkeypatch.setattr(doe.rsm, "optimize_surface", fail)
        runs, ys, cfg, matrix = _mg_study()
        out = _model_guided_strategy(runs, ys, cfg.responses[0], cfg, matrix, 3,
                                     np.random.default_rng(3), 9)
        assert capsys.readouterr().out == (
            "Note: model_guided found 0 of 3 run(s) from its model; "
            "the rest come from the explore strategy.\n")
        explore = _explore_strategy(runs, cfg, matrix, 3, np.random.default_rng(3), 9)
        assert [(r.run_id, r.factor_values) for r in out] == \
            [(r.run_id, r.factor_values) for r in explore]
        assert [r.run_id for r in out] == [10, 11, 12]


def test_a_continuous_factor_with_three_text_levels_is_fitted_by_level():
    """Levels low, mid, high that are not numbers get an indicator column
    each, so the effect is the spread of the level means 1, 4, 2: 3. One
    column of level indices 0, 1, 2 would give twice the slope 0.5: 1."""
    from doe.adaptive import _fitted_effects
    from doe.models import ExperimentRun
    factor = Factor("A", ["low", "mid", "high"], type="continuous")
    runs = [ExperimentRun(i, 1, {"A": v})
            for i, v in enumerate(["low", "low", "mid", "mid", "high", "high"], 1)]
    ys = {1: 1.0, 2: 1.0, 3: 4.0, 4: 4.0, 5: 2.0, 6: 2.0}
    (effect,) = _fitted_effects(runs, ys, ["A"], [factor])
    assert effect.effect == pytest.approx(3.0)


def test_explore_replaces_an_infeasible_farthest_point_with_the_farthest_feasible():
    """Corners and centre of 0..10 x 0..10 are taken and A + B <= 8: each
    new run is, of 100 uniform candidates, the farthest from the points so
    far that satisfies the constraint (worked out here apart from
    adaptive.py), and the farthest of all breaks it for at least one run."""
    import numpy as np

    from doe.adaptive import _explore_strategy
    from doe.models import DesignMatrix, DOEConfig, ExperimentRun, ResponseVar
    factors = [Factor("A", ["0", "10"], "continuous", dtype="float"),
               Factor("B", ["0", "10"], "continuous", dtype="float")]
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar("y", "maximize")],
                    block_count=1, test_script="t.sh", operation="full_factorial",
                    processed_directory="", out_directory=".", constraints=["A + B <= 8"])
    pts = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 5)]
    runs = [ExperimentRun(i, 1, {"A": str(a), "B": str(b)}) for i, (a, b) in enumerate(pts, 1)]
    matrix = DesignMatrix(runs, ["A", "B"], "full_factorial")

    def feasible(values):
        return float(values["A"]) + float(values["B"]) <= 8
    out = _explore_strategy(runs, cfg, matrix, 3, np.random.default_rng(0), 5, feasible)

    rng = np.random.default_rng(0)
    known = [np.array(p) / 10 for p in pts]
    expected, redrawn = [], 0
    for _ in range(3):
        cands = rng.uniform(0, 1, size=(100, 2))
        dist = np.array([min(np.linalg.norm(c - k) for k in known) for c in cands])
        order = np.argsort(-dist)
        pick = next(i for i in order if 10 * cands[i].sum() <= 8)
        redrawn += pick != order[0]
        known.append(cands[pick])
        expected.append(10 * cands[pick])
    assert redrawn >= 1
    assert [(r.run_id, r.block_id) for r in out] == [(6, 1), (7, 1), (8, 1)]
    got = [float(r.factor_values[f]) for r in out for f in ("A", "B")]
    assert got == pytest.approx([v for p in expected for v in p], rel=1e-5, abs=1e-5)


def test_each_replacement_round_asks_for_twice_as_many_up_to_the_cap():
    """Nothing proposed is feasible: a batch of 1 asks for 1 * 2^round runs
    in rounds 1..8, at most 64 (the batch times _MAX_REPLACEMENT_FACTOR),
    each round with the seed plus its round."""
    from doe.adaptive import _feasible_batch
    from doe.models import ExperimentRun
    asked = []

    def propose(n, max_run_id, seed):
        asked.append((n, max_run_id, seed))
        return [ExperimentRun(0, 1, {"x": "bad"}) for _ in range(n)]
    kept, dropped = _feasible_batch(propose, [ExperimentRun(0, 1, {"x": "bad"})],
                                    lambda v: v["x"] != "bad", 1, 7, 100)
    assert (kept, dropped) == ([], 1)
    assert asked == [(2, 7, 101), (4, 7, 102), (8, 7, 103), (16, 7, 104),
                     (32, 7, 105), (64, 7, 106), (64, 7, 107), (64, 7, 108)]


def test_a_plackett_burman_design_is_partially_aliased_at_one_third():
    """12 runs, first four columns: each main effect and each two-factor
    interaction correlates with others at |r| = 4/12 = 1/3, never fully."""
    import pyDOE3

    from doe.design import _resolution_diagnostics
    me_2fi, twofi = _resolution_diagnostics(pyDOE3.pbdesign(11)[:, :4])
    assert (me_2fi, twofi) == (pytest.approx(1 / 3), pytest.approx(1 / 3))


class TestCentrePoints:
    def test_every_factor_gets_its_centre_setting(self):
        """Two numeric factors are centred (A 0..10 at 5, B 2..4 at 3); a
        categorical factor with numeric levels has no middle and a factor
        with text levels has no range: both stay at their first level. One
        centre run in each of two blocks, numbered after the last run."""
        from doe.design import _add_center_point_replicates
        from doe.models import ExperimentRun
        factors = [Factor("A", ["0", "10"], "continuous"), Factor("B", ["2", "4"], "continuous"),
                   Factor("C", ["1", "2", "3"], "categorical"),
                   Factor("D", ["low", "high"], "continuous")]
        first = ExperimentRun(4, 1, {"A": "0", "B": "2", "C": "1", "D": "low"})
        out = _add_center_point_replicates([first], factors, 1, 2, "full_factorial")
        centre = {"A": "5", "B": "3", "C": "1", "D": "low"}
        assert [(r.run_id, r.block_id, r.factor_values) for r in out] == [
            (4, 1, first.factor_values), (5, 1, centre), (6, 2, centre)]

    def test_no_centre_run_without_a_numeric_range(self):
        """A categorical factor and one with text levels: a centre run would
        repeat a corner, so none is added."""
        from doe.design import _add_center_point_replicates
        from doe.models import ExperimentRun
        factors = [Factor("C", ["1", "2"], "categorical"),
                   Factor("D", ["low", "high"], "continuous")]
        runs = [ExperimentRun(1, 1, {"C": "1", "D": "low"})]
        assert _add_center_point_replicates(runs, factors, 2, 1, "full_factorial") == runs

    @pytest.mark.parametrize("levels, numeric", [
        (["7"], False), (["low", "high"], False), (["1", "x"], False), (["1", "2.5"], True)])
    def test_numeric_levels_means_two_or_more_numbers(self, levels, numeric):
        from doe.design import _numeric_levels
        assert _numeric_levels(Factor("A", levels, "continuous")) is numeric


class TestConstrainedAliasLines:
    def _fraction(self, keep):
        """The 2^(4-1) fraction D = ABC, with only the runs *keep* accepts."""
        import itertools

        from doe.models import DesignMatrix, ExperimentRun
        runs = [ExperimentRun(i, 1, {"A": str(a), "B": str(b), "C": str(c), "D": str(a * b * c)})
                for i, (a, b, c) in enumerate(itertools.product((-1, 1), repeat=3), 1)]
        return DesignMatrix([r for r in runs if keep(r.factor_values)], list("ABCD"),
                            "fractional_factorial")

    def test_partial_aliases_are_listed_with_their_correlations(self):
        """The two runs at A = B = +1 removed: over the six left, A . B =
        (2 - 2 - 2) / 6, so A and B correlate at 1/3."""
        from doe.design import _constrained_alias_lines
        lines = _constrained_alias_lines(
            self._fraction(lambda v: not (v["A"] == "1" and v["B"] == "1")), 2)
        assert lines[0] == ("Constraints removed 2 of 8 runs, so this is no longer a "
                            "regular fraction; for the 6 runs left:")
        assert "A ~ B (0.33), A*B (0.33), C*D (0.33)" in lines
        assert "A*B ~ C*D (1.00), A (0.33), B (0.33)" in lines

    def test_a_factor_left_at_one_level_has_no_alias_structure(self):
        from doe.design import _constrained_alias_lines
        assert _constrained_alias_lines(self._fraction(lambda v: v["A"] == "-1"), 4) == [
            "Constraints removed 4 of 8 runs, so this is no longer a regular fraction; "
            "for the 4 runs left:",
            "(no alias structure: some factor is not at exactly two levels in them)"]


def _design_cfg(factors, operation):
    from doe.models import DOEConfig, ResponseVar
    return DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar("y", "maximize")],
                     block_count=1, test_script="t.sh", operation=operation,
                     processed_directory="", out_directory=".")


def test_a_definitive_screening_categorical_factor_takes_its_named_levels():
    """Three continuous factors and a categorical one with text levels:
    2 * 4 + 1 runs, plus one for the categorical (the centre run is split
    in two). The categorical column is balanced, 5 runs at each level; the
    last two runs are the centre of the continuous factors with the
    categorical at its second level, then its first."""
    from doe.design import _definitive_screening
    factors = [Factor(n, ["0", "10"], "continuous") for n in "ABC"]
    factors.append(Factor("D", ["red", "blue"], "categorical"))
    runs = _definitive_screening(_design_cfg(factors, "definitive_screening"))
    assert len(runs) == 10
    colours = [r.factor_values["D"] for r in runs]
    assert (colours.count("red"), colours.count("blue")) == (5, 5)
    assert [r.factor_values for r in runs[-2:]] == [
        {"A": "5", "B": "5", "C": "5", "D": "blue"}, {"A": "5", "B": "5", "C": "5", "D": "red"}]


def test_a_five_component_simplex_centroid():
    """q = 5: 5 vertices, 10 edge midpoints, 10 face centroids, 5 centroids
    of four components and the overall centroid, 31 runs, every one a
    blend (its shares add up to 1); the four-component centroids leave one
    component out."""
    from doe.design import _mixture_simplex_centroid
    factors = [Factor(n, ["0", "1"], "continuous") for n in "ABCDE"]
    runs = _mixture_simplex_centroid(_design_cfg(factors, "mixture_simplex_centroid"))
    shares = [[float(r.factor_values[n]) for n in "ABCDE"] for r in runs]
    assert len(shares) == 31
    assert [sum(s) for s in shares] == pytest.approx([1.0] * 31, abs=1e-4)
    assert sorted(shares[25:30], reverse=True) == [
        [.25, .25, .25, .25, 0], [.25, .25, .25, 0, .25], [.25, .25, 0, .25, .25],
        [.25, 0, .25, .25, .25], [0, .25, .25, .25, .25]]
    assert shares[30] == [.2] * 5


def _ei_gp():
    """A GP on six points of the coded square, y = 2 + 0.2 x1 - 0.3 x2^2:
    a small response (expected improvements below 1) whose mean is not 0."""
    import numpy as np

    from doe.bo import fit_gp
    X = np.array([[-1, -1], [1, -1], [-1, 1], [1, 1], [0, 0], [.5, -.5]], dtype=float)
    y = 2 + .2 * X[:, 0] - .3 * X[:, 1] ** 2
    return fit_gp(X, y, seed=5)


def _uniform(n, rng):
    return rng.uniform(-1, 1, size=(n, 2))


def _ei_replica(gp, batch, sample, direction, n, seed):
    """Expected improvement batch, worked out here from doe.bo: each pick
    the candidate of highest EI, damped by 1 - exp(-d^2 / 0.04) near the
    picks so far (the most uncertain candidate when no EI is positive),
    then added to the GP at the best value so far."""
    import numpy as np

    from doe.bo import expected_improvement, fit_gp, predict
    rng = np.random.default_rng(seed)
    best_norm = float((np.min if direction == "minimize" else np.max)(gp.y_train))
    best = best_norm * gp.y_std + gp.y_mean
    current, chosen = gp, []
    for _ in range(batch):
        cands = sample(n, rng)
        ei = expected_improvement(current, cands, best, direction=direction)
        for c in chosen:
            ei = ei * (1 - np.exp(-np.sum((cands - c) ** 2, axis=1) / 0.04))
        idx = (int(np.argmax(ei)) if np.any(ei > 0)
               else int(np.argmax(predict(current, cands)[1])))
        chosen.append(cands[idx])
        y = np.append(current.y_train, best_norm) * current.y_std + current.y_mean
        current = fit_gp(np.vstack([current.X_train, cands[idx]]), y, seed=seed)
    return np.array(chosen)


class TestProposeEIBatch:
    @pytest.mark.parametrize("direction", ["maximize", "minimize"])
    def test_the_batch_matches_the_replica(self, direction):
        import numpy as np

        from doe.adaptive import _propose_ei_batch
        gp = _ei_gp()
        got = _propose_ei_batch(gp, 3, _uniform, direction, 300, 7)
        np.testing.assert_allclose(got, _ei_replica(gp, 3, _uniform, direction, 300, 7))

    def test_with_no_expected_improvement_the_most_uncertain_candidate_is_taken(
            self, monkeypatch):
        import numpy as np

        import doe.bo
        from doe.adaptive import _propose_ei_batch
        gp = _ei_gp()
        monkeypatch.setattr(doe.bo, "expected_improvement",
                            lambda g, x, best, direction="maximize": np.zeros(len(x)))
        got = _propose_ei_batch(gp, 2, _uniform, "maximize", 300, 3)
        np.testing.assert_allclose(got, _ei_replica(gp, 2, _uniform, "maximize", 300, 3))
        rng = np.random.default_rng(3)
        first = _uniform(300, rng)
        assert int(np.argmax(doe.bo.predict(gp, first)[1])) != 0

    def test_two_thousand_candidates_a_pick_by_default(self):
        """Through _propose_ei_batch and through the encoder's propose_with_gp."""
        from doe.adaptive import _build_factor_encoder, _propose_ei_batch
        asked = []

        def sample(n, rng):
            asked.append(n)
            return _uniform(n, rng)
        _propose_ei_batch(_ei_gp(), 2, sample)
        encoder = _build_factor_encoder(["A", "B"], [Factor("A", ["0", "10"], "continuous"),
                                                     Factor("B", ["0", "10"], "continuous")])
        encoder.sample_candidate_set = sample
        encoder.propose_with_gp(_ei_gp(), 1)
        assert asked == [2000, 2000, 2000]

    def test_the_encoder_passes_its_direction_on(self):
        import numpy as np

        from doe.adaptive import _build_factor_encoder
        encoder = _build_factor_encoder(["A", "B"], [Factor("A", ["0", "10"], "continuous"),
                                                     Factor("B", ["0", "10"], "continuous")])
        encoder.sample_candidate_set = _uniform
        got = encoder.propose_with_gp(_ei_gp(), 2, direction="minimize", n_candidates=300,
                                      seed=9)
        np.testing.assert_allclose(got, _ei_replica(_ei_gp(), 2, _uniform, "minimize", 300, 9))


class TestPlanNextBatchRouting:
    """plan_next_batch on corners and centre of 0..10 x 0..10, with
    y = 1 + 0.2A + 0.1B + 0.01AB and z = 5 - 0.1A + 0.3B in the results."""
    _POINTS = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 5)]

    def _study(self, out, constraints=(), out_directory=None, result=None, dtype="int"):
        import os

        from doe.models import DesignMatrix, DOEConfig, ExperimentRun, ResponseVar
        os.makedirs(out, exist_ok=True)
        factors = [Factor(n, ["0", "10"], "continuous", dtype=dtype) for n in "AB"]
        cfg = DOEConfig(factors=factors, fixed_factors={},
                        responses=[ResponseVar("y", "maximize"), ResponseVar("z", "minimize")],
                        block_count=1, test_script="t.sh", operation="full_factorial",
                        processed_directory="",
                        out_directory=str(out) if out_directory is None else out_directory,
                        constraints=list(constraints))
        runs = [ExperimentRun(i, 1, {"A": str(a), "B": str(b)})
                for i, (a, b) in enumerate(self._POINTS, 1)]
        for run, (a, b) in zip(runs, self._POINTS):
            values = result or {"y": 1 + .2 * a + .1 * b + .01 * a * b, "z": 5 - .1 * a + .3 * b}
            with open(os.path.join(out, f"run_{run.run_id}.json"), "w") as f:
                json.dump(values, f)
        return DesignMatrix(runs, ["A", "B"], "full_factorial"), cfg

    def test_results_are_read_from_a_results_folder_by_default(self, tmp_path, monkeypatch):
        """No results_dir and no out_directory: ./results, where the state
        file goes too."""
        from doe.adaptive import AdaptiveConfig, plan_next_batch
        monkeypatch.chdir(tmp_path)
        matrix, cfg = self._study(tmp_path / "results", out_directory="")
        new, _ = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="refine", batch_size=2),
                                 seed=1)
        assert len(new.runs) == 2
        assert (tmp_path / "results" / "adaptive_state.json").exists()

    def test_a_design_with_no_runs_says_to_run_the_experiment(self, tmp_path):
        """A design with no runs at all has no results to load."""
        from doe.adaptive import AdaptiveConfig, plan_next_batch
        from doe.models import DesignMatrix
        _matrix, cfg = self._study(tmp_path)
        with pytest.raises(FileNotFoundError) as err:
            plan_next_batch(DesignMatrix([], ["A", "B"], "full_factorial"), cfg,
                            AdaptiveConfig(strategy="refine"))
        assert str(err.value) == (f"No result files found in '{tmp_path}'. "
                                  "Run the initial experiment first.")

    def test_runs_with_no_results_say_to_run_the_experiment(self, tmp_path, capsys):
        """Runs and no result file: next-batch's own message, with no
        "Partial mode" line and no word of a partial analysis (DOE-035;
        _load_all_results used to raise first, so this message was never
        seen)."""
        import os

        from doe.adaptive import AdaptiveConfig, plan_next_batch
        results = tmp_path / "results"
        matrix, cfg = self._study(results)
        for run in matrix.runs:
            os.remove(results / f"run_{run.run_id}.json")
        with pytest.raises(FileNotFoundError) as err:
            plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="refine"))
        assert str(err.value) == (f"No result files found in '{results}'. "
                                  "Run the initial experiment first.")
        assert capsys.readouterr().out == ""

    def test_a_value_that_is_not_a_number_names_its_file(self, tmp_path):
        import os

        from doe.adaptive import AdaptiveConfig, plan_next_batch
        matrix, cfg = self._study(tmp_path, result={"y": "abc"})
        with pytest.raises(ValueError) as err:
            plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="refine"))
        path = os.path.join(str(tmp_path), "run_1.json")
        assert str(err.value) == (f"Invalid value for response 'y' in '{path}': 'abc'. "
                                  "Expected a finite number. Edit the file or re-record the run.")

    @pytest.mark.parametrize("strategy", ["explore", "multi_objective"])
    def test_each_strategy_proposes_its_own_runs(self, tmp_path, strategy):
        """The batch is what the strategy itself proposes from the five
        runs, numbered from 6, with the planner's seed."""
        import numpy as np

        from doe.adaptive import (
            AdaptiveConfig, _explore_strategy, _multi_objective_strategy, plan_next_batch)
        matrix, cfg = self._study(tmp_path)
        new, _ = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy=strategy, batch_size=3),
                                 seed=4)
        if strategy == "explore":
            own = _explore_strategy(matrix.runs, cfg, matrix, 3, np.random.default_rng(4), 5)
        else:
            own = _multi_objective_strategy(matrix.runs, str(tmp_path), cfg, matrix, 3, 5, seed=4)
        assert [(r.run_id, r.factor_values) for r in new.runs] == \
            [(r.run_id, r.factor_values) for r in own]

    def test_refine_draws_feasible_runs_itself(self, tmp_path, capsys):
        """With A + B <= 8, refine redraws its broken runs: the planner drops
        none, and the batch is refine's own."""
        import numpy as np

        from doe.adaptive import AdaptiveConfig, _refine_strategy, plan_next_batch
        from doe.constraints import feasibility_check
        matrix, cfg = self._study(tmp_path, constraints=["A + B <= 8"])
        new, _ = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="refine", batch_size=4),
                                 seed=2)
        assert capsys.readouterr().err == ""
        own = _refine_strategy(matrix.runs, {i: 1 + .2 * a + .1 * b + .01 * a * b
                                             for i, (a, b) in enumerate(self._POINTS, 1)},
                               cfg, matrix, 4, np.random.default_rng(2), 5,
                               direction="maximize", feasible=feasibility_check(["A + B <= 8"]))
        assert [r.factor_values for r in new.runs] == [r.factor_values for r in own]

    def test_bayesian_replacements_are_seeded(self, tmp_path, capsys):
        """A <= 9 breaks bayesian's runs at A = 10; the replacements are
        drawn with the planner's seed (plus the round), so the same seed
        gives the same batch."""
        import os

        from doe.adaptive import AdaptiveConfig, plan_next_batch
        batches = []
        for _ in range(2):
            matrix, cfg = self._study(tmp_path, constraints=["A <= 9"], dtype="float")
            new, _ = plan_next_batch(matrix, cfg,
                                     AdaptiveConfig(strategy="bayesian", batch_size=2), seed=6)
            batches.append([r.factor_values for r in new.runs])
            os.remove(os.path.join(tmp_path, "adaptive_state.json"))
        assert "Constraints removed" in capsys.readouterr().err
        assert batches[0] == batches[1]


class TestPlanNextBatchMixture:
    def _study(self, tmp_path, constraints=()):
        from doe.models import ResponseVar
        from .test_mutation_optimize import _mixture_study
        ys = [{"y": 10 * a + 20 * b + 5 * c + 30 * a * b, "z": a + b}
              for a, b, c in _ABC_CENTROID]
        return _mixture_study(tmp_path, _ABC_CENTROID, ys,
                              [ResponseVar("y", "maximize"), ResponseVar("z", "minimize")],
                              constraints)

    def test_multi_objective_is_refused(self, tmp_path):
        from doe.adaptive import AdaptiveConfig, plan_next_batch
        matrix, cfg = self._study(tmp_path)
        with pytest.raises(ValueError) as err:
            plan_next_batch(matrix, cfg, AdaptiveConfig(strategy="multi_objective"))
        assert str(err.value) == (
            "the multi_objective strategy is not available for a mixture design: it "
            "searches the box of the components' ranges, where almost no point is a "
            "blend. Use refine, explore, balanced, model_guided or bayesian, which "
            "propose blends on the simplex")

    @pytest.mark.parametrize("strategy, constraints", [
        ("bayesian", ()), ("explore", ["C <= 0.2"])])
    def test_the_batch_is_the_mixture_strategys_own(self, tmp_path, capsys, strategy,
                                                    constraints):
        """The batch is _mixture_batch's, with the planner's seed and the
        constraints, so the planner drops nothing."""
        import numpy as np

        from doe.adaptive import AdaptiveConfig, _mixture_batch, plan_next_batch
        from doe.constraints import feasibility_check
        matrix, cfg = self._study(tmp_path, constraints)
        new, _ = plan_next_batch(matrix, cfg, AdaptiveConfig(strategy=strategy, batch_size=3),
                                 seed=8)
        assert "Constraints removed" not in capsys.readouterr().err
        ys = {i: 10 * a + 20 * b + 5 * c + 30 * a * b
              for i, (a, b, c) in enumerate(_ABC_CENTROID, 1)}
        own = _mixture_batch(strategy, matrix.runs, ys, cfg.responses[0], cfg, 3,
                             np.random.default_rng(8), 7,
                             feasibility_check(list(constraints)), 8)
        assert [r.factor_values for r in new.runs] == [r.factor_values for r in own]


class TestCurvatureNote:
    @pytest.mark.parametrize("df, note", [
        (0, "The runs estimate none of the squared terms x^2, y^2 (each factor is run "
            "at two levels only), so the surface's curvature is unknown; add centre and "
            "axial runs (doe augment) to estimate it"),
        (1, "The squared terms x^2, y^2 are not separately estimable (the runs give them "
            "1 degree of freedom between them, as centre points do), so the surface's "
            "curvature is known only in total and it has no located optimum; add axial "
            "runs (doe augment) to estimate each one"),
        (2, "The squared terms x^2, y^2 are not separately estimable (the runs give them "
            "2 degrees of freedom between them, as centre points do), so the surface's "
            "curvature is known only in total and it has no located optimum; add axial "
            "runs (doe augment) to estimate each one"),
    ])
    def test_the_note_for_each_curvature_df(self, df, note):
        model = RSMModel("gain", dict(_GAIN), 1.0, 1.0, {}, 0.0,
                         pooled_squares=["x^2", "y^2"], curvature_df=df)
        assert model.curvature_note() == note


def test_fracfact_alias_map_refuses_twenty_one_factors():
    """Like pyDOE3, at most 20 factors (2^21 combinations otherwise)."""
    import numpy as np

    from doe.aliasing import fracfact_alias_map
    design = np.ones((2, 21))
    design[1] = -1
    with pytest.raises(ValueError, match="Design too big, use 20 factors or less"):
        fracfact_alias_map(design)


@pytest.mark.parametrize("generator, operation, name", [
    ("_plackett_burman", "plackett_burman", "Plackett-Burman"),
    ("_latin_hypercube", "latin_hypercube", "Latin Hypercube"),
    ("_central_composite", "central_composite", "Central Composite"),
    ("_fractional_factorial", "fractional_factorial", "Fractional Factorial"),
    ("_box_behnken", "box_behnken", "Box-Behnken"),
    ("_taguchi", "taguchi", "Taguchi"),
])
def test_a_design_without_pydoe3_says_how_to_install_it(monkeypatch, generator, operation,
                                                         name):
    import sys

    import doe.design as design
    monkeypatch.setitem(sys.modules, "pyDOE3", None)
    factors = [Factor(n, ["-1", "1"], "continuous") for n in "ABCD"]
    with pytest.raises(ImportError) as err:
        getattr(design, generator)(_design_cfg(factors, operation))
    assert str(err.value) == (f"pyDOE3 is required for {name} designs. "
                              "Install it with: pip install pyDOE3")


def _mo_output(tmp_path, capsys, factors, points, results, responses, constraints=(),
               partial=False):
    """multi_objective's report for *points* with *results* (one dict per
    run, None for a run with no file)."""
    import os

    from doe.models import DesignMatrix, DOEConfig, ExperimentRun
    from doe.optimize import multi_objective
    names = [f.name for f in factors]
    runs = [ExperimentRun(i, 1, {n: str(v) for n, v in zip(names, p)})
            for i, p in enumerate(points, 1)]
    for i, result in enumerate(results, 1):
        if result is not None:
            with open(os.path.join(tmp_path, f"run_{i}.json"), "w") as f:
                json.dump(result, f)
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=responses, block_count=1,
                    test_script="t.sh", operation="full_factorial", processed_directory="",
                    out_directory=str(tmp_path), constraints=list(constraints))
    capsys.readouterr()
    multi_objective(DesignMatrix(runs, names, "full_factorial"), cfg, partial=partial)
    return capsys.readouterr().out


def _floats(names, unit=""):
    return [Factor(n, ["0", "10"], "continuous", dtype="float", unit=unit if n == "A" else "")
            for n in names]


_GRID3 = [(a, b) for a in (0, 5, 10) for b in (0, 5, 10)]


def _yz():
    from doe.models import ResponseVar
    return [ResponseVar("y", "maximize"), ResponseVar("z", "minimize")]


def _block(out, start, stop=""):
    """The lines of *out* from the one starting *start* to the next blank."""
    lines = out.splitlines()
    i = next(i for i, line in enumerate(lines) if line.startswith(start))
    j = next((k for k in range(i, len(lines)) if lines[k] == ""), len(lines))
    return lines[i:j]


class TestMultiObjectiveReport:
    """y = A + B is maximised and z = A minimised on 0..10 x 0..10 unless a
    test says otherwise. With no bounds given, each response's are its
    observed range widened by 5% at each end."""

    def test_only_runs_with_every_response_are_ranked(self, tmp_path, capsys):
        """Run 1 has only y, run 2 only z and run 9 no file. y spans 0..15
        (bounds -0.75..15.75) and z 0..10 (-0.5..10.5): run 3 (0, 10) has
        d_y = 10.75 / 16.5 and d_z = 10.5 / 11, so D = 0.7886; run 6
        (5, 10) 0.9545 and 0.5, D = 0.6908; run 5 (5, 5) 0.6515 and 0.5,
        D = 0.5708."""
        results = [{"y": a + b, "z": a} for a, b in _GRID3]
        results[0], results[1], results[8] = {"y": 0}, {"z": 0}, None
        out = _mo_output(tmp_path, capsys, _floats("AB"), _GRID3, results, _yz(), partial=True)
        assert _block(out, "Top 3 observed runs") == [
            "Top 3 observed runs by overall desirability:",
            "  1. Run #3 (D=0.7886): A=0, B=10",
            "  2. Run #6 (D=0.6908): A=5, B=10",
            "  3. Run #5 (D=0.5708): A=5, B=5"]

    def test_weights_that_add_up_to_one(self, tmp_path, capsys):
        """Weights 0.25 and 0.75, z = A + 2B: B only costs, so B = 0, and
        D(A) = exp(0.25 ln((A + 1) / 22) + 0.75 ln((31.5 - A) / 33)) peaks
        at A = 7.125; on the grid A = 7, D = 0.6211."""
        from doe.models import ResponseVar
        responses = [ResponseVar("y", "maximize", weight=.25),
                     ResponseVar("z", "minimize", weight=.75)]
        out = _mo_output(tmp_path, capsys, _floats("AB"), _GRID3,
                         [{"y": a + b, "z": a + 2 * b} for a, b in _GRID3], responses)
        assert "Overall desirability: D = 0.6211" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 7", "  B = 0", "  (from RSM model prediction)"]
        # Run 4 (5, 0): exp(0.25 ln(6 / 22) + 0.75 ln(26.5 / 33)) = 0.6130.
        assert _block(out, "Top 3 observed runs") == [
            "Top 3 observed runs by overall desirability:",
            "  1. Run #4 (D=0.6130): A=5, B=0",
            "  2. Run #7 (D=0.6098): A=10, B=0",
            "  3. Run #2 (D=0.5241): A=0, B=5"]

    def test_a_quadratic_is_tried_from_one_run_more_than_its_terms(self, tmp_path, capsys):
        """Two factors: six quadratic terms, so seven runs try the quadratic,
        which fits y = -(A - 5)^2 - (B - 5)^2 + AB / 10 exactly."""
        points = _GRID3[:7]
        out = _mo_output(tmp_path, capsys, _floats("AB"), points,
                         [{"y": -(a - 5) ** 2 - (b - 5) ** 2 + a * b / 10, "z": a + b}
                          for a, b in points], _yz())
        assert "  y: R² = 1.0000 (quadratic)" in out

    def test_no_run_with_every_response(self, tmp_path, capsys):
        results = [{"y": a + b} if i < 4 else {"z": a} for i, (a, b) in enumerate(_GRID3)]
        out = _mo_output(tmp_path, capsys, _floats("AB"), _GRID3, results, _yz())
        assert out == "No runs with complete data for all responses.\n"

    def test_no_feasible_run_but_a_feasible_grid_point(self, tmp_path, capsys):
        """1 <= A + B <= 4 rules out every run (sums 0, 5, 10, ...); on the
        grid the best is A = 0, B = 4: d_y = 5 / 22, d_z = 10.5 / 11,
        D = 0.4658."""
        out = _mo_output(tmp_path, capsys, _floats("AB"), _GRID3,
                         [{"y": a + b, "z": a} for a, b in _GRID3], _yz(),
                         ["A + B >= 1", "A + B <= 4"])
        assert "Overall desirability: D = 0.4658" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 0", "  B = 4", "  (from RSM model prediction)"]

    def test_no_note_when_nothing_is_desirable(self, tmp_path, capsys):
        """Bounds 100..200 for y, which never passes 20: D = 0 everywhere,
        and no constraint was broken to say so about."""
        from doe.models import ResponseVar
        out = _mo_output(tmp_path, capsys, _floats("AB"), _GRID3,
                         [{"y": a + b, "z": a} for a, b in _GRID3],
                         [ResponseVar("y", "maximize", bounds=[100, 200]),
                          ResponseVar("z", "minimize")])
        assert "Overall desirability: D = 0.0000" in out
        assert "Note:" not in out

    def _centre_study(self, tmp_path, capsys, constraints):
        """A 2^2 factorial and three centre runs: y = A + B, 3 more at the
        centre, so y's quadratic has its squares only in total and the grid
        is not searched; z = 20 - A - B. A is in mm."""
        points = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 5), (5, 5), (5, 5)]
        results = [{"y": a + b + (3 if a == 5 else 0), "z": 20 - a - b} for a, b in points]
        return _mo_output(tmp_path, capsys, _floats("AB", unit="mm"), points, results, _yz(),
                          constraints)

    def test_the_best_feasible_observed_run_without_a_grid(self, tmp_path, capsys):
        """A + B <= 10 rules out (10, 10). y spans 0..20 and z 0..20 (bounds
        -1..21): a centre run has d_y = 14 / 22 and d_z = 11 / 22, D =
        0.5641, above (10, 0)'s 0.5; the first centre run is run 5."""
        out = self._centre_study(tmp_path, capsys, ["A + B <= 10"])
        assert "Overall desirability: D = 0.5641" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 5 mm", "  B = 5", "  (from observed run #5)"]
        from doe.rsm import RSMModel
        note = RSMModel("y", {}, 0, 0, {}, 0, pooled_squares=["A^2", "B^2"],
                        curvature_df=1).curvature_note()
        assert (f"Note: y: {note}. The model grid is not searched; the settings are "
                "the best observed run's.") in out.splitlines()

    def test_three_factors_are_searched_on_the_full_grid(self, tmp_path, capsys):
        """y = A + B and z = A + C on the 2^3 corners (bounds -1..21 for
        both): B = 10 and C = 0, and D(A) = (A + 11)(21 - A) / 22^2 peaks
        at A = 5, a grid point: D = 16 / 22 = 0.7273."""
        import itertools
        points = list(itertools.product((0, 10), repeat=3))
        out = _mo_output(tmp_path, capsys, _floats("ABC"), points,
                         [{"y": a + b, "z": a + c} for a, b, c in points], _yz())
        assert "Overall desirability: D = 0.7273" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 5", "  B = 10", "  C = 0",
            "  (from RSM model prediction)"]

    def test_four_factors_are_searched_by_5000_seeded_draws(self, tmp_path, capsys):
        """Four factors: 5000 uniform draws per factor from default_rng(0),
        factor by factor; the best by D (worked out here from the exact
        fits y = A + B, z = A + C) is recommended."""
        import itertools

        import numpy as np
        points = list(itertools.product((0, 10), repeat=4))
        out = _mo_output(tmp_path, capsys, _floats("ABCD"), points,
                         [{"y": a + b, "z": a + c} for a, b, c, d in points], _yz())
        rng = np.random.default_rng(0)
        a, b, c, d = (rng.uniform(0.0, 10.0, size=5000) for _ in range(4))
        dy = np.clip((a + b + 1) / 22, 0, 1)
        dz = np.clip((21 - a - c) / 22, 0, 1)
        i = int(np.argmax(np.sqrt(dy * dz)))
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", f"  A = {a[i]:.4g}", f"  B = {b[i]:.4g}",
            f"  C = {c[i]:.4g}", f"  D = {d[i]:.4g}", "  (from RSM model prediction)"]

    @pytest.mark.parametrize("constraints, expected", [
        # Blue adds 3 to y: y = A + 3 [blue], z = A / 2 (bounds -0.65..13.65
        # and -0.25..5.25). Blue peaks at A = 3.425, red at A = 4.925.
        ((), ["  A = 3 mm", "  C = blue"]),
        (['C == "red"', "A <= 8"], ["  A = 5 mm", "  C = red"]),
    ])
    def test_a_categorical_factor_on_the_grid(self, tmp_path, capsys, constraints, expected):
        points = [(a, c) for a in (0, 10) for c in ("red", "blue")]
        factors = [Factor("A", ["0", "10"], "continuous", dtype="float", unit="mm"),
                   Factor("C", ["red", "blue"], "categorical")]
        out = _mo_output(tmp_path, capsys, factors, points,
                         [{"y": a + (3 if c == "blue" else 0), "z": a / 2} for a, c in points],
                         _yz(), constraints)
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", *expected, "  (from RSM model prediction)"]

    def test_a_grid_point_on_a_constraint_is_feasible(self, tmp_path, capsys):
        """A and B on 0..1: the grid's fourth A is 3 * 0.1 = 0.30000000000000004
        in floating point, written 0.3, which satisfies A <= 0.3. y = A is
        maximised and z = B minimised, so the best feasible point is A = 0.3,
        B = 0."""
        factors = [Factor(n, ["0", "1"], "continuous", dtype="float") for n in "AB"]
        points = [(a, b) for a in (0, .5, 1) for b in (0, .5, 1)]
        out = _mo_output(tmp_path, capsys, factors, points,
                         [{"y": a, "z": b} for a, b in points], _yz(), ["A <= 0.3"])
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 0.3", "  B = 0", "  (from RSM model prediction)"]

    def test_of_equally_desirable_grid_points_the_first_by_a_then_b(self, tmp_path, capsys):
        """y = A + B with bounds 0..14.5 is fully desirable from A + B = 15 on,
        and z = A with bounds 10..20 everywhere: D = 1 on every grid point
        with A + B >= 15, above every run's (A + B <= 10). The first of them
        in A, then B, is A = 5, B = 10."""
        from doe.models import ResponseVar
        points = [(0, 0), (10, 0), (0, 10), (5, 5)]
        out = _mo_output(tmp_path, capsys, _floats("AB"), points,
                         [{"y": a + b, "z": a} for a, b in points],
                         [ResponseVar("y", "maximize", bounds=[0, 14.5]),
                          ResponseVar("z", "minimize", bounds=[10, 20])])
        assert "Overall desirability: D = 1.0000" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 5", "  B = 10", "  (from RSM model prediction)"]

    def test_a_whole_number_factor_is_searched_at_whole_numbers(self, tmp_path, capsys):
        """A whole number on 0..5, y = A maximised with bounds -0.5..5 and z =
        A minimised (bounds -0.25..5.25): D(A)^2 = (A + 0.5)(5.25 - A) / 5.5^2
        peaks at A = 2.375; of the whole numbers A = 2 is best, D =
        sqrt(2.5 * 3.25) / 5.5 = 0.5183 (2.5 would give 0.5222)."""
        from doe.models import ResponseVar
        factors = [Factor("A", ["0", "5"], "continuous", dtype="int")]
        out = _mo_output(tmp_path, capsys, factors, [(0,), (5,)],
                         [{"y": a, "z": a} for (a,) in [(0,), (5,)]],
                         [ResponseVar("y", "maximize", bounds=[-0.5, 5]),
                          ResponseVar("z", "minimize")])
        assert "Overall desirability: D = 0.5183" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 2", "  (from RSM model prediction)"]

    def test_an_unlocated_surface_recommends_no_grid_point_however_good(self, tmp_path, capsys):
        """Runs on 2.5..7.5 inside the factors' 0..10: y = 20 - A - B, 0.5
        more at the centre, and z = A + B, both with bounds 0..20. The model
        puts the grid's first point (0, 0) above every run, but y's
        curvature is unlocated, so the best observed run, (2.5, 2.5) at D =
        0.75, is recommended."""
        from doe.models import ResponseVar
        points = [(2.5, 2.5), (7.5, 2.5), (2.5, 7.5), (7.5, 7.5), (5, 5), (5, 5), (5, 5)]
        out = _mo_output(tmp_path, capsys, _floats("AB"), points,
                         [{"y": 20 - a - b + (0.5 if a == 5 else 0), "z": a + b}
                          for a, b in points],
                         [ResponseVar("y", "maximize", bounds=[0, 20]),
                          ResponseVar("z", "minimize", bounds=[0, 20])])
        assert "Overall desirability: D = 0.7500" in out
        assert _block(out, "Recommended settings:") == [
            "Recommended settings:", "  A = 2.5", "  B = 2.5", "  (from observed run #1)"]

    def test_a_categorical_level_that_reads_as_a_number_keeps_its_text(self, tmp_path, capsys):
        """Supplier codes 01, 02 and 03 are whole numbers as text, but a
        categorical level is written as given: supplier 02 adds 3 to y, so
        the recommendation names "02", not 2."""
        points = [(a, c) for a in (0, 10) for c in ("01", "02", "03")]
        factors = [Factor("A", ["0", "10"], "continuous", dtype="float"),
                   Factor("Supplier", ["01", "02", "03"], "categorical")]
        out = _mo_output(tmp_path, capsys, factors, points,
                         [{"y": a + (3 if c == "02" else 0), "z": a / 2} for a, c in points],
                         _yz())
        assert _block(out, "Recommended settings:")[2] == "  Supplier = 02"

    def test_no_quadratic_from_as_many_runs_as_its_terms(self, tmp_path, capsys):
        """Six runs on three levels of each factor estimate all six of a
        quadratic's terms but leave no residual: it is not tried, and the
        linear model is used though y = A + B - (A - 5)^2 / 5 is curved."""
        points = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 0), (0, 5)]
        out = _mo_output(tmp_path, capsys, _floats("AB"), points,
                         [{"y": a + b - (a - 5) ** 2 / 5, "z": a} for a, b in points], _yz())
        assert "  y: R² = 0.9224 (linear)" in out.splitlines()


class TestFractionSearch:
    """design._fractional_factorial_matrix's search for the smallest fraction."""

    def test_a_resolution_above_the_factor_count_is_refused_over_budget(self):
        """Resolution V on 4 factors needs the full 2^4: refused under a
        budget of 10 runs (though 2 x 4 = 8 is under it), built under 16."""
        from doe.design import _fractional_factorial_matrix
        assert _fractional_factorial_matrix(4, 5, max_runs=10) is None
        assert _fractional_factorial_matrix(4, 5, max_runs=16).shape == (16, 4)

    @pytest.mark.parametrize("min_res", [0, 3])
    def test_past_the_catalogue_every_interaction_is_offered_longest_first(
            self, monkeypatch, min_res):
        """130 factors need 2^8 runs, past the minimum-aberration catalogue
        (80 factors in 256 runs), so the generator search picks the other
        122: it is offered every interaction of the 8 base factors, the
        8-letter word first and the 2-letter ones last."""
        from itertools import combinations

        import doe.design as design
        offered = []

        def search(base_letters, interactions, n_extra, factor_names):
            offered.append((base_letters, interactions, n_extra))
            return interactions[:n_extra]

        monkeypatch.setattr(design, "_best_generator_choice", search)
        matrix = design._fractional_factorial_matrix(130, min_res)
        assert matrix.shape == (256, 130)
        letters = list("abcdefgh")
        assert offered == [(letters, ["".join(c) for r in range(8, 1, -1)
                                      for c in combinations(letters, r)], 122)]


def _evaluate(levels, points):
    """design.evaluate_design for continuous factors F0, F1, ... on *levels*
    run at *points*."""
    from doe.design import evaluate_design
    from doe.models import DesignMatrix, DOEConfig, ExperimentRun
    names = [f"F{i}" for i in range(len(levels))]
    factors = [Factor(n, lv, "continuous", dtype="float") for n, lv in zip(names, levels)]
    runs = [ExperimentRun(i, 1, {n: str(v) for n, v in zip(names, p)})
            for i, p in enumerate(points, 1)]
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[], block_count=1,
                    test_script="t.sh", operation="full_factorial", processed_directory="",
                    out_directory="")
    return evaluate_design(DesignMatrix(runs, names, "full_factorial"), cfg)


class TestEvaluateDesign:
    def test_runs_close_to_the_centre_have_a_small_determinant_but_score(self):
        """Two runs at 4 and 6 on 0..10 are coded -0.2 and 0.2: |X'X| = 2 x
        0.08 = 0.16, below 1, and D = sqrt(0.16) / 2 = 20%; the inverse's
        trace is 0.5 + 12.5, so A = 2 / (2 x 13) = 7.69%; G is 100%."""
        metrics = _evaluate([["0", "10"]], [(4,), (6,)])
        assert metrics == pytest.approx(
            {"d_efficiency": 20.0, "a_efficiency": 100 / 13, "g_efficiency": 100.0})

    def test_factors_that_move_together_score_nothing(self):
        """F1 = 0.3 F0 + 1.1 on every run: X'X is singular, though rounding
        leaves it a determinant and an inverse (whose trace can come out
        negative). No efficiency is negative or more than a rounding error."""
        points = [(v, 0.3 * v + 1.1) for v in (6.4, 2.7, 0.4, 0.2, 8.1)]
        metrics = _evaluate([["0", "10"], ["0", "10"]], points)
        assert all(0.0 <= value < 1e-3 for value in metrics.values()), metrics


def test_steepest_ascent_holds_a_factor_with_no_term_at_its_rounded_centre():
    """The model has no term in B, a whole number on 1..4: B stays at the
    centre, 2.5 rounded to 2 (coded -1/3), and adds nothing to the
    prediction, which is 10 + 2 x 0.5 per step from A alone."""
    from doe.rsm import RSMModel, steepest_ascent
    factors = [Factor("A", ["0", "10"], "continuous", dtype="float"),
               Factor("B", ["1", "4"], "continuous", dtype="int")]
    model = RSMModel("y", {"intercept": 10.0, "A": 2.0}, 1.0, 1.0, {}, 0.0)
    path = steepest_ascent(model, ["A", "B"], factors, n_steps=2)
    assert [p["settings"] for p in path] == [
        {"A": "5", "B": "2"}, {"A": "7.5", "B": "2"}, {"A": "10", "B": "2"}]
    assert [p["predicted_value"] for p in path] == pytest.approx([10.0, 11.0, 12.0])


def _rec_output(tmp_path, capsys, factors, points, results, constraints=(), partial=False):
    """optimize.recommend's report for *points* with *results* (one dict per
    run, None for a run with no file) and y maximised."""
    import os

    from doe.models import DesignMatrix, DOEConfig, ExperimentRun, ResponseVar
    from doe.optimize import recommend
    names = [f.name for f in factors]
    runs = [ExperimentRun(i, 1, {n: str(v) for n, v in zip(names, p)})
            for i, p in enumerate(points, 1)]
    for i, result in enumerate(results, 1):
        if result is not None:
            with open(os.path.join(tmp_path, f"run_{i}.json"), "w") as f:
                json.dump(result, f)
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar("y", "maximize")],
                    block_count=1, test_script="t.sh", operation="full_factorial",
                    processed_directory="", out_directory=str(tmp_path),
                    constraints=list(constraints))
    capsys.readouterr()
    recommend(DesignMatrix(runs, names, "full_factorial"), cfg, partial=partial)
    return capsys.readouterr().out


_SQUARE = [(0, 0), (10, 0), (0, 10), (10, 10)]
_CENTRE_STUDY = _SQUARE + [(5, 5)] * 3


class TestRecommendReport:
    def test_partial_results_are_analysed(self, tmp_path, capsys):
        """Run 4 has no file: with partial the other three are analysed."""
        out = _rec_output(tmp_path, capsys, _floats("AB"), _SQUARE,
                          [{"y": a + 2 * b} for a, b in _SQUARE[:3]] + [None], partial=True)
        assert _block(out, "Best observed run") == [
            "Best observed run: #3", "  A = 0", "  B = 10", "  Value: 20.0"]

    def test_the_linear_optimum_keeps_to_the_constraints(self, tmp_path, capsys):
        """y = A + 2B - C on a 2^3 (too few runs for a quadratic) with A + B
        <= 10: the linear model's best observed point is (0, 10, 0), not
        (10, 10, 0); C's coefficient is negative and printed without a +."""
        cube = [(a, b, c) for a in (0, 10) for b in (0, 10) for c in (0, 10)]
        out = _rec_output(tmp_path, capsys, _floats("ABC"), cube,
                          [{"y": a + 2 * b - c} for a, b, c in cube], ["A + B <= 10"])
        assert _block(out, "  Coefficients:") == [
            "  Coefficients:",
            f"    {'intercept':30s} +10.0000",
            f"    {'A':30s} +5.0000",
            f"    {'B':30s} +10.0000",
            f"    {'C':30s} -5.0000"]
        assert _block(out, "  Predicted optimum") == [
            "  Predicted optimum (from linear model, at observed points within the constraints):",
            "    A = 0", "    B = 10", "    C = 0", "    Predicted value: 20.0000"]

    def test_no_quadratic_from_as_many_runs_as_its_terms(self, tmp_path, capsys):
        """Six runs on three levels of each factor would fit a quadratic's
        six terms exactly: it is not tried."""
        points = [(0, 0), (10, 0), (0, 10), (10, 10), (5, 0), (0, 5)]
        out = _rec_output(tmp_path, capsys, _floats("AB"), points,
                          [{"y": a + b - (a - 5) ** 2 / 5} for a, b in points])
        assert "RSM Model (linear, R² = 0.9224, Adj R² = 0.8706):" in out
        assert "quadratic" not in out

    def test_a_quadratic_that_cannot_be_fitted_is_said(self, tmp_path, capsys, monkeypatch):
        import doe.optimize as optimize
        fit = optimize.fit_rsm

        def failing(*args, model_type="linear", **kw):
            if model_type == "quadratic":
                raise ValueError("singular")
            return fit(*args, model_type=model_type, **kw)

        monkeypatch.setattr(optimize, "fit_rsm", failing)
        out = _rec_output(tmp_path, capsys, _floats("AB"), _CENTRE_STUDY,
                          [{"y": a + b} for a, b in _CENTRE_STUDY])
        assert ("Note: the quadratic model could not be fitted (singular); "
                "the linear model is used.") in out.splitlines()
        assert "Predicted optimum (from linear model" in out

    def test_a_centre_below_the_corners(self, tmp_path, capsys):
        """y = A + B, 0.5 lower at the three centre runs: the total
        curvature, the corners' mean minus the centre's, is +0.5."""
        out = _rec_output(tmp_path, capsys, _floats("AB"), _CENTRE_STUDY,
                          [{"y": a + b - (0.5 if a == 5 else 0)} for a, b in _CENTRE_STUDY])
        assert (f"    {'total curvature':30s} coef=+0.5000  centre below the corners"
                in out.splitlines())

    def test_no_observed_run_within_the_constraints(self, tmp_path, capsys):
        out = _rec_output(tmp_path, capsys, _floats("AB"), _SQUARE,
                          [{"y": a + b} for a, b in _SQUARE], ["A + B >= 25"])
        assert _block(out, "  Predicted optimum") == [
            "  Predicted optimum (from linear model, at observed points within the constraints):",
            "    No observed run satisfies every constraint."]

    def test_a_categorical_effect_runs_from_its_first_level_to_its_second(
            self, tmp_path, capsys):
        """M's levels are written low, high (alphabetically high, low): its
        effect is mean(high) - mean(low) = +5."""
        factors = [Factor("A", ["0", "10"], "continuous", dtype="float"),
                   Factor("M", ["low", "high"], "categorical")]
        points = [(a, m) for a in (0, 10) for m in ("low", "high")]
        out = _rec_output(tmp_path, capsys, factors, points,
                          [{"y": a + (5 if m == "high" else 0)} for a, m in points])
        assert _block(out, "Factor importance:") == [
            "Factor importance:",
            "  1. A  (effect: 10.0, contribution: 66.7%)",
            "  2. M  (effect: 5.0, contribution: 33.3%)"]

    def test_every_response_of_a_mixture_is_reported(self, tmp_path, capsys):
        from doe.models import ResponseVar
        from doe.optimize import recommend
        matrix, cfg = _abc_study(tmp_path, _ABC_CENTROID,
                                 [{"Y1": i, "Y2": -i} for i in range(7)],
                                 [ResponseVar("Y1", "maximize"), ResponseVar("Y2", "maximize")])
        capsys.readouterr()
        recommend(matrix, cfg)
        out = capsys.readouterr().out
        assert "=== Optimization: Y1 ===" in out and "=== Optimization: Y2 ===" in out


class TestOptimizeLevels:
    """rsm._optimize_levels: the surface optimum over every level of the
    factors coded by their levels."""

    @staticmethod
    def _factors():
        return [Factor("A", ["0", "10"], "continuous", dtype="float"),
                Factor("M", ["a", "b", "c"], "categorical")]

    @pytest.mark.parametrize("with_levels", [False, True])
    def test_the_restart_count_is_passed_on(self, with_levels):
        """With no restarts no optimum is returned, with or without a factor
        coded by its levels."""
        factors = self._factors() if with_levels else self._factors()[:1]
        names = [f.name for f in factors]
        coefs = {"intercept": 1.0, "A": 2.0, "M[b]": 1.0, "M[c]": -1.0}
        model = RSMModel("y", {k: v for k, v in coefs.items() if k[0] != "M" or with_levels},
                         1.0, 1.0, {}, 0.0)
        result = optimize_surface(model, names, factors, n_restarts=0)
        assert not result["accepted"] and not result["optimal_settings"]
        assert result["reason"].startswith("No L-BFGS-B restart returned a finite optimum")
        assert optimize_surface(model, names, factors)["optimal_settings"]["A"] == "10"

    def test_an_accepted_optimum_beats_a_higher_one_that_is_not(self, monkeypatch):
        """At level b the solver's point (stubbed here) predicts 5 but was
        not accepted; level a's, 1, was: a is chosen."""
        import doe.rsm as rsm

        def solver(coefs, names, factors, direction, n_restarts=10, feasible=None, held=None):
            ok = held["M"] == "a"
            return {"optimal_settings": {"A": "1"}, "predicted_value": 1.0 if ok else 5.0,
                    "converged": ok, "accepted": ok, "reason": "stub"}

        monkeypatch.setattr(rsm, "_optimize_coded", solver)
        model = RSMModel("y", {"intercept": 0.0, "A": 1.0, "M[b]": 1.0, "M[c]": 1.0},
                         1.0, 1.0, {}, 0.0)
        result = rsm._optimize_levels(model, ["A", "M"], self._factors(), "maximize", 10)
        assert result["optimal_settings"] == {"A": "1", "M": "a"}
        assert result["accepted"] and result["predicted_value"] == 1.0


def test_a_factor_with_no_linear_term_has_no_slope():
    """y = -A^2 in coded units, with no linear term in A: the maximum is at
    the centre, A = 5 on 0..10, where y = 0."""
    factors = [Factor("A", ["0", "10"], "continuous", dtype="float")]
    model = RSMModel("y", {"intercept": 0.0, "A^2": -1.0}, 1.0, 1.0, {}, 0.0)
    result = optimize_surface(model, ["A"], factors)
    assert result["optimal_settings"] == {"A": "5"}
    assert result["predicted_value"] == pytest.approx(0.0, abs=1e-9)


class TestOptimizeCoded:
    """rsm._optimize_coded, through optimize_surface."""

    _PEAK = {"intercept": 0.0, "O^2": -1.0}  # y = -O^2 coded: a maximum at the centre

    def test_an_ordinal_factor_is_decoded_as_a_number(self):
        factors = [Factor("O", ["0", "10"], type="ordinal", dtype="float")]
        result = optimize_surface(RSMModel("y", dict(self._PEAK), 1.0, 1.0, {}, 0.0),
                                  ["O"], factors)
        assert result["optimal_settings"] == {"O": "5"} and result["accepted"]

    def test_the_solver_is_called_without_a_warning(self):
        """Every option passed to L-BFGS-B is one it knows: an unknown one
        warns, and under warnings-as-errors every restart would fail."""
        import warnings
        factors = [Factor("O", ["0", "10"], "continuous", dtype="float")]
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            result = optimize_surface(RSMModel("y", dict(self._PEAK), 1.0, 1.0, {}, 0.0),
                                      ["O"], factors)
        assert result["optimal_settings"] == {"O": "5"} and result["accepted"]

    def test_a_model_with_no_factors_has_no_optimum(self):
        """No coordinate to search: no point is returned, and nothing
        raises."""
        result = optimize_surface(RSMModel("y", {"intercept": 3.0}, 1.0, 1.0, {}, 0.0), [], [])
        assert result["optimal_settings"] == {} and not result["accepted"]


class TestDOptimal:
    """design._d_optimal's coordinate exchange."""

    @staticmethod
    def _cfg(n_continuous, n_categorical=0, runs=0):
        from doe.models import DOEConfig
        factors = [Factor(f"F{i}", ["0", "10"], "continuous", dtype="float")
                   for i in range(n_continuous)]
        factors += [Factor(f"C{i}", ["a", "b", "c"], "categorical") for i in range(n_categorical)]
        return DOEConfig(factors=factors, fixed_factors={}, responses=[], block_count=1,
                         test_script="t.sh", operation="d_optimal", processed_directory="",
                         out_directory="", lhs_samples=runs)

    def test_as_many_candidates_as_runs_gives_each_once_in_order(self):
        from doe.design import _d_optimal
        runs = _d_optimal(self._cfg(2, runs=9))
        assert [(r.factor_values["F0"], r.factor_values["F1"]) for r in runs] == [
            (a, b) for a in ("0", "5", "10") for b in ("0", "5", "10")]

    @pytest.mark.parametrize("n_continuous, n_categorical", [(2, 0), (3, 0), (2, 1), (3, 1)])
    def test_no_single_exchange_improves_the_design(self, n_continuous, n_categorical):
        """The exchange runs until a full pass changes nothing: swapping any
        run for an unused candidate (0, 5 or 10 for each continuous factor,
        a, b or c for each categorical one) does not raise det(X'X)."""
        from itertools import product

        import numpy as np

        from doe.design import _d_optimal
        from doe.models import ExperimentRun
        from doe.rsm import _build_design_matrix
        cfg = self._cfg(n_continuous, n_categorical)
        names = [f.name for f in cfg.factors]

        def det(design):
            runs = [ExperimentRun(i, 1, dict(zip(names, row))) for i, row in enumerate(design, 1)]
            X, _ = _build_design_matrix(runs, names, cfg.factors, model_type="linear")
            return float(np.linalg.det(X.T @ X))

        design = [tuple(r.factor_values[n] for n in names) for r in _d_optimal(cfg)]
        candidates = list(product(*([("0", "5", "10")] * n_continuous
                                    + [("a", "b", "c")] * n_categorical)))
        best = det(design)
        for i in range(len(design)):
            for row in candidates:
                if row not in design:
                    assert det(design[:i] + [row] + design[i + 1:]) <= best * (1 + 1e-12)


def test_a_square_with_no_estimate_of_its_own_is_left_out():
    """B at two levels beside A at three: B^2 is the intercept again, the one
    square pooled and with no curvature of its own (curvature_df 0), so it is
    not reported; A^2 is. y = A + 2B + (A - 5)^2 / 5."""
    from doe.models import ExperimentRun
    from doe.rsm import fit_rsm
    points = [(a, b) for a in (0, 5, 10) for b in (0, 10)]
    runs = [ExperimentRun(i, 1, {"A": str(a), "B": str(b)}) for i, (a, b) in enumerate(points, 1)]
    y = {r.run_id: a + 2 * b + (a - 5) ** 2 / 5 for r, (a, b) in zip(runs, points)}
    model = fit_rsm(runs, y, ["A", "B"], _floats("AB"), model_type="quadratic")
    assert (model.pooled_squares, model.curvature_df) == (["B^2"], 0)
    assert model.reported_coefficients() == pytest.approx(
        {"intercept": 15.0, "A": 5.0, "B": 10.0, "A*B": 0.0, "A^2": 5.0}, abs=1e-9)


def _stationary(coefs, names="AB", extra=()):
    """rsm.characterize_stationary_point for a hand-written model on
    continuous factors *names* (0..10) and any *extra* factors."""
    from doe.rsm import characterize_stationary_point
    model = RSMModel("y", dict(coefs), 1.0, 1.0, {}, 0.0)
    factors = _floats(names) + list(extra)
    return characterize_stationary_point(model, [f.name for f in factors], factors)


_RISING_NOTE = ("The response keeps rising along the ridge axis, with no stationary point "
                "in the design region; the location is the point of the ridge nearest "
                "the design centre.")


class TestStationaryPoint:
    """Coefficients are coded: H_ii is twice the square's coefficient."""

    def test_one_factor_and_no_intercept(self):
        """y = 2A - A^2 coded, with only squares (one factor has no
        interaction) and no intercept term (read as 0): the maximum is at
        A = 1 coded (10), where y = 2 - 1 = 1."""
        point = _stationary({"A": 2.0, "A^2": -1.0}, "A")
        assert (point.nature, point.coded_location, point.natural_location,
                point.inside_design_region) == ("maximum", {"A": 1.0}, {"A": "10"}, True)
        assert point.predicted_value == pytest.approx(1.0)

    def test_an_interaction_alone_is_a_saddle(self):
        """y = AB, with no square terms at all: eigenvalues -1 and 1."""
        point = _stationary({"A*B": 1.0})
        assert point.nature == "saddle"
        assert point.eigenvalues == pytest.approx([-1.0, 1.0])

    def test_a_flat_surface_keeps_its_eigenvectors_and_notes(self):
        """Every second-order coefficient 0: flat, with the identity's
        eigenvectors and the note that M is averaged over its levels."""
        point = _stationary({"intercept": 3.0, "A": 1.0, "A^2": 0.0, "B^2": 0.0, "A*B": 0.0},
                            extra=[Factor("M", ["a", "b", "c"], "categorical")])
        assert point.nature == "flat"
        assert point.eigenvectors == [[1.0, 0.0], [0.0, 1.0]]
        assert point.notes == [
            "M is categorical, so the point is located with it averaged over its levels."]

    def test_a_stationary_ridge_of_minima(self):
        """Eigenvalues 0.5 (A, positive though below 1) and 0 (B), no slope:
        a ridge of minima through the centre."""
        point = _stationary({"A^2": 0.25, "B^2": 0.0, "A*B": 0.0})
        assert point.nature == "stationary_ridge"
        assert point.notes == [
            "The surface is nearly flat along the ridge axis: the minimum is a ridge of "
            "settings that give about the same response, not a single point."]

    def test_a_rising_ridge(self):
        """Eigenvalues -1 (A) and 0 (B), and a slope along B."""
        point = _stationary({"A^2": -0.5, "B": 1.0})
        assert (point.nature, point.notes) == ("rising_ridge", [_RISING_NOTE])

    @pytest.mark.parametrize("slope, nature, inside", [
        (1.0, "stationary_ridge", True),    # A's best is on the edge, A = 1
        (1.5, "rising_ridge", False),       # A's best is outside, A = 1.5
    ])
    def test_a_ridge_on_the_edge_of_the_region_is_inside_it(self, slope, nature, inside):
        point = _stationary({"A": slope, "A^2": -0.5, "B^2": 0.0})
        assert (point.nature, point.inside_design_region) == (nature, inside)

    def test_each_flat_axis_is_checked_for_a_slope(self):
        """Eigenvalues -1 (A), -2e-4 (B) and 0 (C): B and C are both nearly
        flat; B has no slope, C has one where it is exactly flat, so the
        response keeps rising along C."""
        point = _stationary({"A^2": -0.5, "B^2": -1e-4, "C": 1.0}, "ABC")
        assert (point.nature, point.notes) == ("rising_ridge", [_RISING_NOTE])

    @pytest.mark.parametrize("units", [1e-3, 1.0, 1e3])
    def test_a_slope_along_a_flat_axis_whatever_the_units(self, units):
        """A slope of 1e-5 of the curvature along an exactly flat axis is
        a rising ridge in any units, not rounding."""
        point = _stationary({"A^2": -0.5 * units, "B": 1e-5 * units})
        assert point.nature == "rising_ridge"

    @pytest.mark.parametrize("units", [1e-3, 1.0, 1e3])
    def test_a_nearly_flat_axis_whatever_the_units(self, units):
        """B's eigenvalue is 1e-5 of A's, nearly flat but not zero: with a
        slope of 1e-6 its stationary point is at B = -0.1 coded, inside, so
        the ridge is stationary in any units."""
        point = _stationary({"A^2": -0.5 * units, "B^2": 5e-6 * units, "B": 1e-6 * units})
        assert point.nature == "stationary_ridge"
        assert point.coded_location["B"] == pytest.approx(-0.1)


def test_leave_one_out_folds_are_in_run_order():
    """k == n is leave-one-out with each run its own fold in run order,
    whatever the seed; k < n shuffles."""
    from doe.rsm import cv_fold_indices
    assert [list(f) for f in cv_fold_indices(5, 5, seed=3)] == [[0], [1], [2], [3], [4]]
    assert [list(f) for f in cv_fold_indices(5, 9, seed=3)] == [[0], [1], [2], [3], [4]]


_AB = [Factor("A", ["0", "10"], "continuous"), Factor("B", ["0", "10"], "continuous")]


def _cv_runs(points, blocks=None, c=None):
    """Runs at (A, B) points, numbered from 1, with block ids and a factor C."""
    from doe.models import ExperimentRun
    runs = []
    for i, (a, b) in enumerate(points):
        values = {"A": str(a), "B": str(b)}
        if c is not None:
            values["C"] = c[i]
        runs.append(ExperimentRun(i + 1, blocks[i] if blocks else 1, values))
    return runs


def _assert_skipped(cv, k, n, notes, seed=0):
    import math
    assert (cv.model_type, cv.k, cv.n_observations, cv.seed) == ("linear", k, n, seed)
    assert math.isnan(cv.rmse) and math.isnan(cv.mae) and math.isnan(cv.r_squared_cv)
    assert cv.folds == [] and cv.notes == notes


class TestCrossValidation:
    def test_too_few_runs_for_any_fold(self):
        """A 2^2 factorial and the linear model's three parameters: four
        folds of one leave three training runs, and leave-one-out leaves
        three too, so nothing is cross-validated."""
        from doe.rsm import compute_cross_validation
        cv = compute_cross_validation(_cv_runs(_SQUARE), {1: 1.0, 2: 3.0, 3: 2.0, 4: 5.0},
                                      ["A", "B"], _AB, "linear")
        _assert_skipped(cv, 4, 4, ["Skipped: training fold size 3 <= parameters 3. "
                                   "Use --no-rsm or supply more runs."])

    def test_leave_one_out_that_cannot_identify_the_model(self):
        """C's level b is only in run 6, so the fold that holds out run 6
        cannot estimate C: no figures, and no k-fold note when leave-one-out
        was asked for."""
        from doe.rsm import compute_cross_validation
        factors = _AB + [Factor("C", ["a", "b"], "categorical")]
        runs = _cv_runs(_SQUARE + [(5, 5), (5, 5)], c=list("aaaaab"))
        y = {i: float(i) for i in range(1, 7)}
        cv = compute_cross_validation(runs, y, ["A", "B", "C"], factors, "linear", k_folds=6)
        _assert_skipped(cv, 6, 6, [
            "Skipped: without run(s) [6] the remaining runs cannot identify the linear "
            "model, so no cross-validated figures are reported."])

    def test_two_folds_that_cannot_identify_the_model(self):
        """C's levels b and c are each in one run (7 and 8); seed 1 puts them
        in different folds of four, so both folds are named, then
        leave-one-out cannot identify the model without either run."""
        from doe.rsm import compute_cross_validation, cv_fold_indices
        folds = [set(f) for f in cv_fold_indices(8, 4, 1)]
        bad = [i for i, f in enumerate(folds) if f & {6, 7}]
        assert len(bad) == 2
        factors = _AB + [Factor("C", ["a", "b", "c"], "categorical")]
        runs = _cv_runs(_SQUARE + [(5, 5)] * 4, c=list("aaaaaabc"))
        y = {i: float(i % 3) for i in range(1, 9)}
        cv = compute_cross_validation(runs, y, ["A", "B", "C"], factors, "linear",
                                      k_folds=4, seed=1)
        _assert_skipped(cv, 8, 8, [
            f"With seed 1, the training runs of fold(s) {bad[0]}, {bad[1]} of 4 cannot "
            "identify the linear model: used leave-one-out (8 folds) instead.",
            "Skipped: without run(s) [7, 8] the remaining runs cannot identify the linear "
            "model, so no cross-validated figures are reported."], seed=1)

    def test_a_block_of_one_run_counts_as_a_parameter(self):
        """Run 6 is alone in block 2: the block term is a parameter, and the
        fold that holds run 6 out cannot estimate it."""
        from doe.rsm import compute_cross_validation
        runs = _cv_runs(_SQUARE + [(5, 5), (5, 5)], blocks=[1, 1, 1, 1, 1, 2])
        y = {i: float(i) for i in range(1, 7)}
        cv = compute_cross_validation(runs, y, ["A", "B"], _AB, "linear", k_folds=6)
        _assert_skipped(cv, 6, 6, [
            "Skipped: without run(s) [6] the remaining runs cannot identify the linear "
            "model, so no cross-validated figures are reported."])

    def test_a_constant_response_has_no_r_squared(self):
        """Every run 3.0: each fold predicts 3.0 exactly, and with no total
        variation R²_cv is reported as 0."""
        from doe.rsm import compute_cross_validation
        runs = _cv_runs(_CENTRE_STUDY)
        cv = compute_cross_validation(runs, {r.run_id: 3.0 for r in runs}, ["A", "B"], _AB,
                                      "linear", k_folds=7)
        assert (cv.rmse, cv.mae, cv.r_squared_cv) == (pytest.approx(0.0, abs=1e-12),
                                                      pytest.approx(0.0, abs=1e-12), 0.0)

    def test_r_squared_of_a_response_with_little_variation(self):
        """Responses within 0.4 of each other (total sum of squares 0.0936,
        under 1): R²_cv is still 1 - (sum of squared prediction errors) /
        0.0936."""
        from doe.rsm import compute_cross_validation
        runs = _cv_runs(_CENTRE_STUDY)
        y = dict(zip(range(1, 8), [0.1, 0.3, 0.2, 0.5, 0.25, 0.3, 0.2]))
        cv = compute_cross_validation(runs, y, ["A", "B"], _AB, "linear", k_folds=7)
        mean = sum(y.values()) / 7
        ss_total = sum((v - mean) ** 2 for v in y.values())
        assert ss_total == pytest.approx(0.0935714, abs=1e-7)
        sse = sum((p - a) ** 2 for f in cv.folds for p, a in zip(f.predictions, f.actuals))
        assert cv.r_squared_cv == pytest.approx(1 - sse / ss_total)
        assert cv.r_squared_cv == pytest.approx(0.6704, abs=1e-4)

    def test_the_seed_draws_the_folds(self):
        """Three folds of 12 runs, seed 11: the held-out runs are
        cv_fold_indices(12, 3, 11)'s positions, and the seed is reported."""
        from doe.rsm import compute_cross_validation, cv_fold_indices
        points = [(a, b) for a in (0, 5, 10) for b in (0, 5, 10)] + [(5, 5)] * 3
        runs = _cv_runs(points)
        y = {r.run_id: float(r.run_id % 4) for r in runs}
        cv = compute_cross_validation(runs, y, ["A", "B"], _AB, "linear", k_folds=3, seed=11)
        assert cv.seed == 11 and cv.notes == []
        assert [f.held_out_run_ids for f in cv.folds] == [
            [int(i) + 1 for i in f] for f in cv_fold_indices(12, 3, 11)]


def _adequacy(resid, lev, fitted=None, r2=0.9, pred_r2=0.85):
    """compute_model_adequacy of a linear model with these diagnostics."""
    from doe.rsm import ModelDiagnostics, compute_model_adequacy
    model = RSMModel("y", {"intercept": 1.0, "A": 1.0}, r2, r2, {}, 0.0)
    model.diagnostics = ModelDiagnostics(
        residuals=list(resid), fitted_values=list(fitted or [0.0] * len(resid)),
        hat_matrix_diag=list(lev), press=1.0, predicted_r_squared=pred_r2,
        run_ids=list(range(1, len(resid) + 1)))
    return compute_model_adequacy(model)


class TestModelAdequacyEdges:
    def test_cooks_distance_of_a_residual_other_than_one(self):
        """p = 2, n = 6, e = -2, 1, .5, -.5, .5, .5: SSE 6, p MSE = 3. Run 1
        (h = 0.9): 4 / 3 x 0.9 / 0.01 = 120, the largest and influential."""
        a = _adequacy([-2.0, 1.0, 0.5, -0.5, 0.5, 0.5], [0.9, 0.2, 0.2, 0.2, 0.2, 0.3])
        assert a.max_cooks_distance == pytest.approx(120.0)
        assert a.high_influence_run_ids == [1]

    def test_durbin_watson_between_one_and_three_has_no_note(self):
        """e = 1, 2, -1, -2, .5, -.5: differences 1, -3, -1, 2.5, -1, DW =
        18.25 / 10.5 = 1.74, no trend and normal enough: no notes."""
        a = _adequacy([1.0, 2.0, -1.0, -2.0, 0.5, -0.5], [1 / 3] * 6)
        assert a.durbin_watson == pytest.approx(18.25 / 10.5)
        assert a.runorder_drift_p > 0.05 and a.shapiro_p > 0.05
        assert a.notes == []

    def test_residuals_that_trend_with_run_order(self):
        """e = -2.5, -1.5, ..., 2.5 lie on a line in run order (p = 0) and
        each differs from the next by 1: DW = 5 / 17.5 = 0.29."""
        a = _adequacy([-2.5, -1.5, -0.5, 0.5, 1.5, 2.5], [1 / 3] * 6)
        assert a.runorder_drift_slope == pytest.approx(1.0)
        assert a.notes == [
            "Durbin-Watson 0.29 is far from 2.0; check for run-order autocorrelation.",
            "Residuals trend with run order (p=0.000); the experiment may have drifted "
            "in time."]

    @pytest.mark.parametrize("n, tested", [(5000, True), (5001, False)])
    def test_shapiro_wilk_up_to_5000_residuals(self, n, tested):
        resid = [((i * 7919) % 101) / 50 - 1 for i in range(n)]
        a = _adequacy(resid, [1 / n] * n)
        assert (a.shapiro_w is not None, a.shapiro_p is not None) == (tested, tested)

    def test_a_response_far_from_zero_keeps_small_real_residuals(self):
        """Observed values near 10^6 that differ by a few units and
        residuals of 10^-6: SSE 4e-12 is far above 10^-20 of the spread
        about the mean (17.5), so the fit is not exact and DW is computed
        (differences -2, 2, -2, 1, 0 x 10^-6: 13e-12 / 4e-12).
        Measured from zero instead of the mean, the total would be 6 x
        10^12 and the fit wrongly taken for exact."""
        e = [1e-6, -1e-6, 1e-6, -1e-6, 0.0, 0.0]
        fitted = [1e6 + i for i in range(6)]
        a = _adequacy(e, [1 / 3] * 6, fitted=[f - r for f, r in zip(fitted, e)])
        assert a.durbin_watson == pytest.approx(13 / 4)


def _effect(name):
    from doe.models import EffectResult
    return EffectResult(name, 2.0, 0.7, 50.0)


# Two runs at each of two levels: the effect's SE is sigma * sqrt(1/2 + 1/2).
_TWO_BY_TWO = {"0": {"n": 2}, "1": {"n": 2}}


def _split_plot(wp_df, wp_ms, sp=(4, 0.25), htc_row=True):
    from doe.models import AnovaRow, AnovaTable
    rows = [AnovaRow("H (whole-plot)", 1, 8.0, 8.0)] if htc_row else []
    rows.append(AnovaRow("Whole-Plot Error", wp_df, wp_ms * wp_df, wp_ms))
    return AnovaTable(rows=rows, error_row=AnovaRow("Subplot Error", sp[0], 1.0, sp[1]),
                      error_method="split_plot")


class TestEffectErrors:
    """_effect_errors_from_anova on hand-built tables: which error each
    two-level effect's Std Error comes from, and when the within-level
    estimate (0.7 here) stays."""

    def _errors(self, anova, names=("H", "S")):
        from doe.analysis import _effect_errors_from_anova
        effects = [_effect(n) for n in names]
        _effect_errors_from_anova(effects, {n: _TWO_BY_TWO for n in names}, anova)
        return [e.std_error for e in effects]

    def test_a_lenth_pse_of_zero_keeps_the_within_level_error(self):
        """More than half the effects of a saturated design are 0, so the
        PSE is 0: it estimates no sigma, and 0.7 stays."""
        from doe.models import AnovaRow, AnovaTable, LenthAnalysis
        anova = AnovaTable(rows=[], error_row=AnovaRow("Residual", 0, 0.0, 0.0),
                           total_row=AnovaRow("Total", 3, 10.0, 10 / 3), error_method="lenth",
                           lenth=LenthAnalysis(pse=0.0, df=1.0, n_effects=3))
        assert self._errors(anova, ("S",)) == [0.7]

    def test_whole_plot_error_on_one_df_is_used(self):
        """sigma = sqrt(4) = 2 for H; S takes the Subplot Error's sqrt(0.25)."""
        assert self._errors(_split_plot(1, 4.0)) == [2.0, 0.5]

    def test_a_whole_plot_ms_below_one_is_used(self):
        """sigma = sqrt(0.25) = 0.5 for H; S's Subplot Error is sqrt(0.09)."""
        assert self._errors(_split_plot(2, 0.25, sp=(4, 0.09))) == [0.5, 0.3]

    def test_a_whole_plot_ms_of_zero_keeps_the_within_level_error(self):
        """The whole plots fit exactly (DOE-034 F5 sets the SS to 0): the
        whole-plot stratum has no error to give H, so its 0.7 stays."""
        assert self._errors(_split_plot(2, 0.0)) == [0.7, 0.5]

    def test_no_whole_plot_row_when_one_level_of_the_factor_is_left(self):
        """Every run at one level of H failed, so the table has no H row:
        S still takes the Subplot Error, and nothing raises."""
        assert self._errors(_split_plot(2, 4.0, htc_row=False), ("S",)) == [0.5]

    def test_an_effect_with_no_error_does_not_stop_the_ones_after_it(self):
        """One whole plot per level of H leaves no Whole-Plot Error df: H
        keeps 0.7, and S, listed after it, still takes sqrt(0.25)."""
        assert self._errors(_split_plot(0, 0.0)) == [0.7, 0.5]


def test_summary_std_is_the_sample_std_on_n_minus_one():
    """Three runs at each level: low 1, 2, 6 (mean 3, squares 4 + 1 + 9 =
    14, variance 14 / 2 = 7) and high 10, 10, 13 (mean 11, 1 + 1 + 4 = 6,
    variance 3). Two runs per level cannot tell n - 1 from 1."""
    from doe.analysis import _compute_summary_stats
    runs = _cv_runs([(0, 0)] * 6, c=list("aaabbb"))
    stats = _compute_summary_stats(runs, dict(zip(range(1, 7), [1.0, 2.0, 6.0, 10.0, 10.0, 13.0])),
                                   ["C"])
    assert stats == {"C": {
        "a": {"n": 3, "mean": 3.0, "std": pytest.approx(7 ** 0.5, rel=1e-15), "min": 1.0, "max": 6.0},
        "b": {"n": 3, "mean": 11.0, "std": pytest.approx(3 ** 0.5, rel=1e-15), "min": 10.0,
              "max": 13.0},
    }}


def test_interaction_sign_follows_the_declared_level_order():
    """C's levels are declared "low", "high" (alphabetically "high" comes
    first). Runs (A, C, y): (0, low, 1), (0, high, 2), (1, low, 3),
    (1, high, 8). Concordant (both low or both high): 1 and 8, mean 4.5;
    discordant: 2 and 3, mean 2.5; A*C = 2.0. Alphabetical order would
    swap C's ends and give -2.0."""
    from doe.analysis import _compute_interaction_effects
    from doe.models import ExperimentRun
    runs = [ExperimentRun(i + 1, 1, {"A": a, "C": c})
            for i, (a, c) in enumerate([("0", "low"), ("0", "high"), ("1", "low"), ("1", "high")])]
    factors = [Factor("A", ["0", "1"], "continuous"), Factor("C", ["low", "high"], "categorical")]
    [ix] = _compute_interaction_effects(runs, {1: 1.0, 2: 2.0, 3: 3.0, 4: 8.0}, ["A", "C"], factors)
    assert (ix.factor_a, ix.factor_b, ix.interaction_effect, ix.pct_contribution) == ("A", "C", 2.0, 100.0)


def test_a_two_level_ordinal_factor_does_not_stop_the_trends_after_it():
    """L is ordinal with two levels (no quadratic to fit), so it is skipped;
    T, listed after it, still gets its trend: means 2, 4, 9 at 8, 9, 10,
    linear SS (2 * 7)^2 / 4 = 49 (test_mutation_analysis' data)."""
    from doe.analysis import _compute_ordinal_trends
    from doe.models import ExperimentRun
    data = [("8", 1), ("8", 3), ("9", 3), ("9", 5), ("10", 8), ("10", 10)]
    runs = [ExperimentRun(i + 1, 1, {"L": "ab"[i % 2], "T": t}) for i, (t, _) in enumerate(data)]
    y = {i + 1: float(v) for i, (_, v) in enumerate(data)}
    f = [Factor("L", ["a", "b"], type="ordinal"), Factor("T", ["8", "9", "10"], type="ordinal")]
    (t,) = _compute_ordinal_trends(runs, y, f, ["L", "T"], "y")
    assert (t.factor_name, t.linear_ss) == ("T", pytest.approx(49.0))


class TestOrdinalTrendEdges:
    """One run at each of T = 8, 9, 10."""

    def _trend(self, y, **kw):
        from doe.analysis import _compute_ordinal_trends
        from doe.models import ExperimentRun
        runs = [ExperimentRun(i + 1, 1, {"T": t}) for i, t in enumerate(["8", "9", "10"])]
        f = [Factor("T", ["8", "9", "10"], type="ordinal")]
        (t,) = _compute_ordinal_trends(runs, dict(zip((1, 2, 3), y)), f, ["T"], "y", **kw)
        return t

    def test_a_flat_response_explains_nothing(self):
        """The level means are equal: no between-levels SS, so both R² are 0."""
        t = self._trend([5.0, 5.0, 5.0])
        assert (t.linear_ss, t.r_squared_linear, t.r_squared_quadratic) == (0.0, 0.0, 0.0)

    def test_a_between_levels_ss_below_one_still_gives_r_squared(self):
        """Means 0, 0.1, 0.3 (mean 2/15): SS 7/150. Linear contrast -1, 0, 1:
        0.3^2 / 2 = 0.045 = 27/600, so R² linear 27/28; with the quadratic,
        three levels are fitted exactly: 1."""
        t = self._trend([0.0, 0.1, 0.3])
        assert t.r_squared_linear == pytest.approx(27 / 28, rel=1e-12)
        assert t.r_squared_quadratic == pytest.approx(1.0, rel=1e-12)

    def test_no_error_df_means_no_f_test(self):
        """An error MS on 0 df gives no F (and no p) at all."""
        t = self._trend([0.0, 0.1, 0.3], ms_error=2.0, df_error=0)
        assert (t.linear_f_value, t.linear_p_value, t.quadratic_f_value,
                t.quadratic_p_value) == (None, None, None, None)


def _write_results(folder, values, name="y"):
    """run_<id>.json files, numbered from 1, holding one response each."""
    folder.mkdir(parents=True, exist_ok=True)
    for i, v in enumerate(values, start=1):
        (folder / f"run_{i}.json").write_text(json.dumps({name: v}))


def _ab_matrix(reps=3, operation="full_factorial", metadata=None):
    """A 2^2 factorial in A and B (0 and 10), *reps* times, run ids from 1."""
    from doe.models import DesignMatrix, ExperimentRun
    corners = [("0", "0"), ("10", "0"), ("0", "10"), ("10", "10")] * reps
    runs = [ExperimentRun(i + 1, 1, {"A": a, "B": b}) for i, (a, b) in enumerate(corners)]
    return DesignMatrix(runs, ["A", "B"], operation, dict(metadata or {}))


# y = 10 + 2a + 3b in coded units, with a different small error per run.
_AB_NOISE = [0.3, -0.2, 0.1, -0.4, -0.1, 0.25, -0.3, 0.2, 0.15, -0.05, 0.2, 0.1]
_AB_Y = [10 + 2 * a + 3 * b + e for (a, b), e in zip([(-1, -1), (1, -1), (-1, 1), (1, 1)] * 3,
                                                       _AB_NOISE)]


def _ab_cfg(out_directory="", processed=""):
    from doe.models import DOEConfig, ResponseVar
    return DOEConfig(factors=list(_XY_AB), fixed_factors={}, responses=[ResponseVar("y")],
                     block_count=1, test_script="", operation="full_factorial",
                     processed_directory=processed, out_directory=out_directory)


_XY_AB = [Factor("A", ["0", "10"], "continuous"), Factor("B", ["0", "10"], "continuous")]


class TestAnalyzeEntry:
    """Where analyze reads the results from, and what it keeps of the design."""

    def test_the_config_out_directory_is_read_when_no_folder_is_given(self, tmp_path):
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y)
        report = analyze(_ab_matrix(), _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p")),
                         no_plots=True, fit_rsm=False)
        a = next(e for e in report.results_by_response["y"].effects if e.factor_name == "A")
        assert a.main_effect == pytest.approx(4.0 + (sum(_AB_NOISE[1::2]) - sum(_AB_NOISE[::2])) / 6)

    def test_results_is_the_folder_without_a_config_out_directory(self, tmp_path, monkeypatch):
        from doe.analysis import analyze
        _write_results(tmp_path / "results", _AB_Y)
        monkeypatch.chdir(tmp_path)
        report = analyze(_ab_matrix(), _ab_cfg(processed=str(tmp_path / "p")), no_plots=True,
                         fit_rsm=False)
        assert set(report.results_by_response) == {"y"}

    def test_excluding_every_run_is_refused(self, tmp_path):
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y[:4])
        with pytest.raises(ValueError, match=r"^exclude_run_ids removed every run; nothing left to "
                                             r"analyse\.$"):
            analyze(_ab_matrix(reps=1), _ab_cfg(str(tmp_path / "res")), no_plots=True,
                    exclude_run_ids=[1, 2, 3, 4])

    def test_excluding_a_run_keeps_the_design_type_for_the_alias_table(self, tmp_path):
        """A 2^(3-1) fraction with C = AB, twice: with run 8 left out it is
        still a fractional factorial, so C is still reported aliased with A*B."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix, ExperimentRun
        half = [("0", "0", "10"), ("10", "0", "0"), ("0", "10", "0"), ("10", "10", "10")] * 2
        runs = [ExperimentRun(i + 1, 1, dict(zip("ABC", v))) for i, v in enumerate(half)]
        matrix = DesignMatrix(runs, ["A", "B", "C"], "fractional_factorial", {})
        cfg = _ab_cfg(str(tmp_path / "res"))
        cfg.factors = [Factor(n, ["0", "10"], "continuous") for n in "ABC"]
        _write_results(tmp_path / "res", [1.0, 4.0, 2.0, 7.0, 1.2, 3.8, 2.1, 7.1])
        alias = analyze(matrix, cfg, no_plots=True, fit_rsm=False,
                        exclude_run_ids=[8]).alias_structure
        assert alias is not None and alias.design_type == "fractional_factorial"

    def test_a_seed_that_is_not_a_whole_number_gives_the_default_folds(self, tmp_path):
        """A hand-edited design whose seed is text: the folds are drawn with
        rsm.CV_DEFAULT_SEED, as for a design with no seed."""
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y)
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))

        def cv(metadata):
            report = analyze(_ab_matrix(metadata=metadata), cfg, no_plots=True, cv_folds=3)
            return report.results_by_response["y"].cross_validation

        from doe.rsm import CV_DEFAULT_SEED
        default = cv({})
        assert (default.k, default.seed) == (3, CV_DEFAULT_SEED)
        assert cv({"seed": 7}).folds != default.folds  # the seed draws the folds
        assert cv({"seed": "7"}) == default


class TestAnalyzeResponses:
    """How analyze reads each response and which factor order it keeps."""

    def test_an_unknown_factor_filter_names_the_known_ones(self, tmp_path):
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y)
        with pytest.raises(ValueError, match=r"^Unknown factor\(s\): Z, W\. Available factors: A, B$"):
            analyze(_ab_matrix(), _ab_cfg(str(tmp_path / "res")), no_plots=True,
                    filter_factors=["A", "Z", "W"])

    def test_a_value_that_is_not_a_number_names_its_file(self, tmp_path):
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y[:2] + ["abc"] + _AB_Y[3:])
        path = tmp_path / "res" / "run_3.json"
        with pytest.raises(ValueError, match=rf"^Invalid value for response 'y' in '{path}': 'abc'\."):
            analyze(_ab_matrix(), _ab_cfg(str(tmp_path / "res")), no_plots=True)

    def test_runs_missing_a_response_are_named_and_left_out(self, tmp_path, capsys):
        """Run 3 has no y: the warning names it, and A's effect comes from
        the other 11 runs (A high: runs 2, 4, ..., 12; low: 1, 5, 7, 9, 11)."""
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y)
        (tmp_path / "res" / "run_3.json").write_text(json.dumps({"other": 1.0}))
        report = analyze(_ab_matrix(), _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p")),
                         no_plots=True, fit_rsm=False)
        assert ("Warning: response 'y' missing in result files for run IDs: [3]. Those runs "
                "will be excluded.") in capsys.readouterr().out
        low = [y for i, y in enumerate(_AB_Y) if i % 2 == 0 and i != 2]
        high = _AB_Y[1::2]
        a = next(e for e in report.results_by_response["y"].effects if e.factor_name == "A")
        assert a.main_effect == pytest.approx(sum(high) / 6 - sum(low) / 5)

    def test_a_response_with_no_data_does_not_stop_the_ones_after_it(self, tmp_path, capsys):
        from doe.analysis import analyze
        from doe.models import ResponseVar
        _write_results(tmp_path / "res", _AB_Y)
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.responses = [ResponseVar("z"), ResponseVar("y")]
        report = analyze(_ab_matrix(), cfg, no_plots=True, fit_rsm=False)
        assert list(report.results_by_response) == ["y"]
        assert "Warning: no data found for response 'z', skipping." in capsys.readouterr().out

    def test_no_plots_leaves_empty_plot_paths(self, tmp_path):
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y)
        report = analyze(_ab_matrix(), _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p")),
                         no_plots=True, fit_rsm=False)
        assert report.ordinal_trend_plot_paths == {}
        assert report.knee_point_plot_paths == {}

    def test_a_categorical_factor_keeps_its_declared_level_order(self, tmp_path):
        """B's levels are declared "low", "high": the summary lists low
        first, and A*B's sign is taken with low as B's first level
        (concordant runs: A 0 with B low, A 10 with B high)."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix, ExperimentRun
        base = _ab_matrix()
        runs = [ExperimentRun(r.run_id, 1, {"A": r.factor_values["A"],
                                            "B": "low" if r.factor_values["B"] == "0" else "high"})
                for r in base.runs]
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.factors = [_XY_AB[0], Factor("B", ["low", "high"], "categorical")]
        y = [v + (1.0 if i % 4 in (0, 3) else -1.0) for i, v in enumerate(_AB_Y)]  # +2 for AB
        _write_results(tmp_path / "res", y)
        analysis = analyze(DesignMatrix(runs, ["A", "B"], "full_factorial", {}), cfg,
                           no_plots=True, fit_rsm=False).results_by_response["y"]
        assert list(analysis.summary_stats["B"]) == ["low", "high"]
        [ab] = analysis.interactions
        concordant = [v for i, v in enumerate(y) if i % 4 in (0, 3)]
        discordant = [v for i, v in enumerate(y) if i % 4 in (1, 2)]
        assert ab.interaction_effect == pytest.approx(sum(concordant) / 6 - sum(discordant) / 6)
        assert ab.interaction_effect > 1.5


def _t_matrix(levels, extra=None):
    """Runs at the given T levels (and other factors' values), ids from 1."""
    from doe.models import DesignMatrix, ExperimentRun
    extra = extra or [{} for _ in levels]
    runs = [ExperimentRun(i + 1, 1, {"T": t, **x}) for i, (t, x) in enumerate(zip(levels, extra))]
    return DesignMatrix(runs, list(runs[0].factor_values), "full_factorial", {})


class TestAnalyzeOrdinalTrends:
    """The trend tests analyze makes for an ordinal factor, and the error
    it tests them against."""

    def test_trends_are_tested_against_the_anova_residual(self, tmp_path):
        """T = 8, 9, 10 twice: y 1, 3 | 3, 5 | 8, 10. Within levels SS 6 on
        3 df: MS 2. Linear SS 49 (F 24.5), quadratic SS 3 (F 1.5)."""
        from doe.analysis import analyze
        _write_results(tmp_path / "res", [1, 3, 3, 5, 8, 10])
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.factors = [Factor("T", ["8", "9", "10"], "ordinal")]
        analysis = analyze(_t_matrix(["8", "8", "9", "9", "10", "10"]), cfg, no_plots=True,
                           fit_rsm=False).results_by_response["y"]
        assert (analysis.anova_table.error_row.df, analysis.anova_table.error_row.ms) == (
            3, pytest.approx(2.0))
        [t] = analysis.ordinal_trends
        assert (t.factor_name, t.response_name) == ("T", "y")
        assert (t.linear_f_value, t.quadratic_f_value) == (pytest.approx(24.5), pytest.approx(1.5))

    def test_no_anova_with_as_many_factors_as_runs_and_no_f_tests(self, tmp_path):
        """Three runs, three factors: no ANOVA, so T's trends (y 1, 4, 2:
        linear SS (2 - 1)^2 / 2 = 0.5) have no error to be tested against,
        and get no F."""
        from doe.analysis import analyze
        _write_results(tmp_path / "res", [1.0, 4.0, 2.0])
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.factors = [Factor("T", ["1", "2", "3"], "ordinal")] + list(_XY_AB)
        matrix = _t_matrix(["1", "2", "3"], [{"A": "0", "B": "0"}, {"A": "10", "B": "0"},
                                             {"A": "0", "B": "10"}])
        analysis = analyze(matrix, cfg, no_plots=True, fit_rsm=False).results_by_response["y"]
        assert analysis.anova_table is None
        [t] = analysis.ordinal_trends
        assert (t.linear_ss, t.linear_f_value, t.quadratic_f_value) == (pytest.approx(0.5), None, None)


class TestAnalyzeFits:
    """The Scheffé fit, the cross-validation and the achieved power analyze
    reports, and when it reports none."""

    def test_a_mixture_gets_the_scheffe_form_its_runs_support(self, tmp_path):
        """A {3, 2} simplex lattice has 6 runs, as many as the quadratic
        form's terms, so the linear form is fitted, named for its response."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix, ExperimentRun
        points = [("1", "0", "0"), ("0", "1", "0"), ("0", "0", "1"),
                  ("0.5", "0.5", "0"), ("0.5", "0", "0.5"), ("0", "0.5", "0.5")]
        runs = [ExperimentRun(i + 1, 1, dict(zip(("x1", "x2", "x3"), p))) for i, p in enumerate(points)]
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.operation = "mixture_simplex_lattice"
        cfg.factors = [Factor(n, ["0", "1"], "continuous") for n in ("x1", "x2", "x3")]
        _write_results(tmp_path / "res", [10.0, 20.0, 30.0, 17.0, 20.0, 25.0])
        scheffe = analyze(DesignMatrix(runs, ["x1", "x2", "x3"], cfg.operation, {}), cfg,
                          no_plots=True).results_by_response["y"].scheffe_model
        assert (scheffe.response_name, scheffe.model_form, scheffe.n_parameters) == ("y", "linear", 3)

    def test_no_scheffe_fit_for_a_design_that_is_not_a_mixture(self, tmp_path):
        from doe.analysis import analyze
        _write_results(tmp_path / "res", _AB_Y)
        report = analyze(_ab_matrix(), _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p")),
                         no_plots=True, fit_rsm=False)
        assert report.results_by_response["y"].scheffe_model is None

    def test_too_few_runs_for_adequacy_still_name_the_linear_model_for_cv(self, tmp_path):
        """A 2^(3-1) fraction: four runs for a linear model with four
        parameters. No adequacy figures (no residual df), and the
        cross-validation, skipped, is of the linear model."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix, ExperimentRun
        half = [("0", "0", "10"), ("10", "0", "0"), ("0", "10", "0"), ("10", "10", "10")]
        runs = [ExperimentRun(i + 1, 1, dict(zip("ABC", v))) for i, v in enumerate(half)]
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.factors = [Factor(n, ["0", "10"], "continuous") for n in "ABC"]
        _write_results(tmp_path / "res", [1.0, 4.0, 2.0, 7.0])
        analysis = analyze(DesignMatrix(runs, ["A", "B", "C"], "fractional_factorial", {}), cfg,
                           no_plots=True).results_by_response["y"]
        assert analysis.model_adequacy is None
        assert analysis.cross_validation.model_type == "linear"
        assert analysis.cross_validation.notes == [
            "Skipped: training fold size 3 <= parameters 4. Use --no-rsm or supply more runs."]

    def test_no_achieved_power_without_subplot_error_df(self, tmp_path):
        """An unreplicated 2 x 2 split plot (H hard to change, two whole
        plots of two runs): every df is taken by H, S and H*S, so there is
        no Subplot Error to compute power from."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix, ExperimentRun
        cells = [(1, "0", "0"), (1, "0", "10"), (2, "10", "0"), (2, "10", "10")]
        runs = [ExperimentRun(i + 1, 1, {"H": h, "S": s}, whole_plot_id=wp)
                for i, (wp, h, s) in enumerate(cells)]
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.operation = "split_plot"
        cfg.factors = [Factor("H", ["0", "10"], "continuous", role="whole_plot"),
                       Factor("S", ["0", "10"], "continuous")]
        _write_results(tmp_path / "res", [1.0, 3.0, 4.0, 9.0])
        analysis = analyze(DesignMatrix(runs, ["H", "S"], "split_plot", {}), cfg, no_plots=True,
                           fit_rsm=False).results_by_response["y"]
        assert (analysis.anova_table.error_method, analysis.anova_table.error_row.df) == (
            "split_plot", 0)
        assert analysis.achieved_power is None


class TestAnalyzeOutputs:
    """What analyze names and where it writes its plots."""

    def test_plots_go_to_the_processed_folder_named_for_the_response(self, tmp_path, capsys):
        """A response named "a/b c": "/" and " " become "_" in each file
        name, and every plot is written under the processed folder."""
        from doe.analysis import analyze
        from doe.models import ResponseVar
        _write_results(tmp_path / "res", _AB_Y, name="a/b c")
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.responses = [ResponseVar("a/b c", unit="s")]
        report = analyze(_ab_matrix(), cfg)
        assert "  RSM surface: rsm_a_b_c_A_vs_B.png\n" in capsys.readouterr().out
        p = str(tmp_path / "p")
        assert report.results_by_response["a/b c"].response_name == "a/b c"
        paths = {kind: getattr(report, f"{kind}_paths") for kind in (
            "pareto_chart", "effects_plot", "normal_plot", "half_normal_plot", "diagnostics_plot")}
        assert paths == {
            "pareto_chart": {"a/b c": f"{p}/pareto_a_b_c.png"},
            "effects_plot": {"a/b c": f"{p}/main_effects_a_b_c.png"},
            "normal_plot": {"a/b c": f"{p}/normal_effects_a_b_c.png"},
            "half_normal_plot": {"a/b c": f"{p}/half_normal_effects_a_b_c.png"},
            "diagnostics_plot": {"a/b c": f"{p}/diagnostics_a_b_c.png"},
        }
        # the five, and the response surface over A and B
        assert sorted(os.listdir(p)) == [
            "diagnostics_a_b_c.png", "half_normal_effects_a_b_c.png", "main_effects_a_b_c.png",
            "normal_effects_a_b_c.png", "pareto_a_b_c.png", "rsm_a_b_c_A_vs_B.png"]

    def test_signal_to_noise_levels_keep_the_declared_order(self, tmp_path):
        """B's levels are declared "low", "high": the S/N response table
        lists low first."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix, ExperimentRun, ResponseVar
        runs = [ExperimentRun(r.run_id, 1, {"A": r.factor_values["A"],
                                            "B": "low" if r.factor_values["B"] == "0" else "high"})
                for r in _ab_matrix().runs]
        cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
        cfg.factors = [_XY_AB[0], Factor("B", ["low", "high"], "categorical")]
        cfg.responses = [ResponseVar("y", sn_ratio="larger_the_better")]
        _write_results(tmp_path / "res", _AB_Y)
        sn = analyze(DesignMatrix(runs, ["A", "B"], "full_factorial", {}), cfg, no_plots=True,
                     fit_rsm=False).results_by_response["y"].signal_to_noise
        b = next(e for e in sn.effects if e.factor_name == "B")
        assert list(b.level_means) == ["low", "high"]


def _half_fraction():
    """A 2^(3-1) fraction in A, B, C (0 and 10) with C = AB, run ids 1-4."""
    from doe.models import DesignMatrix, ExperimentRun
    half = [("0", "0", "10"), ("10", "0", "0"), ("0", "10", "0"), ("10", "10", "10")]
    runs = [ExperimentRun(i + 1, 1, dict(zip("ABC", v))) for i, v in enumerate(half)]
    return DesignMatrix(runs, ["A", "B", "C"], "fractional_factorial", {})


def _abc_cfg(tmp_path):
    cfg = _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p"))
    cfg.factors = [Factor(n, ["0", "10"], "continuous") for n in "ABC"]
    return cfg


class TestAnalyzeDiagnosticsAndAliases:
    def test_a_linear_diagnostics_plot_when_there_are_no_adequacy_figures(self, tmp_path):
        """The half fraction fits its linear model exactly (four runs, four
        parameters): no adequacy figures, but its four residuals are still
        drawn, as the linear model's."""
        from doe.analysis import analyze
        _write_results(tmp_path / "res", [1.0, 4.0, 2.0, 7.0])
        report = analyze(_half_fraction(), _abc_cfg(tmp_path))
        assert report.results_by_response["y"].model_adequacy is None
        assert report.diagnostics_plot_paths == {"y": str(tmp_path / "p" / "diagnostics_y.png")}

    @pytest.mark.parametrize("n_runs, drawn", [(2, False), (3, True)])
    def test_diagnostics_are_drawn_from_three_runs(self, tmp_path, n_runs, drawn):
        """Two runs of A alone, or three of the 2 x 2 in A and B."""
        from doe.analysis import analyze
        from doe.models import DesignMatrix
        _write_results(tmp_path / "res", _AB_Y[:n_runs])
        matrix = DesignMatrix(_ab_matrix(reps=1).runs[:n_runs], ["A", "B"], "full_factorial", {})
        report = analyze(matrix, _ab_cfg(str(tmp_path / "res"), str(tmp_path / "p")),
                         filter_factors=["A"] if n_runs == 2 else None)
        assert bool(report.diagnostics_plot_paths) is drawn

    def test_the_alias_table_covers_only_the_factors_analysed(self, tmp_path):
        """With C filtered out, A and B of the half fraction are aliased
        with nothing among themselves; with all three, each main effect is
        aliased with the other two's interaction."""
        from doe.analysis import analyze
        _write_results(tmp_path / "res", [1.0, 4.0, 2.0, 7.0])
        alias = analyze(_half_fraction(), _abc_cfg(tmp_path), no_plots=True, fit_rsm=False,
                        filter_factors=["A", "B"]).alias_structure
        assert [(e.effect, e.aliased_with) for e in alias.main_effects] == [("A", []), ("B", [])]
        alias = analyze(_half_fraction(), _abc_cfg(tmp_path), no_plots=True,
                        fit_rsm=False).alias_structure
        assert [(e.effect, e.aliased_with) for e in alias.main_effects] == [
            ("A", [("B*C", 1.0)]), ("B", [("A*C", 1.0)]), ("C", [("A*B", 1.0)])]


def test_main_effect_se_on_one_df():
    """A: low 1, 3 (mean 2, SS 2), high 6 (n 1): pooled variance 2 / 1 on
    one df, SE sqrt(2) * sqrt(1/2 + 1) = sqrt(3); effect 4, CI 4 -+
    t(0.975; 1) sqrt(3)."""
    from scipy.stats import t as t_dist

    from doe.analysis import _compute_main_effects
    runs = _cv_runs([(0, 0), (0, 0), (10, 0)])
    [a, b] = _compute_main_effects(runs, {1: 1.0, 2: 3.0, 3: 6.0}, ["A", "B"])
    assert (a.factor_name, a.main_effect, b.factor_name) == ("A", 4.0, "B")
    assert a.std_error == pytest.approx(3 ** 0.5, rel=1e-12)
    half = t_dist.ppf(0.975, 1) * 3 ** 0.5
    assert (a.ci_low, a.ci_high) == (pytest.approx(4 - half), pytest.approx(4 + half))


class TestAliasNotes:
    def _alias(self, rows, names="ABC"):
        from doe.aliasing import compute_alias_structure
        from doe.models import DesignMatrix, ExperimentRun
        runs = [ExperimentRun(i + 1, 1, dict(zip(names, r))) for i, r in enumerate(rows)]
        return compute_alias_structure(DesignMatrix(runs, list(names), "fractional_factorial", {}))

    def test_a_full_factorial_less_one_run_is_irregular_but_estimable(self):
        """2^3 without its last run: effects are partially aliased, but the
        seven runs still estimate the seven terms, so only the first note."""
        rows = [(a, b, c) for c in "01" for b in "01" for a in "01"][:7]
        alias = self._alias(rows)
        assert alias.resolution is None
        assert len(alias.notes) == 1 and alias.notes[0].startswith("Not a regular fraction")

    def test_two_identical_columns_are_resolution_two(self):
        alias = self._alias([("0", "0"), ("1", "1"), ("0", "0"), ("1", "1")], names="AB")
        assert alias.resolution == 2
        assert alias.notes == ["Resolution II: some main effects are aliased with each other, "
                               "so they cannot be told apart."]


def test_a_square_the_runs_barely_estimate_is_pooled():
    """A at coded -1, -0.98, 1, 1 (levels 0, 0.1, 10, 10): what A^2 adds
    to the intercept and A is one direction of size 0.028, below
    CURVATURE_TOL * sqrt(4) = 0.04, so A^2 is not estimated: it is pooled,
    its coefficient is 0, and the straight line is fitted to the four runs
    (y 1, 2, 4, 5)."""
    import numpy as np

    from doe.rsm import _fit_columns
    x = np.array([-1.0, -0.98, 1.0, 1.0])
    X = np.column_stack([np.ones(4), x, x ** 2])
    y = np.array([1.0, 2.0, 4.0, 5.0])
    beta, X_fit, pooled, curvature_df = _fit_columns(X, ["intercept", "A", "A^2"], y)
    line = np.linalg.lstsq(X[:, :2], y, rcond=None)[0]
    assert (pooled, curvature_df, X_fit.shape) == (["A^2"], 0, (4, 2))
    assert beta == pytest.approx([line[0], line[1], 0.0], abs=1e-12)


class TestFitRsmEdges:
    def test_no_runs_with_data_give_the_empty_model(self):
        from doe.rsm import fit_rsm
        model = fit_rsm(_cv_runs([(-1, -1), (1, 1)]), {}, ["A", "B"], list(_XY_AB))
        assert model == RSMModel(response_name="", coefficients={"intercept": 0.0}, r_squared=0.0,
                                 adj_r_squared=0.0, predicted_optimum={}, predicted_value=0.0)

    def test_a_flat_response_has_r_squared_zero(self):
        from doe.rsm import fit_rsm
        runs = _cv_runs([(0, 0), (10, 0), (0, 10), (10, 10), (0, 0)])
        model = fit_rsm(runs, {i: 3.0 for i in range(1, 6)}, ["A", "B"], list(_XY_AB))
        assert (model.response_name, model.r_squared, model.adj_r_squared) == ("", 0.0, 0.0)
        assert model.diagnostics.predicted_r_squared == 0.0

    def test_r_squared_with_a_total_ss_below_one(self):
        """y 0, 0.2, 0.3, 0.5, 0.1 on the 2^2 and a repeat of (0, 0): SS
        about the mean 0.22 is 0.148; the plane leaves residuals -3, -1, -1,
        1, 4 (sevenths of 0.1), SS 0.28 / 49 = 0.04 / 7. R² 1 - (0.04/7) /
        0.148 and, on 5 - 2 - 1 = 2 residual df, adjusted
        1 - (0.04/7/2) / (0.148/4)."""
        from doe.rsm import fit_rsm
        runs = _cv_runs([(0, 0), (10, 0), (0, 10), (10, 10), (0, 0)])
        y = {1: 0.0, 2: 0.2, 3: 0.3, 4: 0.5, 5: 0.1}
        model = fit_rsm(runs, y, ["A", "B"], list(_XY_AB))
        assert model.r_squared == pytest.approx(1 - (0.04 / 7) / 0.148, rel=1e-9)
        assert model.adj_r_squared == pytest.approx(1 - (0.04 / 7 / 2) / (0.148 / 4), rel=1e-9)
        # Leverages 3/7 at the repeated corner and 5/7 elsewhere: PRESS
        # residuals -0.075, -0.05, -0.05, 0.05, 0.1, PRESS 0.023125.
        assert model.diagnostics.predicted_r_squared == pytest.approx(1 - 0.023125 / 0.148,
                                                                      rel=1e-9)

    def test_no_feasible_run_leaves_no_optimum(self):
        from doe.rsm import fit_rsm
        runs = _cv_runs([(0, 0), (10, 0), (0, 10), (10, 10), (0, 0)])
        model = fit_rsm(runs, {1: 0.0, 2: 0.2, 3: 0.3, 4: 0.5, 5: 0.1}, ["A", "B"], list(_XY_AB),
                        feasible=lambda values: False)
        assert model.predicted_optimum == {}
        assert math.isnan(model.predicted_value)

    def test_a_saturated_fit_reports_r_squared_as_adjusted(self):
        """Three runs, three parameters: no residual df, so adjusted R² is
        R², here 1 (an exact fit)."""
        from doe.rsm import fit_rsm
        runs = _cv_runs([(0, 0), (10, 0), (0, 10)])
        model = fit_rsm(runs, {1: 1.0, 2: 4.0, 3: 2.0}, ["A", "B"], list(_XY_AB))
        assert (model.r_squared, model.adj_r_squared) == (pytest.approx(1.0), pytest.approx(1.0))


def _size_cfg(operation, levels, **settings):
    """A config of continuous factors with the given levels, for _check_size."""
    from doe.models import DOEConfig, ResponseVar
    factors = [Factor(f"F{i}", lv, "continuous") for i, lv in enumerate(levels)]
    settings.setdefault("block_count", 1)
    return DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar("y")],
                     test_script="", operation=operation, processed_directory="",
                     out_directory="", **settings)


def _ten(n):
    return [[str(v) for v in range(10)] for _ in range(n)]


class TestCheckSize:
    """The run counts _check_size works out before it refuses a design
    (more than 100,000 runs)."""

    def _refused(self, cfg, total):
        from doe.design import _check_size
        with pytest.raises(ValueError, match=rf"^This {cfg.operation} design would have {total} runs, "):
            _check_size(cfg)

    def test_a_split_plot_counts_each_whole_plot_replicate(self):
        """10^5 settings, three replicates of each whole plot: 300,000."""
        self._refused(_size_cfg("split_plot", _ten(5), whole_plot_replicates=3), "300,000")

    def test_a_split_plot_with_one_replicate_counts_its_settings_once(self):
        self._refused(_size_cfg("split_plot", _ten(5) + [["0", "1"]]), "200,000")

    def test_a_sweep_takes_sweep_points(self):
        """Ten points on each of six factors: 10^6."""
        self._refused(_size_cfg("linear_sweep", [["0", "1"]] * 6, sweep_points=10), "1,000,000")

    def test_a_sweep_without_sweep_points_takes_lhs_samples(self):
        self._refused(_size_cfg("linear_sweep", [["0", "1"]] * 6, lhs_samples=10), "1,000,000")

    def test_a_sweep_with_neither_takes_eight_points(self):
        """8^6 = 262,144."""
        self._refused(_size_cfg("linear_sweep", [["0", "1"]] * 6), "262,144")

    @pytest.mark.parametrize("setting", ["sweep_points", "lhs_samples"])
    def test_one_sweep_point_is_one_point(self, setting):
        """One point per factor: one run, nothing to refuse (eight per factor
        would be 262,144)."""
        from doe.design import _check_size
        _check_size(_size_cfg("linear_sweep", [["0", "1"]] * 6, **{setting: 1}))

    def test_a_central_composite_counts_corners_axial_and_centre_runs(self):
        """17 factors: 2^17 + 2 * 17 + 8 = 131,114."""
        self._refused(_size_cfg("central_composite", [["0", "1"]] * 17), "131,114")


class TestCheckSizeOthers:
    _refused = TestCheckSize._refused

    def test_a_simplex_centroid_has_every_nonempty_blend(self):
        """17 components: 2^17 - 1 = 131,071 blends."""
        self._refused(_size_cfg("mixture_simplex_centroid", [["0", "1"]] * 17), "131,071")

    def test_a_resolution_three_fraction_starts_at_the_griesmer_bound(self):
        """Eight factors at Resolution III: 3 + 2 + 1 + 1 + 1 = 8 columns
        for p = 5 generators, so 2^(8 - 5) = 8 runs, in 13,000 blocks."""
        self._refused(_size_cfg("fractional_factorial", [["0", "1"]] * 8, min_resolution=3,
                                block_count=13_000), "104,000")

    def test_a_fraction_with_no_resolution_and_other_designs_count_k_plus_one(self):
        """Five factors: at least six runs, in 20,000 blocks."""
        self._refused(_size_cfg("fractional_factorial", [["0", "1"]] * 5, block_count=20_000),
                      "120,000")
        self._refused(_size_cfg("plackett_burman", [["0", "1"]] * 5, block_count=20_000), "120,000")

    def test_a_latin_hypercube_asking_a_resolution_counts_its_samples(self):
        self._refused(_size_cfg("latin_hypercube", [["0", "1"]] * 2, lhs_samples=200_000,
                                min_resolution=3), "200,000")


class TestCheckSizeMessage:
    def test_exactly_the_limit_is_built(self):
        from doe.design import _check_size
        _check_size(_size_cfg("full_factorial", _ten(5)))  # 10^5 = 100,000 runs

    def test_a_fraction_is_told_to_lower_its_resolution(self):
        from doe.design import _check_size
        with pytest.raises(ValueError) as err:
            _check_size(_size_cfg("fractional_factorial", [["0", "1"]] * 8, min_resolution=3,
                                  block_count=13_000))
        assert str(err.value) == (
            "This fractional_factorial design would have 104,000 runs, more than doe builds "
            "(100,000). Ask for a lower min_resolution, or use fewer factors, blocks or "
            "replicates.")

    def test_other_designs_are_pointed_to_ones_that_grow_more_slowly(self):
        from doe.design import _check_size
        with pytest.raises(ValueError) as err:
            _check_size(_size_cfg("full_factorial", _ten(5) + [["0", "1"]]))
        assert str(err.value) == (
            "This full_factorial design would have 200,000 runs, more than doe builds "
            "(100,000). Use fewer factors, levels, blocks or replicates, or a design that "
            "grows more slowly (fractional_factorial, plackett_burman, latin_hypercube, "
            "d_optimal).")


def test_d_optimal_candidates_are_three_per_range_and_each_level_otherwise():
    """Six two-level numeric ranges (3 candidates each: low, middle, high),
    a categorical factor of 4 levels, an ordinal of 5 (not a range: all 5)
    and an ordinal range 0-10 (3): 3^6 * 4 * 5 * 3 = 43,740 candidates for
    20 runs, more than doe searches (120,000 candidates x runs)."""
    from doe.design import _check_size
    cfg = _size_cfg("d_optimal", [["0", "1"]] * 6, lhs_samples=20)
    cfg.factors += [Factor("C", ["a", "b", "c", "d"], "categorical"),
                    Factor("O5", ["1", "2", "3", "4", "5"], "ordinal"),
                    Factor("O2", ["0", "10"], "ordinal")]
    with pytest.raises(ValueError, match=r"^A d_optimal design here searches 43,740 candidate "
                                         r"points for 20 runs, too many"):
        _check_size(cfg)


class TestDOptimalWork:
    def _refused(self, cfg, candidates, runs):
        from doe.design import _check_size
        with pytest.raises(ValueError, match=rf"^A d_optimal design here searches {candidates} "
                                             rf"candidate points for {runs} runs, too many"):
            _check_size(cfg)

    def test_the_default_run_count_is_twice_the_columns(self):
        """11 ranges: 3^11 = 177,147 candidates; 11 columns, so
        max(11 + 2, 2 * 11) = 22 runs."""
        self._refused(_size_cfg("d_optimal", [["0", "1"]] * 11), "177,147", 22)

    def test_one_sample_is_one_run(self):
        self._refused(_size_cfg("d_optimal", [["0", "1"]] * 11, lhs_samples=1), "177,147", 1)

    def test_as_many_runs_as_candidates_is_no_search(self):
        """3^6 = 729 candidates for 729 runs: every candidate is a run, so
        there is nothing to search, however large 729 x 729 is."""
        from doe.design import _check_size
        _check_size(_size_cfg("d_optimal", [["0", "1"]] * 6, lhs_samples=729))


def test_d_optimal_work_of_exactly_the_limit_is_searched():
    """Two categorical factors of 20 levels: 400 candidates for 300 runs,
    400 x 300 = 120,000, the most doe searches."""
    from doe.design import _check_size
    cfg = _size_cfg("d_optimal", [], lhs_samples=300)
    cfg.factors = [Factor(n, [str(v) for v in range(20)], "categorical") for n in "PQ"]
    _check_size(cfg)


class TestGenerateConstraints:
    def test_a_latin_hypercube_is_renumbered_after_its_constraints(self):
        """A latin hypercube is not shuffled afterwards, so generate_design
        itself numbers the runs the constraint leaves 1, 2, ... in order."""
        from doe.design import generate_design
        cfg = _size_cfg("latin_hypercube", [["0", "10"]] * 2, lhs_samples=20,
                        constraints=["F0 + F1 <= 10"])
        runs = generate_design(cfg, seed=3).runs
        assert 0 < len(runs) < 20
        assert [r.run_id for r in runs] == list(range(1, len(runs) + 1))
        assert all(float(r.factor_values["F0"]) + float(r.factor_values["F1"]) <= 10 for r in runs)

    def test_constraints_that_leave_nothing_are_refused(self):
        from doe.design import generate_design
        cfg = _size_cfg("full_factorial", [["0", "10"]] * 2, constraints=["F0 > 100"])
        with pytest.raises(ValueError) as err:
            generate_design(cfg, seed=1)
        assert str(err.value) == ("All generated runs were filtered out by the constraints: "
                                  "['F0 > 100']. Loosen them or remove.")


def test_partial_mode_names_the_missing_runs(tmp_path, capsys):
    from doe.analysis import _load_all_results
    _write_results(tmp_path, _AB_Y)
    (tmp_path / "run_3.json").unlink()
    (tmp_path / "run_7.json").unlink()
    data = _load_all_results(_ab_matrix().runs, str(tmp_path), partial=True)
    assert sorted(data) == [1, 2, 4, 5, 6, 8, 9, 10, 11, 12]
    assert capsys.readouterr().out == "Partial mode: analyzing 10/12 completed runs (missing: 3, 7)\n"


def test_a_many_level_categorical_is_coded_by_its_position():
    """Levels a, b, c, d in the config's order: -1, -1/3, 1/3, 1; a value
    the config does not list takes the first position."""
    from doe.rsm import _encode_factor_value
    f = Factor("C", ["a", "b", "c", "d"], "categorical")
    assert [_encode_factor_value(v, f) for v in "abcd"] == pytest.approx([-1, -1 / 3, 1 / 3, 1])
    assert _encode_factor_value("z", f) == -1.0
