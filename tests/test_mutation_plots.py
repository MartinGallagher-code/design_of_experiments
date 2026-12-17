# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-040, second pass: the plots draw the data they are given.

The older plot tests only check that a file is written, and analyze()
drops a diagnostics plot that fails without a word, so a plot could show
the wrong points, or none, and every test still pass. These tests keep
each figure as it is saved and read back what it shows: the points, the
reference lines, the titles and axis labels, and the size of the image.
Colours, marker sizes, line widths, transparency and the grid are left
alone: docs/mutation-survivors.txt lists those mutants as presentation.
"""

import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("scipy")

from doe.analysis import (  # noqa: E402
    plot_diagnostics, plot_half_normal_effects, plot_main_effects, plot_normal_effects,
    plot_pareto, plot_rsm_surface)
from doe.models import EffectResult, ExperimentRun, Factor  # noqa: E402
from doe.rsm import ModelDiagnostics, RSMModel  # noqa: E402


@pytest.fixture
def saved(monkeypatch):
    """Each figure a plot saves, with the path and options it saves with."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    real = plt.savefig
    figures = []

    def savefig(path, *args, **kwargs):
        figures.append((plt.gcf(), path, kwargs))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(plt, "savefig", savefig)
    return figures


def _pixels(path):
    """(width, height) of a saved PNG."""
    from matplotlib.image import imread
    height, width = imread(path).shape[:2]
    return width, height


def _points(ax, i=0):
    """The (x, y) points of an axes' i-th scatter."""
    return [tuple(float(v) for v in p) for p in ax.collections[i].get_offsets()]


def _labels(ax):
    return ax.get_title(), ax.get_xlabel(), ax.get_ylabel()


class TestPlotDiagnostics:
    # three runs, the fewest that are plotted: fitted 10, 12, 15 and
    # residuals 0.5, -1, 0.25, so the actual values are 10.5, 11, 15.25
    FITTED = [10.0, 12.0, 15.0]
    RESID = [0.5, -1.0, 0.25]

    def _diagnostics(self):
        return ModelDiagnostics(residuals=list(self.RESID), fitted_values=list(self.FITTED),
                                hat_matrix_diag=[0.5] * 3, press=1.0,
                                predicted_r_squared=0.5, run_ids=[1, 2, 3])

    def test_three_runs_are_plotted_in_four_panels(self, tmp_path, saved):
        out = str(tmp_path / "diag.png")
        plot_diagnostics(self._diagnostics(), out, title="Diagnostics (linear) — y")
        [(fig, path, options)] = saved
        assert path == out
        # 10 x 8 inches at 150 dpi
        assert options == {"dpi": 150} and _pixels(out) == (1500, 1200)
        assert fig._suptitle.get_text() == "Diagnostics (linear) — y"
        fitted_ax, normal_ax, order_ax, actual_ax = fig.axes

        assert _labels(fitted_ax) == ("Residuals vs Fitted", "Fitted Values", "Residuals")
        assert _points(fitted_ax) == [(10.0, 0.5), (12.0, -1.0), (15.0, 0.25)]
        [zero] = fitted_ax.lines
        assert list(zero.get_ydata()) == [0, 0]

        # scipy's probplot: the ordered residuals against normal quantiles
        assert normal_ax.get_title() == "Normal Probability Plot"
        points, fit = normal_ax.lines
        assert list(points.get_ydata()) == [-1.0, 0.25, 0.5]

        assert _labels(order_ax) == ("Residuals vs Run Order", "Run Order", "Residuals")
        assert _points(order_ax) == [(1.0, 0.5), (2.0, -1.0), (3.0, 0.25)]
        [zero] = order_ax.lines
        assert list(zero.get_ydata()) == [0, 0]

        assert _labels(actual_ax) == ("Predicted vs Actual", "Actual", "Predicted")
        assert _points(actual_ax) == [(10.5, 10.0), (11.0, 12.0), (15.25, 15.0)]
        # the 45-degree line spans 10 to 15.25 and 5 % of that (0.2625)
        # either side
        [diagonal] = actual_ax.lines
        assert list(diagonal.get_xdata()) == pytest.approx([9.7375, 15.5125])
        assert list(diagonal.get_ydata()) == pytest.approx([9.7375, 15.5125])
        assert diagonal.get_linestyle() == "--"

    def test_the_default_title(self, tmp_path, saved):
        plot_diagnostics(self._diagnostics(), str(tmp_path / "diag.png"))
        [(fig, _, _)] = saved
        assert fig._suptitle.get_text() == "Model Diagnostics"


