# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Hand-checked values for doe.analysis, written to kill the mutants that
survived the DOE-032 mutation run (docs/validation.md): the split-plot
ANOVA's two error strata, worked out by hand from cell means, and the
knee-point search's grouping of the runs by level.
"""

import pytest
from scipy.stats import f as f_dist

from doe import knee
from doe.analysis import _compute_split_plot_anova, _detect_knee_points
from doe.models import ExperimentRun, Factor


def _split_plot(plots):
    """Runs from [(whole plot id, W level, [(S level, y), ...]), ...]."""
    runs, responses = [], {}
    rid = 0
    for wp, w, cells in plots:
        for s, y in cells:
            rid += 1
            runs.append(ExperimentRun(rid, 1, {"W": w, "S": s}, whole_plot_id=wp))
            responses[rid] = y
    return runs, responses


_FACTORS = [Factor("W", ["9", "10"], role="whole_plot"), Factor("S", ["1", "2"])]


def _rows(table):
    return {r.source: r for r in table.rows}


class TestSplitPlotAnova:
    def test_two_strata_by_hand(self):
        # Four whole plots, two per W level, each split over S:
        #   W=9:  (10, 14) and (12, 16)     W=10: (20, 26) and (18, 22)
        # Grand mean 138/8 = 17.25; SS total 199.5 (7 df).
        # Plot means 12, 14, 23, 20: SS plots 2 * 78.75 = 157.5 (3 df).
        # W means 13 and 21.5: SS W = 8 * 4.25^2 = 144.5 (1 df).
        # Whole-plot error 157.5 - 144.5 = 13 on 2 df, MS 6.5; F(W) = 22.23.
        # S means 15 and 19.5: SS S = 8 * 2.25^2 = 40.5.
        # W x S cell means 11, 15, 19, 24: SS cells 185.5, so
        # SS W*S = 185.5 - 144.5 - 40.5 = 0.5.
        # Subplot error 199.5 - 157.5 - 41 = 1 on 7 - 3 - 2 = 2 df, MS 0.5.
        runs, y = _split_plot([
            (1, "9", [("1", 10), ("2", 14)]), (2, "9", [("1", 12), ("2", 16)]),
            (3, "10", [("1", 20), ("2", 26)]), (4, "10", [("1", 18), ("2", 22)]),
        ])
        t = _compute_split_plot_anova(runs, y, ["W", "S"], _FACTORS)
        rows = _rows(t)
        assert list(rows) == ["W (whole-plot)", "Whole-Plot Error", "S", "W*S"]
        w = rows["W (whole-plot)"]
        assert (w.df, w.ss, w.ms) == (1, pytest.approx(144.5), pytest.approx(144.5))
        assert w.f_value == pytest.approx(144.5 / 6.5)
        assert w.p_value == pytest.approx(f_dist.sf(144.5 / 6.5, 1, 2))
        e = rows["Whole-Plot Error"]
        assert (e.df, e.ss, e.ms) == (2, pytest.approx(13.0), pytest.approx(6.5))
        assert e.f_value is None and e.p_value is None
        s = rows["S"]
        assert (s.df, s.ss, s.ms, s.f_value) == (1, pytest.approx(40.5), pytest.approx(40.5),
                                                 pytest.approx(81.0))
        assert s.p_value == pytest.approx(f_dist.sf(81.0, 1, 2))
        ws = rows["W*S"]
        assert (ws.df, ws.ss, ws.ms, ws.f_value) == (1, pytest.approx(0.5), pytest.approx(0.5),
                                                     pytest.approx(1.0))
        assert ws.p_value == pytest.approx(f_dist.sf(1.0, 1, 2))
        assert (t.error_row.source, t.error_row.df) == ("Subplot Error", 2)
        assert (t.error_row.ss, t.error_row.ms) == (pytest.approx(1.0), pytest.approx(0.5))
        assert (t.total_row.source, t.total_row.df) == ("Total", 7)
        assert (t.total_row.ss, t.total_row.ms) == (pytest.approx(199.5), pytest.approx(28.5))

    def test_one_plot_per_level_leaves_no_error(self):
        # W=9: (10, 14), W=10: (20, 26). Mean 17.5, SS total 147. The two
        # plots are the two W levels: SS plots = SS W = 121, whole-plot
        # error 0 on 0 df, so W has no F. S means 15, 20: SS 25; the cells
        # are the runs: SS W*S = 147 - 121 - 25 = 1. Subplot error 0 on 0
        # df: no F anywhere.
        runs, y = _split_plot([(1, "9", [("1", 10), ("2", 14)]),
                               (2, "10", [("1", 20), ("2", 26)])])
        t = _compute_split_plot_anova(runs, y, ["W", "S"], _FACTORS)
        rows = _rows(t)
        e = rows["Whole-Plot Error"]
        assert (e.df, e.ss, e.ms) == (0, 0.0, 0.0)
        assert rows["W (whole-plot)"].f_value is None
        assert rows["W (whole-plot)"].p_value is None
        assert rows["W*S"].ss == pytest.approx(1.0)
        assert all(rows[k].f_value is None for k in ("S", "W*S"))
        assert (t.error_row.df, t.error_row.ss, t.error_row.ms) == (0, 0.0, 0.0)
        assert t.total_row.ms == pytest.approx(49.0)

    def test_three_level_subplot_factor(self):
        # S at three levels in every plot: the W*S row has (2-1)(3-1) = 2
        # df. Every SS row plus both errors adds up to the total.
        cells = {"9": [(10, 12, 17), (11, 14, 16)], "10": [(20, 21, 30), (19, 24, 27)]}
        plots, wp = [], 0
        for w, groups in cells.items():
            for ys in groups:
                wp += 1
                plots.append((wp, w, list(zip(("1", "2", "3"), ys))))
        runs, y = _split_plot(plots)
        factors = [_FACTORS[0], Factor("S", ["1", "2", "3"])]
        t = _compute_split_plot_anova(runs, y, ["W", "S"], factors)
        rows = _rows(t)
        assert rows["S"].df == 2
        assert rows["S"].ms == pytest.approx(rows["S"].ss / 2)
        assert rows["W*S"].df == 2
        assert rows["W*S"].ms == pytest.approx(rows["W*S"].ss / 2)
        assert t.error_row.df == 11 - 3 - 2 - 2
        total = sum(r.ss for r in t.rows) + t.error_row.ss
        assert total == pytest.approx(t.total_row.ss)


class TestKneePoints:
    def _runs(self):
        # A: levels 1..6, two runs each whose mean is 2, 4, 6, 6, 6, 6
        # (a rise, then flat from 3). C is categorical, N's levels are not
        # numbers, U has only two levels: none of them is searched, and
        # none stops the search for A, which comes last.
        means = {1: 2, 2: 4, 3: 6, 4: 6, 5: 6, 6: 6}
        runs, y = [], {}
        rid = 0
        for lv in (6, 1, 5, 2, 4, 3):          # out of order on purpose
            for dy in (-1, 1):
                rid += 1
                runs.append(ExperimentRun(rid, 1, {
                    "C": "c1" if rid % 2 else "c2", "N": f"n{rid % 4}",
                    "U": str(rid % 2), "A": str(lv)}))
                y[rid] = means[lv] + dy
        factors = [Factor("C", ["c1", "c2", "c3"], type="categorical"),
                   Factor("N", ["n0", "n1", "n2", "n3"], type="ordinal"),
                   Factor("U", ["0", "1"], type="continuous"),
                   Factor("A", ["1", "6"], type="continuous", unit="mm")]
        return runs, y, factors

    def test_only_the_numeric_factor_with_enough_levels(self, tmp_path, monkeypatch):
        runs, y, factors = self._runs()
        drawn = []
        monkeypatch.setattr(knee, "plot_knee_point",
                            lambda *a, **kw: drawn.append((a, kw)))
        paths = {}
        found = _detect_knee_points(runs, y, factors, ["C", "N", "U", "A"], "rate / s",
                                    plot_dir=str(tmp_path), plot_paths=paths,
                                    response_unit="g")
        expected = knee.detect_knee_point([1, 2, 3, 4, 5, 6], [2, 4, 6, 6, 6, 6])
        assert expected is not None
        assert len(found) == 1
        k = found[0]
        assert (k.factor_name, k.response_name) == ("A", "rate / s")
        assert k.knee_value == pytest.approx(expected.knee_value)
        assert k.knee_response == pytest.approx(expected.knee_response)
        path = str(tmp_path / "knee_rate___s_A.png")
        assert paths == {"A -> rate / s": path}
        (args, kw), = drawn
        assert args[0] == [1, 2, 3, 4, 5, 6] and args[1] == [2, 4, 6, 6, 6, 6]
        assert args[3] == path
        assert kw == {"factor_name": "A", "response_name": "rate / s",
                      "factor_unit": "mm", "response_unit": "g"}

    def test_three_levels_are_searched(self):
        # T alone, levels 0, 1, 2 with means 0, 1, 1.
        runs = [ExperimentRun(i, 1, {"T": str(lv)}) for i, lv in enumerate((0, 1, 2), 1)]
        y = {1: 0.0, 2: 1.0, 3: 1.0}
        f = [Factor("T", ["0", "2"], type="continuous")]
        expected = knee.detect_knee_point([0, 1, 2], [0, 1, 1])
        assert expected is not None
        found = _detect_knee_points(runs, y, f, ["T"], "y")
        assert len(found) == 1
        assert found[0].knee_value == pytest.approx(expected.knee_value)


# ---------------------------------------------------------------------------
# _compute_anova
# ---------------------------------------------------------------------------

def _anova(points, names, factors, blocks=None):
    from doe.analysis import _compute_anova
    runs = [ExperimentRun(i, (blocks or {}).get(i, 1), dict(zip(names, p[:-1])))
            for i, p in enumerate(points, start=1)]
    y = {i: float(p[-1]) for i, p in enumerate(points, start=1)}
    return _compute_anova(runs, y, list(names), factors)


class TestAnova:
    def test_one_way_with_pure_error(self):
        # A at a (1, 3), b (4, 6), c (8). Mean 4.4, SS total 29.2 (4 df).
        # Means 2, 5, 8: SS A = 2*2.4^2 + 2*0.6^2 + 3.6^2 = 25.2 on 2 df,
        # MS 12.6. Pure error: (1-2)^2 + (3-2)^2 + (4-5)^2 + (6-5)^2 = 4
        # on 2 df, MS 2, which is the error; lack of fit has 0 df.
        t = _anova([("a", 1), ("a", 3), ("b", 4), ("b", 6), ("c", 8)], ["A"],
                   [Factor("A", ["a", "b", "c"], type="categorical")])
        (a,) = t.rows
        assert (a.source, a.df, a.ss, a.ms) == ("A", 2, pytest.approx(25.2), pytest.approx(12.6))
        assert a.f_value == pytest.approx(6.3)
        assert a.p_value == pytest.approx(f_dist.sf(6.3, 2, 2))
        assert t.error_method == "replicates"
        e = t.error_row
        assert (e.source, e.df, e.ss, e.ms) == ("Error", 2, pytest.approx(4.0), pytest.approx(2.0))
        pe = t.pure_error_row
        assert (pe.source, pe.df, pe.ss, pe.ms) == ("Pure Error", 2, pytest.approx(4.0),
                                                    pytest.approx(2.0))
        assert t.lack_of_fit_row is None and t.lenth is None
        tot = t.total_row
        assert (tot.source, tot.df, tot.ss, tot.ms) == ("Total", 4, pytest.approx(29.2),
                                                        pytest.approx(7.3))

    def test_pooled_error_on_one_df(self):
        # (a,p)=1 (b,p)=2 (c,p)=6 (a,q)=3 (b,q)=6. Mean 3.6, SS total 21.2.
        # A first: means 2, 4, 6 -> SS A = 2*1.6^2 + 2*0.4^2 + 2.4^2 = 11.2.
        # The additive fit: q - p = ((3-1) + (6-2)) / 2 = 3, residuals
        # +-0.5 at the four a/b runs: SSE 1 on 5 - 1 - 3 = 1 df.
        # SS B after A = 21.2 - 11.2 - 1 = 9.
        f = [Factor("A", ["a", "b", "c"], type="categorical"),
             Factor("B", ["p", "q"], type="categorical")]
        t = _anova([("a", "p", 1), ("b", "p", 2), ("c", "p", 6), ("a", "q", 3), ("b", "q", 6)],
                   ["A", "B"], f)
        rows = {r.source: r for r in t.rows}
        assert list(rows) == ["A", "B"]
        assert (rows["A"].df, rows["A"].ss, rows["A"].ms) == (2, pytest.approx(11.2),
                                                             pytest.approx(5.6))
        assert (rows["B"].df, rows["B"].ss) == (1, pytest.approx(9.0))
        assert rows["A"].f_value == pytest.approx(5.6)
        assert rows["B"].f_value == pytest.approx(9.0)
        assert rows["A"].p_value == pytest.approx(f_dist.sf(5.6, 2, 1))
        assert rows["B"].p_value == pytest.approx(f_dist.sf(9.0, 1, 1))
        assert t.error_method == "pooled"
        assert (t.error_row.source, t.error_row.df) == ("Error", 1)
        assert (t.error_row.ss, t.error_row.ms) == (pytest.approx(1.0), pytest.approx(1.0))
        assert t.pure_error_row is None
        assert t.total_row.ms == pytest.approx(5.3)

    def test_same_settings_in_two_blocks_are_not_replicates(self):
        f = [Factor("A", ["lo", "hi"], type="categorical")]
        t = _anova([("lo", 1), ("hi", 3), ("lo", 2), ("hi", 6), ("lo", 2.5)], ["A"], f,
                   blocks={3: 2, 4: 2, 5: 3})
        assert t.error_method == "pooled"
        assert t.pure_error_row is None

    def test_saturated_design_is_judged_by_lenth(self):
        f = [Factor("A", ["-1", "1"]), Factor("B", ["-1", "1"])]
        t = _anova([("-1", "-1", 1), ("1", "-1", 5), ("-1", "1", 2), ("1", "1", 9)],
                   ["A", "B"], f)
        assert t.error_method == "lenth"
        assert (t.error_row.source, t.error_row.df) == ("Residual", 0)
        assert t.lenth is not None
        assert [r.source for r in t.rows] == ["A", "B", "A*B"]

    def test_lack_of_fit_rows_add_up(self):
        # x at 0, 0, 5, 10, 20: x and x^2 (2 df), 2 error df, one of them
        # pure error (the pair at 0: SS 0.5), one lack of fit.
        f = [Factor("x", ["0", "20"])]
        t = _anova([("0", 1), ("0", 2), ("5", 4), ("10", 3), ("20", 9)], ["x"], f)
        lof, pe = t.lack_of_fit_row, t.pure_error_row
        assert (lof.source, lof.df) == ("Lack of Fit", 1)
        assert (pe.source, pe.df, pe.ss) == ("Pure Error", 1, pytest.approx(0.5))
        assert lof.f_value == pytest.approx(lof.ms / pe.ms)
        assert sum(r.ss for r in t.rows) + lof.ss + pe.ss == pytest.approx(t.total_row.ss)


# ---------------------------------------------------------------------------
# lenth_analysis
# ---------------------------------------------------------------------------

class TestLenth:
    def test_small_effects_by_hand(self):
        # |c| = 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 1.2, 4: median 0.45, s0 =
        # 0.675, keep |c| < 1.6875 (all but 4): median 0.4, PSE = 0.6,
        # below 1. d = 8/3.
        from scipy.stats import t as t_dist

        from doe.analysis import lenth_analysis
        vals = [0.1, -0.2, 0.3, 0.4, -0.5, 0.6, 1.2, 4.0]
        res = lenth_analysis(list(zip("ABCDEFGH", vals)))
        d = 8 / 3
        assert res.pse == pytest.approx(0.6)
        me = t_dist.ppf(0.975, d) * 0.6
        sme = t_dist.ppf((1 + 0.95 ** (1 / 8)) / 2, d) * 0.6
        by = {e.term: e for e in res.effects}
        h = by["H"]
        assert h.t_ratio == pytest.approx(4.0 / 0.6)
        assert h.p_value == pytest.approx(2 * t_dist.sf(4.0 / 0.6, d))
        for e in res.effects:
            assert e.active is bool(abs(e.effect) > me)
            assert e.simultaneously_active is bool(abs(e.effect) > sme)

    def test_a_large_effect_is_simultaneously_active(self):
        from doe.analysis import lenth_analysis
        res = lenth_analysis([("A", 0.1), ("B", 0.2), ("C", 0.3), ("D", 100.0)],
                             other_contrasts=[0.2, 0.1, 0.3, 0.2])
        by = {e.term: e for e in res.effects}
        assert by["D"].active is True
        assert by["D"].simultaneously_active is True
        assert by["A"].simultaneously_active is False


# ---------------------------------------------------------------------------
# The quadratic-or-linear choice and the cross-validation wrapper
# ---------------------------------------------------------------------------

def _square_runs(n):
    pts = [(-1, -1), (1, -1), (-1, 1), (1, 1), (0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)][:n]
    runs = [ExperimentRun(i, 1, {"A": str(a), "B": str(b)}) for i, (a, b) in enumerate(pts, 1)]
    y = {i: 10 - (a - 0.2) ** 2 - (b + 0.3) ** 2 + 0.01 * i for i, (a, b) in enumerate(pts, 1)}
    return runs, y


_AB = [Factor("A", ["-1", "1"], type="continuous", dtype="float"),
       Factor("B", ["-1", "1"], type="continuous", dtype="float")]


class TestAdequacyWrapper:
    def test_seven_runs_fit_two_factors_quadratically(self):
        # Two factors: 1 + 2*2 + 1 = 6 quadratic terms; 7 runs are enough
        # (one residual df), 6 are not.
        from doe.analysis import _compute_model_adequacy_and_stationary
        runs, y = _square_runs(7)
        assert _compute_model_adequacy_and_stationary(runs, y, ["A", "B"], _AB)[1] is not None
        runs, y = _square_runs(6)
        assert _compute_model_adequacy_and_stationary(runs, y, ["A", "B"], _AB)[1] is None

    def test_cross_validation_uses_the_folds_asked_for(self):
        from doe.analysis import _compute_cross_validation_safe
        runs, y = _square_runs(9)
        cv = _compute_cross_validation_safe(runs, y, ["A", "B"], _AB, "linear", 3)
        assert cv.k == 3


# ---------------------------------------------------------------------------
# Ordinal trends, interaction effects, summary statistics, effect errors
# ---------------------------------------------------------------------------

def _runs_from(rows, names):
    runs = [ExperimentRun(i, 1, dict(zip(names, r[:-1]))) for i, r in enumerate(rows, start=1)]
    return runs, {i: float(r[-1]) for i, r in enumerate(rows, start=1)}


class TestOrdinalTrends:
    def _data(self):
        # T at 8, 9, 10 (sorted as numbers, not as text), two runs each:
        # (1, 3), (3, 5), (8, 10): means 2, 4, 9, w = 2.
        return _runs_from([("10", 8), ("8", 1), ("9", 3), ("8", 3), ("9", 5), ("10", 10)], ["T"])

    def test_contrasts_by_hand(self):
        # Linear contrast (-1, 0, 1): sum w c ybar = 2 * 7 = 14, sum w c^2 = 4:
        # SS 49, coefficient 3.5. Quadratic: x^2 less its weighted mean and
        # its linear part is (1, -2, 1)/3: sum w c ybar = 2, sum w c^2 = 4/3:
        # SS 3, coefficient 1.5. Between-levels SS 2 * (9 + 1 + 16) = 52.
        # With MS error 2 on 3 df: F 24.5 and 1.5.
        from doe.analysis import _compute_ordinal_trends
        runs, y = self._data()
        f = [Factor("T", ["8", "9", "10"], type="ordinal"), Factor("U", ["a", "b"])]
        (t,) = _compute_ordinal_trends(runs, y, f, ["U", "T"], "y", ms_error=2.0, df_error=3)
        assert (t.factor_name, t.response_name) == ("T", "y")
        assert (t.linear_ss, t.linear_coefficient) == (pytest.approx(49.0), pytest.approx(3.5))
        assert (t.quadratic_ss, t.quadratic_coefficient) == (pytest.approx(3.0),
                                                             pytest.approx(1.5))
        assert t.r_squared_linear == pytest.approx(49 / 52)
        assert t.r_squared_quadratic == pytest.approx(1.0)
        assert (t.linear_f_value, t.quadratic_f_value) == (pytest.approx(24.5), pytest.approx(1.5))
        assert t.linear_p_value == pytest.approx(f_dist.sf(24.5, 1, 3))
        assert t.quadratic_p_value == pytest.approx(f_dist.sf(1.5, 1, 3))

    def test_one_error_df_and_none(self):
        from doe.analysis import _compute_ordinal_trends
        runs, y = self._data()
        f = [Factor("T", ["8", "9", "10"], type="ordinal")]
        (t,) = _compute_ordinal_trends(runs, y, f, ["T"], "y", ms_error=2.0, df_error=1)
        assert t.linear_p_value == pytest.approx(f_dist.sf(24.5, 1, 1))
        (t,) = _compute_ordinal_trends(runs, y, f, ["T"], "y")
        assert (t.linear_f_value, t.linear_p_value, t.quadratic_f_value,
                t.quadratic_p_value) == (None, None, None, None)

    def test_text_levels_use_positions(self):
        # Levels lo < mid < hi have no numbers: positions 0, 1, 2 in the
        # config's order lo, mid, hi (DOE-034 F2); means 2, 4, 9: linear
        # SS = (2*(9-2))^2/4 = 49.
        from doe.analysis import _compute_ordinal_trends
        runs, y = _runs_from([("lo", 1), ("lo", 3), ("mid", 3), ("mid", 5), ("hi", 8),
                              ("hi", 10)], ["T"])
        f = [Factor("T", ["lo", "mid", "hi"], type="ordinal")]
        (t,) = _compute_ordinal_trends(runs, y, f, ["T"], "y")
        assert t.linear_ss == pytest.approx(49.0)
        assert t.linear_coefficient == pytest.approx(3.5)  # (9 - 2) / 2 per step


class TestInteractionEffects:
    def test_three_pairs_by_hand(self):
        # A (9 < 10), B (2 < 10), C (x < y) with C = AB; y = 1, 3, 4, 10.
        # AB: (1 + 10)/2 - (3 + 4)/2 = 2. AC: (4 + 10)/2 - (1 + 3)/2 = 5.
        # BC: (3 + 10)/2 - (1 + 4)/2 = 4. D has three levels: no pairs.
        from doe.analysis import _compute_interaction_effects
        runs, y = _runs_from([("9", "2", "y", "p", 1), ("10", "2", "x", "q", 3),
                              ("9", "10", "x", "r", 4), ("10", "10", "y", "p", 10)],
                             ["A", "B", "C", "D"])
        ix = _compute_interaction_effects(runs, y, ["A", "B", "C", "D"])
        assert [(i.factor_a, i.factor_b) for i in ix] == [("A", "C"), ("B", "C"), ("A", "B")]
        assert [i.interaction_effect for i in ix] == pytest.approx([5.0, 4.0, 2.0])
        assert [i.pct_contribution for i in ix] == pytest.approx([500 / 11, 400 / 11, 200 / 11])

    def test_no_interaction_is_zero_percent(self):
        from doe.analysis import _compute_interaction_effects
        runs, y = _runs_from([("lo", "lo", 1), ("hi", "lo", 2), ("lo", "hi", 1),
                              ("hi", "hi", 2)], ["A", "B"])
        (i,) = _compute_interaction_effects(runs, y, ["A", "B"])
        assert (i.interaction_effect, i.pct_contribution) == (0.0, 0.0)


class TestSummaryAndEffectErrors:
    def test_summary_stats(self):
        # A = 9: 1 and 4 (mean 2.5, s^2 = 4.5); A = 10: 7 alone (s = 0).
        from doe.analysis import _compute_summary_stats
        runs, y = _runs_from([("10", 7), ("9", 1), ("9", 4)], ["A"])
        s = _compute_summary_stats(runs, y, ["A"])["A"]
        assert list(s) == ["9", "10"]
        assert s["9"] == {"n": 2, "mean": 2.5, "std": pytest.approx(4.5 ** 0.5),
                          "min": 1.0, "max": 4.0}
        assert s["10"]["std"] == 0.0

    def _effects(self):
        from doe.models import EffectResult
        return [EffectResult("T", 1.0, None, 0.0), EffectResult("M", 0.0, None, 0.0),
                EffectResult("A", 3.0, None, 0.0)]

    def _stats(self):
        return {"T": {"1": {"n": 2}, "2": {"n": 2}, "3": {"n": 2}},
                "A": {"lo": {"n": 2}, "hi": {"n": 2}}}

    def test_from_the_error_mean_square(self):
        # MS 4 on 1 df: sigma 2, SE = 2 sqrt(1/2 + 1/2) = 2; CI 3 -+ t(.975, 1) 2.
        from scipy.stats import t as t_dist

        from doe.analysis import _effect_errors_from_anova
        from doe.models import AnovaRow, AnovaTable
        eff = self._effects()
        _effect_errors_from_anova(eff, self._stats(), AnovaTable(
            rows=[], error_row=AnovaRow("Error", 1, 4.0, 4.0)))
        a = eff[2]
        assert a.std_error == pytest.approx(2.0)
        assert (a.ci_low, a.ci_high) == (pytest.approx(3 - t_dist.ppf(0.975, 1) * 2),
                                         pytest.approx(3 + t_dist.ppf(0.975, 1) * 2))
        assert eff[0].std_error is None and eff[1].std_error is None

    def test_from_lenth(self):
        # PSE 0.5 estimates 2 sigma / sqrt(n) with n = 4 (total df + 1):
        # sigma = 0.5 * 2 / 2 = 0.5, SE = 0.5 sqrt(1/2 + 1/2) = 0.5. The PSE
        # is below 1, which still counts.
        from doe.analysis import _effect_errors_from_anova
        from doe.models import AnovaRow, AnovaTable, LenthAnalysis
        eff = self._effects()
        _effect_errors_from_anova(eff, self._stats(), AnovaTable(
            rows=[], error_row=AnovaRow("Residual", 0, 0.0, 0.0),
            total_row=AnovaRow("Total", 3, 10.0, 10 / 3), error_method="lenth",
            lenth=LenthAnalysis(pse=0.5, df=1.0, n_effects=3)))
        assert eff[2].std_error == pytest.approx(0.5)
