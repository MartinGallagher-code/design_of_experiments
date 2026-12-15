# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-040: hand-checked values for the survivors of the second mutation run.

- ``augment_design``: the keys of the design's metadata, the count of
  dropped runs, how many D-optimal runs are added by default, and the
  message that names every refused star point.
- The split-plot ANOVA with blocks: the block row and its place outside the
  F tests.
- The minimum-aberration catalogue read from the package data, and the
  Resolution VI construction used where it has no design.

docs/mutation-survivors.txt lists the mutants left as equivalent (the run
numbers that are renumbered afterwards, ``clamp=None`` for ``clamp=False``).
"""

import itertools

import pytest
from scipy.stats import f as f_dist

from doe.adaptive import AdaptiveConfig, plan_next_batch
from doe.analysis import _compute_split_plot_anova
from doe.design import _design_resolution, augment_design
from doe.models import ExperimentRun, Factor, ResponseVar
from doe.optimize import multi_objective, recommend

from . import test_mutation_adaptive
from .test_mutation_design import _cfg, _cont, _matrix
from .test_mutation_optimize import _mixture_study


def _square():
    """The 2² factorial in A, B (levels 1 and 3), with seed 5."""
    f = [_cont("A", "1", "3", dtype="float"), _cont("B", "1", "3", dtype="float")]
    m = _matrix(list(itertools.product((1, 3), repeat=2)), "AB")
    m.metadata["seed"] = 5
    return m, f


class TestAugmentMetadata:
    def test_fold_over_metadata(self):
        m, f = _square()
        out = augment_design(m, _cfg(f))
        assert out.metadata == {
            "n_factors": 2, "n_base_runs": 4, "n_augmented_runs": 4,
            "n_infeasible_dropped": 0, "n_blocks": 2, "n_total_runs": 8,
            "augment_type": "fold_over", "warnings": [], "notes": [], "seed": 5}
        # The new block's runs follow the old ones, numbered 5 to 8.
        assert [r.run_id for r in out.runs] == list(range(1, 9))

    def test_dropped_runs_are_counted(self):
        """Centre points at A = B = 2 break 'A < 2': all three are dropped."""
        m, f = _square()
        out = augment_design(m, _cfg(f, constraints=["A < 2"]), "center_points")
        assert out.metadata["n_infeasible_dropped"] == 3
        assert out.metadata["n_augmented_runs"] == 0


class TestDOptimalRunCount:
    def _count(self, n_factors, **kw):
        names = "ABCD"[:n_factors]
        f = [_cont(n, "1", "3", dtype="float") for n in names]
        m = _matrix(list(itertools.product((1, 3), repeat=n_factors)), names)
        out = augment_design(m, _cfg(f, **kw), "d_optimal", seed=1)
        return out.metadata["n_augmented_runs"]

    def test_default_is_four_or_one_more_than_the_factors(self):
        """max(4, k + 1): 4 runs for 2 or 3 factors, 5 for 4."""
        assert self._count(2) == 4
        assert self._count(3) == 4
        assert self._count(4) == 5

    def test_lhs_samples_sets_the_count(self):
        assert self._count(2, lhs_samples=1) == 1


class TestRefusedStarPoints:
    def test_every_refused_point_is_named(self):
        """Levels 1 and 3, rotatable alpha sqrt(2): the low star points,
        2 - sqrt(2) x 1 = 0.586, are above 0 and allowed; at alpha 3 they
        are 2 - 3 = -1, refused for both factors, in one message."""
        m, f = _square()
        with pytest.raises(ValueError) as err:
            augment_design(m, _cfg(f), "star_points", alpha=3)
        assert str(err.value) == (
            "star points at alpha = 3 fall outside the values their factors can "
            "take: A = -1 (must be above 0: its levels are all positive); "
            "B = -1 (must be above 0: its levels are all positive). Use --alpha "
            "face, a smaller --alpha, or --out-of-range clamp or allow")

    def test_a_categorical_factor_is_held(self):
        f = [_cont("A", "1", "3", dtype="float"), Factor("T", ["x", "y"], type="categorical")]
        m = _matrix([(1, "x"), (3, "y")], "AT")
        out = augment_design(m, _cfg(f), "star_points", alpha="face", n_center=0, seed=1)
        assert out.metadata["notes"] == ["T is not starred: held at x"]


class TestSplitPlotBlocks:
    def test_blocks_come_out_of_the_whole_plot_stratum(self):
        """Two blocks, each with one whole plot per W level, split over S:

            block 1: W=9 (5, 7)      W=10 (10, 13)
            block 2: W=9 (6.5, 7.5)  W=10 (10.5, 12.5)

        Mean 9; SS total 60 (7 df).  Plot means 6, 11.5, 7, 11.5: SS plots
        2(9 + 6.25 + 4 + 6.25) = 51 (3 df).  Block means 8.75 and 9.25: SS
        4(.0625 + .0625) = .5.  W means 6.5 and 11.5: SS 4(6.25 + 6.25) = 50.
        Whole-plot error 51 - .5 - 50 = .5 on 1 df: F(W) = 50/.5 = 100 on
        (1, 1) df.  S means 8 and 10: SS 8.  Cell means 5.75, 7.25, 10.25,
        12.75: SS cells 2(10.5625 + 3.0625 + 1.5625 + 14.0625) = 58.5, so
        SS W*S = 58.5 - 50 - 8 = .5.  Subplot error 60 - 51 - 8 - .5 = .5
        on 2 df, MS .25: F(S) = 32, F(W*S) = 2.  The block row has no F.
        """
        factors = [Factor("W", ["9", "10"], role="whole_plot"), Factor("S", ["1", "2"])]
        runs, y = [], {}
        cells = [(1, 1, "9", [5, 7]), (1, 2, "10", [10, 13]),
                 (2, 3, "9", [6.5, 7.5]), (2, 4, "10", [10.5, 12.5])]
        for block, wp, w, ys in cells:
            for s, value in zip(("1", "2"), ys):
                runs.append(ExperimentRun(len(runs) + 1, block, {"W": w, "S": s},
                                          whole_plot_id=wp))
                y[len(runs)] = value
        t = _compute_split_plot_anova(runs, y, ["W", "S"], factors)
        got = [(r.source, r.df, round(r.ss, 9), round(r.ms, 9),
                None if r.f_value is None else round(r.f_value, 9)) for r in t.rows]
        assert got == [("Block", 1, .5, .5, None),
                       ("W (whole-plot)", 1, 50.0, 50.0, 100.0),
                       ("Whole-Plot Error", 1, .5, .5, None),
                       ("S", 1, 8.0, 8.0, 32.0),
                       ("W*S", 1, .5, .5, 2.0)]
        rows = {r.source: r for r in t.rows}
        assert rows["Block"].p_value is None
        assert rows["W (whole-plot)"].p_value == pytest.approx(f_dist.sf(100, 1, 1))
        assert rows["S"].p_value == pytest.approx(f_dist.sf(32, 1, 2))
        assert (t.error_row.df, t.error_row.ss, t.error_row.ms) == (
            2, pytest.approx(.5), pytest.approx(.25))
        assert (t.total_row.df, t.total_row.ss, t.total_row.ms) == (
            7, pytest.approx(60.0), pytest.approx(60 / 7))


class TestCatalogueAndConstruction:
    """DOE-040: the minimum-aberration catalogue is read from the package's
    data, and without it the Resolution VI construction gives the textbook
    smallest fractions."""

    def test_the_catalogue_is_read_from_the_package_data(self, monkeypatch):
        from doe import design
        monkeypatch.setattr(design, "_MA_CATALOGUE", None)
        catalogue = design._ma_catalogue()
        # Montgomery's 2^(5-2): D = AB (columns 1 + 2 = 3), E = AC (1 + 4 = 5).
        assert catalogue["8:5"] == [3, 5]
        assert len(catalogue) == 402
        assert design._ma_catalogue() is catalogue

    @pytest.mark.parametrize("n_factors, runs", [(7, 64), (8, 128), (9, 128)])
    def test_resolution_six_by_construction(self, monkeypatch, n_factors, runs):
        """Resolution VI needs 2^(7-1) (64 runs) for 7 factors and 128 runs
        for 8 and 9 (2^(9-2) is the largest Resolution VI fraction there)."""
        from doe import design
        monkeypatch.setattr(design, "_catalogue_generators", lambda base, n: None)
        m = design._fractional_factorial_matrix(n_factors, 6)
        assert m.shape == (runs, n_factors)
        assert _design_resolution(m) == 6


class TestPlanNextBatchRecords:
    """What ``plan_next_batch`` records about the batch it plans (the study
    of test_mutation_adaptive: A, B in 0..10, five runs)."""

    def test_metadata_and_phase_record(self, tmp_path):
        matrix, cfg = test_mutation_adaptive.TestPlanNextBatch()._study(tmp_path)
        acfg = AdaptiveConfig(strategy="explore", batch_size=3, stopping_max_phases=10)
        new, state = plan_next_batch(matrix, cfg, acfg, seed=4)
        assert new.metadata == {
            "n_factors": 2, "n_base_runs": 3, "n_blocks": 1, "n_total_runs": 3,
            "phase": 1, "strategy": "explore", "n_infeasible_dropped": 0}
        assert state.completed_phases == [{"phase": 1, "n_runs": 3, "strategy": "explore"}]

    def test_a_shortfall_is_reported(self, tmp_path, capsys):
        """A + B <= 0 leaves one feasible setting, (0, 0): of three runs
        asked for, one is kept and two cannot be replaced."""
        matrix, cfg = test_mutation_adaptive.TestPlanNextBatch()._study(tmp_path, constraints=["A + B <= 0"])
        acfg = AdaptiveConfig(strategy="model_guided", batch_size=3, stopping_max_phases=10)
        new, _ = plan_next_batch(matrix, cfg, acfg, seed=4)
        # The note goes to stderr (DOE-034 follow-ups), leaving stdout clean.
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == (
            "Constraints removed 2 proposed run(s) that broke them; 1 feasible run(s) "
            "kept (no feasible replacement found for the other 2).\n")
        assert [r.factor_values for r in new.runs] == [{"A": "0", "B": "0"}]
        assert new.metadata["n_infeasible_dropped"] == 2


class TestMixtureReportEdges:
    def test_lack_of_fit_is_reported(self, tmp_path, capsys):
        """A blend with a cubic term, run twice at four points (the repeats
        0.1 apart): the quadratic Scheffé model misses the cubic, and the
        replicates show it.  The verdict carries the lack-of-fit p-value
        ``scheffe_lack_of_fit_p`` gives (tested by hand in
        test_mutation_optimize)."""
        from doe.mixture import fit_scheffe
        from doe.optimize import scheffe_lack_of_fit_p
        points = [(1, 0), (0, 1), (.5, .5), (.25, .75)] * 2
        noise = [0, 0, 0, 0, .1, -.1, .1, -.1]
        ys = [{"Y": 10 * a + 20 * b + 30 * a * b * (a - b) + e}
              for (a, b), e in zip(points, noise)]
        matrix, cfg = _mixture_study(tmp_path, points, ys, [ResponseVar("Y", "maximize")])
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        runs = matrix.runs
        resp = {r.run_id: y["Y"] for r, y in zip(runs, ys)}
        model = fit_scheffe(runs, resp, ["A", "B"], model_form="quadratic")
        p = scheffe_lack_of_fit_p(model, runs, resp, ["A", "B"])
        assert p < 0.05
        assert f"  Model quality: Significant lack of fit (p={p:.3g}, R² " in out

    def test_mixture_multi_objective_needs_two_responses_with_data(self, tmp_path, capsys):
        points = [(1, 0), (0, 1), (.5, .5)]
        matrix, cfg = _mixture_study(tmp_path, points, [{"Y1": 1.0}, {"Y1": 2.0}, {"Y1": 3.0}],
                                     [ResponseVar("Y1", "maximize"), ResponseVar("Y2", "maximize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == (
            "Warning: no Scheffé model for response 'Y2', skipping.\n"
            "Not enough responses with data for multi-objective optimization.\n")