def _effects(**values):
    return [EffectResult(name, value, None, 0.0) for name, value in values.items()]


class TestPlotPareto:
    def test_bars_longest_first_with_the_cumulative_share(self, tmp_path, saved):
        """|effects| 6, 5, 4, 3, 2, 1 of 21 in all: cumulative 6/21 = 28.571 %,
        11/21 = 52.381 %, 15/21, 18/21, 20/21 and 100 %. The bars are drawn
        bottom up, so the longest is last."""
        out = str(tmp_path / "pareto.png")
        plot_pareto(_effects(A=1.0, B=-6.0, C=3.0, D=-2.0, E=5.0, F=4.0), out,
                    title="Pareto Chart — y", threshold=50)
        [(fig, path, options)] = saved
        assert path == out
        # max(6, 6 x 1.2) = 7.2 by 5 inches at 150 dpi
        assert options == {"dpi": 150} and _pixels(out) == (1080, 750)
        bars, share = fig.axes
        assert bars.get_title() == "Pareto Chart — y"
        assert bars.get_xlabel() == "Absolute Main Effect"
        assert [t.get_text() for t in bars.get_yticklabels()] == list("ADCFEB")
        assert [p.get_width() for p in bars.patches] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]

        assert share.get_xlabel() == "Cumulative % Contribution"
        assert share.get_xlim() == (0.0, 105.0)
        line, threshold = share.lines
        assert list(line.get_xdata()) == pytest.approx(
            [100.0, 2000 / 21, 1800 / 21, 1500 / 21, 1100 / 21, 600 / 21])
        assert list(line.get_ydata()) == [0, 1, 2, 3, 4, 5]
        assert list(threshold.get_xdata()) == [50, 50]

    def test_the_defaults(self, tmp_path, saved):
        """Three effects: the chart stays 6 inches wide (3 x 1.2 = 3.6), the
        threshold line at 80 % and the default title."""
        out = str(tmp_path / "pareto.png")
        plot_pareto(_effects(A=1.0, B=-3.0, C=2.0), out)
        [(fig, _, _)] = saved
        assert _pixels(out) == (900, 750)
        bars, share = fig.axes
        assert bars.get_title() == "Pareto Chart of Main Effects"
        assert list(share.lines[1].get_xdata()) == [80, 80]
        assert list(share.lines[0].get_xdata()) == pytest.approx([100.0, 500 / 6, 50.0])


# A 2 x 2 x 2 factorial in A, B and C, with D at q on runs 1, 2, 7 and 8.
_LEVELS = [("low", "2", "cold", "q"), ("low", "2", "hot", "q"), ("low", "10", "cold", "p"),
           ("low", "10", "hot", "p"), ("high", "2", "cold", "p"), ("high", "2", "hot", "p"),
           ("high", "10", "cold", "q"), ("high", "10", "hot", "q")]
_Y = {1: 3.0, 2: 5.0, 3: 4.0, 4: 10.0, 5: 6.0, 6: 2.0, 7: 9.0, 8: 1.0}


def _runs(names="ABCD"):
    return [ExperimentRun(i, 1, dict(zip(names, levels)))
            for i, levels in enumerate(_LEVELS, start=1)]


