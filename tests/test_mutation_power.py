# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-032: assertions that kill mutmut's surviving mutants in ``doe/power.py``.

Each test pins a value worked out by hand, or by an independent route (a
two-level F test is a two-sided t test, so its power is checked with the
non-central t, not the non-central F the module uses).  The mutants the
tests kill are named in each docstring; docs/validation.md lists the ones
left as equivalent.
"""

import math

import pytest
from scipy.optimize import brentq
from scipy.stats import f as f_dist, ncf, nct, t as t_dist

from doe.models import DesignMatrix, ExperimentRun, Factor
from doe.power import (
    _centre_values, achieved_power, estimate_sigma, level_counts,
    main_effects_error_df, mde_for_factor, power_for_factor,
)


def _t_power(df, ncp_sq, alpha=0.05):
    """Power of the two-sided t test: the two-level F test by another route."""
    crit = t_dist.ppf(1 - alpha / 2, df)
    d = math.sqrt(ncp_sq)
    return float(nct.sf(crit, df, d) + nct.cdf(-crit, df, d))


def _run(run_id, block_id=1, **values):
    return ExperimentRun(run_id=run_id, block_id=block_id,
                         factor_values={k: str(v) for k, v in values.items()})


class TestPowerForFactor:
    def test_one_error_df_still_has_power(self):
        """df_error = 1 is a usable test (kills `< 1` -> `<= 1` / `< 2`)."""
        # r = 4, delta = 3, sigma = 1: ncp = 4 * 9 / 2 = 18.
        got = power_for_factor(8, 2, 1, delta=3.0, sigma=1.0)
        assert got == pytest.approx(_t_power(1, 18.0), rel=1e-6)
        assert 0.0 < got < 1.0

    def test_fewer_runs_than_levels_count_one_run_per_level(self):
        """r = max(1, n // k) is 1 when n < k (kills max(2, ...))."""
        # n_runs 1, 2 levels: r = 1, ncp = 1 * 4 / 2 = 2.
        assert power_for_factor(1, 2, 3, delta=2.0, sigma=1.0) == \
            pytest.approx(_t_power(3, 2.0), rel=1e-6)

    def test_runs_per_level_is_a_whole_number(self):
        """r = 5 // 2 = 2, not 2.5 (kills `//` -> `/`)."""
        # ncp = 2 * 1 / 2 = 1.
        assert power_for_factor(5, 2, 3, delta=1.0, sigma=1.0) == \
            pytest.approx(_t_power(3, 1.0), rel=1e-6)


class TestMdeForFactor:
    def _true_mde(self, n_runs, df, sigma, target=0.8, alpha=0.05):
        """The root of power(delta) = target by Brent's method, to 1e-14 sigma.

        Power here is the non-central F of the one-way ANOVA (the t route
        loses precision at 1 df and large non-centrality).
        """
        r = n_runs // 2
        crit = f_dist.ppf(1 - alpha, 1, df)

        def power(d):
            return float(ncf.sf(crit, 1, df, r * d * d / (2 * sigma * sigma)))

        return brentq(lambda d: power(d) - target, 1e-9 * sigma, 100.0 * sigma,
                      xtol=1e-14 * sigma)

    def test_one_error_df_gives_a_finite_mde(self):
        """Kills `df_error < 1` -> `<= 1` / `< 2` in mde_for_factor."""
        got = mde_for_factor(8, 2, 1, sigma=1.0)
        assert math.isfinite(got)
        assert got == pytest.approx(self._true_mde(8, 1, 1.0), abs=1e-5)

    def test_mde_is_accurate_to_a_millionth_of_sigma_at_small_sigma(self):
        """The bisection starts at 0 and stops at 1e-6 sigma.

        Kills lo = 1.0 (the answer is below 1) and the tolerance
        1e-6 / sigma (too loose when sigma is small).
        """
        sigma = 0.001
        got = mde_for_factor(8, 2, 4, sigma=sigma)
        assert got == pytest.approx(self._true_mde(8, 4, sigma), abs=1e-6 * sigma)

    def test_mde_needs_the_search_to_widen(self):
        """2 runs, 1 error df: the MDE is far above 8 sigma.

        Kills `hi *= 2` -> `hi = 2` and `hi /= 2`, which never reach it.
        """
        got = mde_for_factor(2, 2, 1, sigma=1.0)
        want = self._true_mde(2, 1, 1.0)
        assert want > 8.0
        assert got == pytest.approx(want, rel=1e-5)

    def test_alpha_is_used(self):
        """A stricter alpha needs a larger effect (kills alpha dropped)."""
        got = mde_for_factor(8, 2, 4, sigma=1.0, alpha=0.01)
        assert got == pytest.approx(self._true_mde(8, 4, 1.0, alpha=0.01), abs=1e-5)
        assert got > mde_for_factor(8, 2, 4, sigma=1.0)


class TestAchievedPower:
    @staticmethod
    def _matrix(runs):
        return DesignMatrix(runs=runs, factor_names=sorted(runs[0].factor_values),
                            operation="full_factorial")

    def test_error_df_counts_the_levels_the_design_runs(self):
        """The config gives 2 levels, the design runs 3 of A (kills runs=None)."""
        a = Factor("A", ["0", "10"], type="continuous")
        b = Factor("B", ["x", "y"])
        runs = [_run(i + 1, A=av, B=bv)
                for i, (av, bv) in enumerate([(0, "x"), (3, "x"), (10, "x"),
                                              (0, "y"), (3, "y"), (10, "y")])]
        ap = achieved_power(self._matrix(runs), [a, b], residual_ms=1.0, df_error=99)
        # 6 runs - 1 - (3 - 1) - (2 - 1) = 2, not 6 - 1 - 1 - 1 = 3.
        assert ap.df_error == 2

    def test_delta_given_is_used(self):
        """Kills the `delta is not None` test forced to the 2 sigma default."""
        a = Factor("A", ["lo", "hi"])
        runs = [_run(i + 1, A=v) for i, v in enumerate(["lo", "hi"] * 4)]
        ap = achieved_power(self._matrix(runs), [a], residual_ms=4.0, df_error=6, delta=1.0)
        assert ap.delta == 1.0
        # r = 4, ncp = 4 * 1 / (2 * 4) = 0.5.
        assert ap.per_factor[0].power_at_delta == pytest.approx(_t_power(6, 0.5), rel=1e-6)

    def test_a_one_level_factor_does_not_stop_the_others(self):
        """Kills `continue` -> `break` after a one-level factor."""
        k = Factor("K", ["only"])
        a = Factor("A", ["lo", "hi"])
        runs = [_run(i + 1, K="only", A=v) for i, v in enumerate(["lo", "hi"] * 4)]
        ap = achieved_power(self._matrix(runs), [k, a], residual_ms=1.0, df_error=6)
        assert [e.factor_name for e in ap.per_factor] == ["A"]

    def test_alpha_reaches_every_entry(self):
        """alpha = 0.01 is passed to power and MDE, plain and whole-plot.

        Kills each `alpha` argument dropped, `alpha=None` in the summary and
        the MDE called without its target power.
        """
        w = Factor("W", ["lo", "hi"], role="whole_plot")
        a = Factor("A", ["lo", "hi"])
        runs = [_run(i + 1, W=wv, A=av)
                for i, (wv, av) in enumerate([(w_, a_) for w_ in ("lo", "hi")
                                              for a_ in ("lo", "hi")] * 4)]
        ap = achieved_power(self._matrix(runs), [w, a], residual_ms=1.0, df_error=13,
                            delta=1.0, alpha=0.01, whole_plot=("W", 4.0, 2))
        assert ap.alpha == 0.01
        wp, sp = ap.per_factor
        # Whole plot: r = 8, sigma^2 = 4, ncp = 8 / 8 = 1, df 2.
        assert wp.power_at_delta == pytest.approx(_t_power(2, 1.0, alpha=0.01), rel=1e-6)
        assert wp.mde_at_target == pytest.approx(
            mde_for_factor(16, 2, 2, sigma=2.0, target_power=0.8, alpha=0.01), rel=1e-9)
        # Sub plot: r = 8, sigma = 1, ncp = 8 / 2 = 4, df 13.
        assert sp.power_at_delta == pytest.approx(_t_power(13, 4.0, alpha=0.01), rel=1e-6)
        assert sp.mde_at_target == pytest.approx(
            mde_for_factor(16, 2, 13, sigma=1.0, target_power=0.8, alpha=0.01), rel=1e-9)
        assert sp.mde_at_target > 1.0   # not the 5 %-power MDE

    def test_one_whole_plot_df_is_a_test(self):
        """Kills `wp_df < 1` -> `<= 1` / `< 2`."""
        w = Factor("W", ["lo", "hi"], role="whole_plot")
        runs = [_run(i + 1, W=v) for i, v in enumerate(["lo", "hi"] * 4)]
        ap = achieved_power(self._matrix(runs), [w], residual_ms=1.0, df_error=6,
                            delta=2.0, whole_plot=("W", 1.0, 1))
        # r = 4, ncp = 4 * 4 / 2 = 8, df 1.
        assert ap.per_factor[0].power_at_delta == pytest.approx(_t_power(1, 8.0), rel=1e-6)
        assert math.isfinite(ap.per_factor[0].mde_at_target)


class TestCentreValues:
    def test_a_categorical_factor_does_not_stop_the_search(self):
        """Kills the first `continue` -> `break`."""
        c = Factor("C", ["a", "b"])
        a = Factor("A", ["10", "20"], type="continuous")
        assert _centre_values([c, a]) == {"A": 15.0}

    def test_a_non_numeric_continuous_factor_does_not_stop_the_search(self):
        """Kills the `except ValueError: continue` -> `break`."""
        n = Factor("N", ["low", "high"], type="continuous")
        a = Factor("A", ["10", "20"], type="continuous")
        assert _centre_values([n, a]) == {"A": 15.0}


class TestLevelCounts:
    def test_unset_factor_spreads_the_runs_over_the_config_levels(self):
        """2 runs, 2 levels: [1, 1] (kills max(2, ...))."""
        f = Factor("Z", ["p", "q"])
        runs = [_run(1, A=1), _run(2, A=2)]
        assert level_counts(runs, f) == [1, 1]

    def test_unset_factor_count_is_a_whole_number(self):
        """3 runs, 2 levels: [1, 1], not [1.5, 1.5] (kills `//` -> `/`)."""
        f = Factor("Z", ["p", "q"])
        runs = [_run(i, A=i) for i in (1, 2, 3)]
        assert level_counts(runs, f) == [1, 1]

    def test_unset_one_level_factor_takes_every_run(self):
        """4 runs, 1 level: [4] (kills max(2, len(levels)))."""
        f = Factor("Z", ["p"])
        runs = [_run(i, A=i) for i in (1, 2, 3, 4)]
        assert level_counts(runs, f) == [4]


def test_one_level_factor_costs_no_error_df():
    """8 - 1 - 1 - 0 = 6 (kills max(1, levels - 1))."""
    assert main_effects_error_df(8, [Factor("A", ["a", "b"]), Factor("K", ["k"])]) == 6


class TestEstimateSigma:
    def test_one_pure_error_df_is_used(self):
        """One replicated pair: pure error with 1 df (kills `df_pe > 1`)."""
        runs = [_run(1, A="lo"), _run(2, A="lo"), _run(3, A="hi"), _run(4, A="mid")]
        est = estimate_sigma(runs, {1: 10.0, 2: 12.0, 3: 20.0, 4: 15.0}, ["A"])
        # Pair (10, 12): SS = 2, df 1, sigma = sqrt(2).
        assert est.source == "pure error"
        assert est.df == 1
        assert est.sigma == pytest.approx(math.sqrt(2.0))

    def test_levels_of_mixed_types_sort_as_text(self):
        """A factor holding a number and a string still fits (kills key=str dropped)."""
        runs = [ExperimentRun(1, 1, {"A": 1, "B": "u"}), ExperimentRun(2, 1, {"A": "x", "B": "u"}),
                ExperimentRun(3, 1, {"A": 1, "B": "v"}), ExperimentRun(4, 1, {"A": "x", "B": "v"})]
        est = estimate_sigma(runs, {1: 1.0, 2: 3.0, 3: 2.0, 4: 6.0}, ["A", "B"])
        # Additive fit of a 2x2: residual = interaction contrast / 4 per cell,
        # (1 - 3 - 2 + 6) / 4 = 0.5, SSE = 4 * 0.25 = 1, df 1.
        assert est.source == "main-effects residual"
        assert est.df == 1
        assert est.sigma == pytest.approx(1.0)