class TestPlotMainEffects:
    # The config's order for text levels (low before high, hot before
    # cold, q before p) and numeric order for numbers (2 before 10), none
    # of them alphabetical.
    FACTORS = [Factor("A", ["low", "high"], "categorical"),
               Factor("B", ["2", "10"], "continuous"),
               Factor("C", ["hot", "cold"], "categorical"),
               Factor("D", ["q", "p"], "categorical")]

    def test_each_factor_has_a_panel_of_its_level_means(self, tmp_path, saved):
        """A: low 3, 5, 4, 10 (5.5), high 6, 2, 9, 1 (4.5). B: 2 on runs
        1, 2, 5, 6 (4.0), 10 on 3, 4, 7, 8 (6.0). C: hot 5, 10, 2, 1 (4.5),
        cold 3, 4, 6, 9 (5.5). D: q 3, 5, 9, 1 (4.5), p 4, 10, 6, 2 (5.5)."""
        out = str(tmp_path / "main.png")
        plot_main_effects(_runs(), _Y, list("ABCD"), out, ylabel="Mean y (s)",
                          factors=self.FACTORS)
        [(fig, path, options)] = saved
        assert path == out
        # three columns by two rows of 4 x 3 inches at 150 dpi
        assert options == {"dpi": 150} and _pixels(out) == (1800, 900)
        assert fig._suptitle.get_text() == "Main Effects Plot"
        assert [ax.get_visible() for ax in fig.axes] == [True] * 4 + [False] * 2
        expected = {"A": (["low", "high"], [5.5, 4.5]), "B": (["2", "10"], [4.0, 6.0]),
                    "C": (["hot", "cold"], [4.5, 5.5]), "D": (["q", "p"], [4.5, 5.5])}
        for ax, name in zip(fig.axes, "ABCD"):
            assert _labels(ax) == (name, "Level", "Mean y (s)")
            [line] = ax.lines
            assert (list(line.get_xdata()), list(line.get_ydata())) == expected[name]

    def test_one_factor_and_the_default_label(self, tmp_path, saved):
        out = str(tmp_path / "main.png")
        plot_main_effects(_runs("A"), _Y, ["A"], out, factors=self.FACTORS)
        [(fig, _, _)] = saved
        assert _pixels(out) == (600, 450)
        [ax] = fig.axes
        assert _labels(ax) == ("A", "Level", "Mean Response")
        assert list(ax.lines[0].get_ydata()) == [5.5, 4.5]


# Eight effects, given out of order: two stand off the line, A (-2.4) and
# H (5.0).
_SCREEN = dict(H=5.0, D=0.1, A=-2.4, F=0.8, B=-0.6, G=1.1, C=-0.2, E=0.4)


def _annotations(ax):
    return [(t.get_text(), tuple(float(v) for v in t.xy)) for t in ax.texts]


class TestPlotNormalEffects:
    # Blom's scores for eight: z((i + 1 - 0.375) / 8.25), i = 0..7
    Z = [-1.4342, -0.852495, -0.472789, -0.152506, 0.152506, 0.472789, 0.852495, 1.4342]

    def test_effects_against_normal_scores(self, tmp_path, saved):
        """The line runs through the 1st and 3rd quartile points, C (index
        8 // 4 = 2: -0.472789, -0.2) and G (index 6: 0.852495, 1.1): slope
        1.3 / 1.325284 = 0.980922, intercept -0.2 + 0.980922 x 0.472789 =
        0.263769, from 0.5 before the first score to 0.5 past the last.
        Distances from it: A 1.230, H 3.329 and at most 0.17 for the rest,
        mean 0.589; 1.5 x 0.589 = 0.884 labels A and H, not the others."""
        out = str(tmp_path / "normal.png")
        plot_normal_effects(_effects(**_SCREEN), out, title="Normal Plot — y")
        [(fig, path, options)] = saved
        assert path == out
        assert options == {"dpi": 150} and _pixels(out) == (1050, 750)
        [ax] = fig.axes
        assert _labels(ax) == ("Normal Plot — y", "Theoretical Quantiles", "Effects")
        x, y = zip(*_points(ax))
        assert x == pytest.approx(self.Z, abs=1e-6)
        assert y == (-2.4, -0.6, -0.2, 0.1, 0.4, 0.8, 1.1, 5.0)
        [line] = ax.lines
        assert list(line.get_xdata()) == pytest.approx([-1.934200, 1.934200], abs=1e-6)
        assert list(line.get_ydata()) == pytest.approx([-1.633530, 2.161068], abs=1e-6)
        assert _annotations(ax) == [("A", pytest.approx((-1.4342, -2.4), abs=1e-6)),
                                    ("H", pytest.approx((1.4342, 5.0), abs=1e-6))]

    def test_only_an_effect_off_the_line_is_labelled(self, tmp_path, saved):
        """The biggest effects can sit on the line. Here the line through C
        (-0.472789, 0.05) and G (0.852495, 2.7) has slope 2.65 / 1.325284 =
        1.999571 and intercept 0.995375; at D's score, -0.152506, it gives
        0.690, and D (0.09) lies 0.600 from it, the rest within 0.01:
        threshold 1.5 x 0.0797 = 0.120 labels D alone, not H (3.87) or
        A (-1.87)."""
        out = str(tmp_path / "normal.png")
        plot_normal_effects(_effects(A=-1.87, B=-0.7, C=0.05, D=0.09, E=1.31, F=1.95,
                                     G=2.7, H=3.87), out)
        [(fig, _, _)] = saved
        [ax] = fig.axes
        assert [name for name, _ in _annotations(ax)] == ["D"]

    def test_two_effects_are_plotted(self, tmp_path, saved):
        """Two is the fewest: scores z(0.625 / 2.25) and z(1.625 / 2.25),
        -0.589456 and 0.589456, and the default title."""
        out = str(tmp_path / "normal.png")
        plot_normal_effects(_effects(A=3.0, B=-1.0), out)
        [(fig, _, _)] = saved
        [ax] = fig.axes
        assert ax.get_title() == "Normal Probability Plot of Effects"
        assert _points(ax) == [pytest.approx((-0.589456, -1.0), abs=1e-6),
                               pytest.approx((0.589456, 3.0), abs=1e-6)]


class TestPlotHalfNormalEffects:
    # half-normal scores for eight: z((1 + p) / 2), p = (i + 1 - 0.375) / 8.25
    Z = [0.095091, 0.249427, 0.409983, 0.581942, 0.773217, 0.998201, 1.290233, 1.77585]

    def test_absolute_effects_against_half_normal_scores(self, tmp_path, saved):
        """|effects| in order D .1, C .2, E .4, B .6, F .8, G 1.1, A 2.4, H 5.
        The line runs from the origin through the median point, F (index
        8 // 2 = 4: 0.773217, 0.8): slope 1.034638, out to 0.3 past the last
        score. Distances from it: A 1.065, H 3.163, at most 0.07 for the
        rest, mean 0.548; 1.5 x 0.548 = 0.821 labels A and H."""
        out = str(tmp_path / "half.png")
        plot_half_normal_effects(_effects(**_SCREEN), out, title="Half-Normal Plot — y")
        [(fig, path, options)] = saved
        assert path == out
        assert options == {"dpi": 150} and _pixels(out) == (1050, 750)
        [ax] = fig.axes
        assert _labels(ax) == ("Half-Normal Plot — y", "Half-Normal Quantiles", "|Effect|")
        x, y = zip(*_points(ax))
        assert x == pytest.approx(self.Z, abs=1e-6)
        assert y == (0.1, 0.2, 0.4, 0.6, 0.8, 1.1, 2.4, 5.0)
        [line] = ax.lines
        assert list(line.get_xdata()) == pytest.approx([0.0, 2.075850], abs=1e-6)
        assert list(line.get_ydata()) == pytest.approx([0.0, 2.147754], abs=1e-6)
        assert _annotations(ax) == [("A", pytest.approx((1.290233, 2.4), abs=1e-6)),
                                    ("H", pytest.approx((1.77585, 5.0), abs=1e-6))]

    def test_only_an_effect_off_the_line_is_labelled(self, tmp_path, saved):
        """|effects| .14, .57, .61, .87, 1.16, 1.5, 1.94, 2.66: the line through
        the origin and E (0.773217, 1.16) has slope 1.500226, B (0.57 at
        0.249427) lies 0.196 above it and the rest within 0.006: threshold
        1.5 x 0.0272 = 0.041 labels B alone, not H (2.66) or G."""
        out = str(tmp_path / "half.png")
        plot_half_normal_effects(_effects(A=0.14, B=-0.57, C=0.61, D=-0.87, E=1.16, F=-1.5,
                                          G=1.94, H=-2.66), out)
        [(fig, _, _)] = saved
        [ax] = fig.axes
        assert [name for name, _ in _annotations(ax)] == ["B"]

    def test_two_effects_are_plotted(self, tmp_path, saved):
        """Scores z((1 + 0.625 / 2.25) / 2) = z(0.638889) = 0.355490 and
        z((1 + 1.625 / 2.25) / 2) = z(0.861111) = 1.085325, and the default
        title."""
        out = str(tmp_path / "half.png")
        plot_half_normal_effects(_effects(A=3.0, B=-1.0), out)
        [(fig, _, _)] = saved
        [ax] = fig.axes
        assert ax.get_title() == "Half-Normal Probability Plot of Effects"
        assert _points(ax) == [pytest.approx((0.355490, 1.0), abs=1e-6),
                               pytest.approx((1.085325, 3.0), abs=1e-6)]


@pytest.fixture
def drawn(monkeypatch):
    """Each 3-D surface (x grid, y grid, z) and point (x, y, z) drawn."""
    from mpl_toolkits.mplot3d import Axes3D

    real_surface, real_scatter = Axes3D.plot_surface, Axes3D.scatter
    out = {"surfaces": [], "points": []}

    def plot_surface(self, x, y, z, *args, **kwargs):
        out["surfaces"].append((x, y, z))
        out["points"].append([])
        return real_surface(self, x, y, z, *args, **kwargs)

    def scatter(self, xs, ys, zs, *args, **kwargs):
        out["points"][-1].append((float(xs[0]), float(ys[0]), float(zs[0])))
        return real_scatter(self, xs, ys, zs, *args, **kwargs)

    monkeypatch.setattr(Axes3D, "plot_surface", plot_surface)
    monkeypatch.setattr(Axes3D, "scatter", scatter)
    return out


def _true_y(a, b, c):
    """The response of the surface tests, in coded units."""
    return (50 + 4 * a - 3 * b + 2 * c + 1.5 * a * b - 0.5 * a * c + 0.25 * b * c
            - 2 * a ** 2 + b ** 2 - 0.75 * c ** 2)


# feed/rev 0..10 mm (a = (x - 5) / 5), speed/min 20..40 (b = (x - 30) / 10)
# and passes, an ordinal 1, 2, 3 (c = x - 2); a categorical "tool" with
# numeric levels, listed first, which is never plotted. Feed and passes have
# units, speed has none, so each place in a pair is seen with and without.
_SURFACE_FACTORS = [Factor("tool", ["1", "2"], "categorical"),
                    Factor("feed/rev", ["0", "10"], "continuous", unit="mm"),
                    Factor("speed/min", ["20", "40"], "continuous"),
                    Factor("passes", ["1", "2", "3"], "ordinal", unit="n")]
_SURFACE_NAMES = ["feed/rev", "speed/min", "passes", "tool"]


def _surface_runs():
    """A 3 x 3 x 3 grid, each point with both tools: 54 runs whose response
    is _true_y exactly, so the quadratic fit returns its coefficients."""
    runs, y = [], {}
    for feed in (0, 5, 10):
        for speed in (20, 30, 40):
            for passes in (1, 2, 3):
                for tool in ("1", "2"):
                    run_id = len(runs) + 1
                    runs.append(ExperimentRun(run_id, 1, {
                        "feed/rev": str(feed), "speed/min": str(speed),
                        "passes": str(passes), "tool": tool}))
                    y[run_id] = _true_y((feed - 5) / 5, (speed - 30) / 10, passes - 2)
    return runs, y


def _grid(lo, hi):
    """The 40 grid values from 10 % of the range below lo to 10 % above hi."""
    import numpy as np
    return np.linspace(lo - 0.1 * (hi - lo), hi + 0.1 * (hi - lo), 40)


class TestPlotRsmSurface:
    def test_each_pair_of_numeric_factors_shows_the_fitted_surface(self, tmp_path, saved,
                                                                  drawn):
        """Three surfaces, one for each pair of feed, speed and passes, the
        third held at its centre (coded 0): the exact fit, so each equals
        _true_y with that factor's code 0 at every grid point."""
        import numpy as np
        runs, y = _surface_runs()
        out = tmp_path / "plots"
        out.mkdir()  # as analyze() leaves it
        paths = plot_rsm_surface(runs, y, _SURFACE_FACTORS, _SURFACE_NAMES, "yield/run 1",
                                 str(out), response_unit="kg")
        names = ["feed_rev_vs_speed_min", "feed_rev_vs_passes", "speed_min_vs_passes"]
        assert paths == [str(out / f"rsm_yield_run_1_{n}.png") for n in names]
        assert [(path, options) for _, path, options in saved] == [
            (p, {"dpi": 150, "bbox_inches": "tight"}) for p in paths]

        grids = {"feed/rev": (_grid(0, 10), lambda x: (x - 5) / 5),
                 "speed/min": (_grid(20, 40), lambda x: (x - 30) / 10),
                 "passes": (_grid(1, 3), lambda x: x - 2)}
        pairs = [("feed/rev", "speed/min"), ("feed/rev", "passes"), ("speed/min", "passes")]
        labels = {"feed/rev": "feed/rev (mm)", "speed/min": "speed/min", "passes": "passes (n)"}
        for (fig, _, _), (x, y_grid, z), points, (fa, fb) in zip(
                saved, drawn["surfaces"], drawn["points"], pairs):
            ax, colour_bar = fig.axes
            assert ax.get_title() == f"Response Surface: yield/run 1\n{fa} vs {fb}"
            assert (ax.get_xlabel(), ax.get_ylabel(), ax.get_zlabel()) == (
                labels[fa], labels[fb], "yield/run 1 (kg)")
            (xs, code_a), (ys, code_b) = grids[fa], grids[fb]
            np.testing.assert_allclose(x, np.tile(xs, (40, 1)))
            np.testing.assert_allclose(y_grid, np.tile(ys, (40, 1)).T)
            coded = {fa: code_a(x), fb: code_b(y_grid)}
            expected = _true_y(coded.get("feed/rev", 0.0), coded.get("speed/min", 0.0),
                               coded.get("passes", 0.0))
            np.testing.assert_allclose(z, expected, atol=1e-8)
            assert points == [(float(r.factor_values[fa]), float(r.factor_values[fb]),
                               y[r.run_id]) for r in runs]

    def test_two_numeric_factors_and_no_units(self, tmp_path, saved, drawn):
        """Exactly two numeric factors give one surface, in a folder the
        function makes; with no unit the response's label is its bare name."""
        runs, y = _surface_runs()
        out = tmp_path / "plots"
        paths = plot_rsm_surface(runs, y, _SURFACE_FACTORS[:3], _SURFACE_NAMES[:2] + ["tool"],
                                 "y", str(out))
        assert paths == [str(out / "rsm_y_feed_rev_vs_speed_min.png")]
        [(fig, _, _)] = saved
        ax = fig.axes[0]
        assert ax.get_zlabel() == "y"

    def test_a_quadratic_that_cannot_be_fitted_falls_back_to_linear(self, tmp_path, saved,
                                                                     drawn, monkeypatch):
        """The linear fit to the 3 x 3 x 3 grid keeps the slopes 4 and -3 and
        takes in the mean of the squares, 2/3 x (-2 + 1 - 0.75): intercept
        50 - 7/6."""
        import numpy as np
        import doe.rsm as rsm

        real = rsm.fit_rsm

        def fit(*args, model_type="linear", **kwargs):
            if model_type == "quadratic":
                raise ValueError("singular")
            return real(*args, model_type=model_type, **kwargs)

        monkeypatch.setattr(rsm, "fit_rsm", fit)
        runs, y = _surface_runs()
        runs = [r for r in runs if r.factor_values["tool"] == "1"]
        plot_rsm_surface(runs, y, _SURFACE_FACTORS[1:], _SURFACE_NAMES[:2], "y",
                         str(tmp_path / "plots"))
        [(x, y_grid, z)] = drawn["surfaces"]
        np.testing.assert_allclose(z, 50 - 7 / 6 + 4 * (x - 5) / 5 - 3 * (y_grid - 30) / 10,
                                   atol=1e-8)


def _fake_model(coefficients):
    return RSMModel("y", coefficients, 0.9, 0.9, {}, 0.0)


class TestPlotRsmSurfaceTerms:
    """Models made by hand, for the terms a fit of the factors as listed
    never names."""

    FACTORS = [Factor("A", ["0", "10"], "continuous"), Factor("B", ["0", "10"], "continuous")]
    RUNS = [ExperimentRun(1, 1, {"A": "0", "B": "0"}), ExperimentRun(2, 1, {"A": "10", "B": "10"}),
            ExperimentRun(3, 1, {"A": "5", "B": "5"})]

    def _surface(self, tmp_path, monkeypatch, drawn, coefficients, factors=None):
        import doe.rsm as rsm
        monkeypatch.setattr(rsm, "fit_rsm", lambda *a, **k: _fake_model(coefficients))
        plot_rsm_surface(self.RUNS, {1: 1.0, 2: 2.0, 3: 1.5}, factors or self.FACTORS,
                         ["A", "B"], "y", str(tmp_path / "plots"))
        [surface] = drawn["surfaces"]
        return surface

    def test_a_reversed_interaction_and_no_intercept_or_slopes(self, tmp_path, monkeypatch,
                                                               drawn):
        """Only A^2 = -1, B^2 = 0.5 and, after them, B*A = 2: z = 2ab - a^2 +
        0.5b^2 with a = (A - 5) / 5 and b = (B - 5) / 5."""
        import numpy as np
        x, y, z = self._surface(tmp_path, monkeypatch, drawn,
                                {"A^2": -1.0, "B^2": 0.5, "B*A": 2.0})
        a, b = (x - 5) / 5, (y - 5) / 5
        np.testing.assert_allclose(z, 2 * a * b - a ** 2 + 0.5 * b ** 2, atol=1e-12)

    def test_a_factor_with_no_range_is_held_at_its_centre(self, tmp_path, monkeypatch, drawn):
        """A second factor A, listed last, with both levels 5: the grid is
        all 5 and A's code 0, so z = 1 + 3b whatever A's slope."""
        import numpy as np
        factors = self.FACTORS + [Factor("A", ["5", "5"], "continuous")]
        x, y, z = self._surface(tmp_path, monkeypatch, drawn,
                                {"intercept": 1.0, "A": 2.0, "B": 3.0}, factors)
        np.testing.assert_allclose(x, 5.0)
        np.testing.assert_allclose(z, 1 + 3 * (y - 5) / 5, atol=1e-12)

    def test_a_pair_whose_levels_are_not_numbers_is_skipped(self, tmp_path, monkeypatch, drawn):
        """A second factor A, listed last, with text levels: the pairs with A
        cannot be drawn and are passed over, and B against C still is."""
        import doe.rsm as rsm
        monkeypatch.setattr(rsm, "fit_rsm", lambda *a, **k: _fake_model({"intercept": 1.0}))
        factors = self.FACTORS + [Factor("C", ["0", "10"], "continuous"),
                                  Factor("A", ["x", "y"], "continuous")]
        runs = [ExperimentRun(r.run_id, 1, {**r.factor_values, "C": r.factor_values["A"]})
                for r in self.RUNS]
        out = tmp_path / "plots"
        paths = plot_rsm_surface(runs, {1: 1.0, 2: 2.0, 3: 1.5}, factors, ["A", "B", "C"], "y",
                                 str(out))
        assert paths == [str(out / "rsm_y_B_vs_C.png")]


def test_analyze_draws_the_main_effects_in_the_declared_level_order(tmp_path, saved):
    """analyze hands the config's factors to the main-effects plot: B,
    declared "low", "high", is drawn low first (alphabetically, high would
    come first). A 2 x 2 with y 1 | 2 (B low) and 5 | 8 (B high): means
    1.5 and 6.5."""
    import json

    from doe.analysis import analyze
    from doe.models import DesignMatrix, DOEConfig, ResponseVar
    cells = [("0", "low"), ("10", "low"), ("0", "high"), ("10", "high")]
    runs = [ExperimentRun(i, 1, {"A": a, "B": b}) for i, (a, b) in enumerate(cells, start=1)]
    (tmp_path / "res").mkdir()
    for i, y in enumerate([1.0, 2.0, 5.0, 8.0], start=1):
        (tmp_path / "res" / f"run_{i}.json").write_text(json.dumps({"y": y}))
    cfg = DOEConfig(factors=[Factor("A", ["0", "10"], "continuous"),
                             Factor("B", ["low", "high"], "categorical")],
                    fixed_factors={}, responses=[ResponseVar("y")], block_count=1,
                    test_script="", operation="full_factorial",
                    processed_directory=str(tmp_path / "p"), out_directory=str(tmp_path / "res"))
    analyze(DesignMatrix(runs, ["A", "B"], "full_factorial", {}), cfg, fit_rsm=False)
    [fig] = [f for f, path, _ in saved if path.endswith("main_effects_y.png")]
    line = fig.axes[1].lines[0]
    assert fig.axes[1].get_title() == "B"
    assert (list(line.get_xdata()), list(line.get_ydata())) == (["low", "high"], [1.5, 6.5])
