# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-032: assertions that kill mutmut's surviving mutants in ``doe/optimize.py``.

``doe optimize --multi`` (Derringer-Suich desirability) is checked on a 2²
factorial whose responses are exactly additive, so the linear fits are exact
and every desirability can be worked by hand: for "maximize" with bounds
[L, H], d = (y - L) / (H - L) clipped to [0, 1]; for "minimize",
d = (H - y) / (H - L); D is the weighted geometric mean of the d's.
docs/validation.md lists the mutants left as equivalent.
"""

import itertools
import json
import os

import pytest

from doe.mixture import fit_scheffe
from doe.models import DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar
from doe.optimize import multi_objective, recommend

# Coded corners (a, b) of the 2² factorial, as levels 0 / 1.
_CORNERS = [(-1, -1), (1, -1), (-1, 1), (1, 1)]


def _study(tmp_path, y1, y2, responses):
    """Write a 2² study whose run i has responses y1(a, b), y2(a, b)."""
    factors = [Factor("A", ["0", "1"], type="continuous"),
               Factor("B", ["0", "1"], type="continuous")]
    runs = []
    for i, (a, b) in enumerate(_CORNERS, start=1):
        runs.append(ExperimentRun(i, 1, {"A": str((a + 1) // 2), "B": str((b + 1) // 2)}))
        with open(os.path.join(tmp_path, f"run_{i}.json"), "w") as f:
            json.dump({"Y1": y1(a, b), "Y2": y2(a, b)}, f)
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=responses, block_count=1,
                    test_script="t.sh", operation="full_factorial",
                    processed_directory="", out_directory=str(tmp_path))
    matrix = DesignMatrix(runs=runs, factor_names=["A", "B"], operation="full_factorial")
    return matrix, cfg


# Y1 = 5 + 2a + b: 2, 6, 4, 8.  Y2 = 5 + a - 2b: 6, 8, 2, 4.
def _y1(a, b):
    return 5.0 + 2 * a + b


def _y2(a, b):
    return 5.0 + a - 2 * b


def _lines(out, start):
    """The lines after the heading *start*, up to the next blank line."""
    lines = [line.strip() for line in out.splitlines()]
    i = lines.index(start)
    block = []
    for line in lines[i + 1:]:
        if not line.strip():
            break
        block.append(line.strip())
    return block


class TestMultiObjectiveObservedRuns:
    def test_fixed_bounds(self, tmp_path, capsys):
        """Bounds [0, 10]: d1 = Y1/10, d2 = (10 - Y2)/10.

        Run 4: d = .8, .6, D = sqrt(.48) = .6928; run 3: sqrt(.32) = .5657;
        run 2: sqrt(.12) = .3464.  The grid cannot beat run 4: along b = 1,
        (6 + 2a)(7 - a) rises all the way to a = 1.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, [
            ResponseVar("Y1", "maximize", bounds=[0.0, 10.0]),
            ResponseVar("Y2", "minimize", bounds=[0.0, 10.0])])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Overall desirability: D = 0.6928" in out
        assert _lines(out, "Top 3 observed runs by overall desirability:") == [
            "1. Run #4 (D=0.6928): A=1, B=1",
            "2. Run #3 (D=0.5657): A=0, B=1",
            "3. Run #2 (D=0.3464): A=1, B=0"]
        assert "(from observed run #4)" in out
        rows = _lines(out, "Trade-off summary:")
        assert rows == ["Y1: 8.00 (best observed: 8.00, sacrifice: +0.00)",
                        "Y2: 4.00 (best observed: 2.00, sacrifice: +2.00)"]
        table = out.split("Direction")[1].splitlines()[2:4]
        assert table[0].split() == ["Y1", "1.0", "0.8000", "8.00", "↑"]
        assert table[1].split() == ["Y2", "1.0", "0.6000", "4.00", "↓"]
        assert _lines(out, "Model quality:") == ["Y1: R² = 1.0000 (linear)",
                                                 "Y2: R² = 1.0000 (linear)"]

    def test_weights(self, tmp_path, capsys):
        """Weights 2 and 1: D = (d1² d2)^(1/3).

        Run 4: (.64 x .6)^(1/3) = .7268; run 3: (.16 x .8)^(1/3) = .5040;
        run 2: (.36 x .2)^(1/3) = .4160.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, [
            ResponseVar("Y1", "maximize", weight=2.0, bounds=[0.0, 10.0]),
            ResponseVar("Y2", "minimize", weight=1.0, bounds=[0.0, 10.0])])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert _lines(out, "Top 3 observed runs by overall desirability:") == [
            "1. Run #4 (D=0.7268): A=1, B=1",
            "2. Run #3 (D=0.5040): A=0, B=1",
            "3. Run #2 (D=0.4160): A=1, B=0"]

    def test_bounds_from_the_data_with_a_five_percent_margin(self, tmp_path, capsys):
        """No bounds: [min - 5 %, max + 5 %] of the range, both [1.7, 8.3].

        Run 4: d1 = 6.3/6.6, d2 = 4.3/6.6, D = .7886;
        run 3: d1 = 2.3/6.6, d2 = 6.3/6.6, D = .57675;
        run 2: d1 = 4.3/6.6, d2 = 0.3/6.6, D = .1721.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, [
            ResponseVar("Y1", "maximize"), ResponseVar("Y2", "minimize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert _lines(out, "Top 3 observed runs by overall desirability:") == [
            "1. Run #4 (D=0.7886): A=1, B=1",
            "2. Run #3 (D=0.5768): A=0, B=1",
            "3. Run #2 (D=0.1721): A=1, B=0"]

    def test_a_response_at_its_lower_bound_has_zero_desirability(self, tmp_path, capsys):
        """Y1 bounds [4, 8]: run 1 (Y1 = 2) and run 3 (Y1 = 4, at the bound) get d1 = 0.

        Run 4: d1 = 1 (at the upper bound), d2 = .6, D = sqrt(.6) = .7746;
        run 2: d1 = .5, d2 = .2, D = sqrt(.1) = .3162; run 3: D = 0.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, [
            ResponseVar("Y1", "maximize", bounds=[4.0, 8.0]),
            ResponseVar("Y2", "minimize", bounds=[0.0, 10.0])])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert _lines(out, "Top 3 observed runs by overall desirability:") == [
            "1. Run #4 (D=0.7746): A=1, B=1",
            "2. Run #2 (D=0.3162): A=1, B=0",
            "3. Run #1 (D=0.0000): A=0, B=0"]

    def test_minimised_response_at_its_bounds(self, tmp_path, capsys):
        """Y2 bounds [2, 6]: run 3 (Y2 = 2) has d2 = 1, run 1 (Y2 = 6) d2 = 0.

        Bounds [0, 10] on Y1.  Run 3: sqrt(.4 x 1) = .6325; run 4: Y2 = 4,
        d2 = .5, sqrt(.8 x .5) = .6325 too, and the sort keeps run order on a
        tie; run 2: Y2 = 8 > 6, D = 0.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, [
            ResponseVar("Y1", "maximize", bounds=[0.0, 10.0]),
            ResponseVar("Y2", "minimize", bounds=[2.0, 6.0])])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert _lines(out, "Top 3 observed runs by overall desirability:") == [
            "1. Run #3 (D=0.6325): A=0, B=1",
            "2. Run #4 (D=0.6325): A=1, B=1",
            "3. Run #1 (D=0.0000): A=0, B=0"]


class TestMultiObjectiveGrid:
    def test_the_grid_finds_an_inside_compromise(self, tmp_path, capsys):
        """Y1 = 5 + 3a + b (max), Y2 = 5 + 3a - b (min), bounds [2, 8].

        At b = 1, d1 = (4 + 3a)/6 and d2 = (4 - 3a)/6, so D² = (16 - 9a²)/36
        is largest at a = 0: D = 4/6 = .6667, Y1 = 6, Y2 = 4.  The best run
        reaches only sqrt(1/6) = .4082.  A = 0.5 is coded 0 on the grid.
        """
        matrix, cfg = _study(
            tmp_path, lambda a, b: 5.0 + 3 * a + b, lambda a, b: 5.0 + 3 * a - b,
            [ResponseVar("Y1", "maximize", bounds=[2.0, 8.0]),
             ResponseVar("Y2", "minimize", bounds=[2.0, 8.0])])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Overall desirability: D = 0.6667" in out
        assert _lines(out, "Recommended settings:") == [
            "A = 0.5", "B = 1", "(from RSM model prediction)"]
        assert _lines(out, "Trade-off summary:") == [
            "Y1: 6.00 (best observed: 9.00, sacrifice: +3.00)",
            "Y2: 4.00 (best observed: 1.00, sacrifice: +3.00)"]
        assert _lines(out, "Top 3 observed runs by overall desirability:")[0] == \
            "1. Run #3 (D=0.4082): A=0, B=1"


def _surface_study(tmp_path, direction):
    """A 3³ factorial of an exact quadratic in coded a, b, c (levels 0, 1, 2):

    y = 10 + 2a - 3b + c + 0.5ab + 0.2ac - 0.4bc - 1.5a² + 0.8b² + 0.05c²
    """
    factors = [Factor(n, ["0", "2"], type="continuous") for n in "ABC"]
    runs = []
    for i, (a, b, c) in enumerate(itertools.product([-1, 0, 1], repeat=3), start=1):
        runs.append(ExperimentRun(i, 1, {"A": str(a + 1), "B": str(b + 1), "C": str(c + 1)}))
        y = (10 + 2 * a - 3 * b + c + 0.5 * a * b + 0.2 * a * c - 0.4 * b * c
             - 1.5 * a * a + 0.8 * b * b + 0.05 * c * c)
        with open(os.path.join(tmp_path, f"run_{i}.json"), "w") as f:
            json.dump({"Y": y}, f)
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar("Y", direction)],
                    block_count=1, test_script="t.sh", operation="full_factorial",
                    processed_directory="", out_directory=str(tmp_path))
    return DesignMatrix(runs, ["A", "B", "C"], "full_factorial"), cfg


class TestRecommend:
    def test_maximise_reports_the_exact_quadratic(self, tmp_path, capsys):
        """Every number below is worked from the generating polynomial.

        Best run: a = 1, b = -1, c = 1 (run 21), y = 15.45.  The linear fit's
        intercept is the mean, 10 - 1.5(2/3) + 0.8(2/3) + 0.05(2/3) = 9.5667.
        Curvature: A² concave, B² convex, C² (|0.05| < 0.1) negligible.
        Interactions above 0.3: A*B (+, synergistic), B*C (-, antagonistic).
        The importance ranks the level-mean ranges 6, 4, 2 of B, A, C.
        """
        matrix, cfg = _surface_study(tmp_path, "maximize")
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert _lines(out, "Best observed run: #21") == ["A = 2", "B = 0", "C = 2", "Value: 15.45"]
        assert "RSM Model (linear, R² = 0.9172, Adj R² = 0.9064):" in out
        assert "intercept                      +9.5667" in out
        assert "RSM Model (quadratic, R² = 1.0000, Adj R² = 1.0000):" in out
        assert _lines(out, "Curvature analysis:") == [
            "A                              coef=-1.5000  concave (has a maximum)",
            "B                              coef=+0.8000  convex (has a minimum)",
            "C                              coef=+0.0500  negligible curvature"]
        assert _lines(out, "Notable interactions:") == [
            "A*B                            coef=+0.5000  (synergistic)",
            "B*C                            coef=-0.4000  (antagonistic)"]
        assert _lines(out, "Predicted optimum (from quadratic model, at observed points):") == [
            "A = 2", "B = 0", "C = 2", "Predicted value: 15.4500"]
        assert "Model quality: Excellent fit — surface predictions are reliable." in out
        assert _lines(out, "Factor importance:") == [
            "1. B  (effect: 6.0, contribution: 50.0%)",
            "2. A  (effect: 4.0, contribution: 33.3%)",
            "3. C  (effect: 2.0, contribution: 16.7%)"]

    def test_minimise_reports_the_lowest_run_and_surface_point(self, tmp_path, capsys):
        """Lowest run: a = -1, b = 1, c = -1 (run 7), y = 3.45.

        It is the surface minimum too: y is concave in a (so an end), and at
        b = 1, c = -1 the slopes in b (-1.5) and c (+0.3) point out of the box.
        """
        matrix, cfg = _surface_study(tmp_path, "minimize")
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert _lines(out, "Best observed run: #7") == ["A = 0", "B = 2", "C = 0", "Value: 3.45"]
        assert _lines(out, "Surface optimum (via L-BFGS-B, quadratic model):") == [
            "A = 0", "B = 2", "C = 0", "Predicted value: 3.4500"]


def _mixture_study(tmp_path, points, ys, responses, constraints=()):
    names = "ABC"[:len(points[0])]
    factors = [Factor(n, ["0", "1"], type="continuous") for n in names]
    runs = []
    for i, (x, y) in enumerate(zip(points, ys), start=1):
        runs.append(ExperimentRun(i, 1, {n: repr(float(v)) for n, v in zip(names, x)}))
        with open(os.path.join(tmp_path, f"run_{i}.json"), "w") as f:
            json.dump(y, f)
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=responses, block_count=1,
                    test_script="t.sh", operation="mixture_simplex_centroid",
                    processed_directory="", out_directory=str(tmp_path),
                    constraints=list(constraints))
    return DesignMatrix(runs, list(names), "mixture_simplex_centroid"), cfg


# Simplex-centroid points for three components, and the exact quadratic
# y = A + 2B + 3C + 8AC at each: 1, 2, 3, 1.5, 4, 2.5, 2 + 8/9.
_CENTROID = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (.5, .5, 0), (.5, 0, .5), (0, .5, .5),
             (1 / 3, 1 / 3, 1 / 3)]


def _quad(a, b, c):
    return a + 2 * b + 3 * c + 8 * a * c


class TestRecommendMixture:
    def test_scheffe_optimum_on_an_edge(self, tmp_path, capsys):
        """On the edge A-C, y = 3 + 6a - 8a² is largest at a = 3/8: y = 4.125.

        Inside the simplex dy/db = -1 - 8a < 0, so B stays at 0; the edge
        beats every vertex (3 at most).
        """
        matrix, cfg = _mixture_study(tmp_path, _CENTROID,
                                     [{"Y": _quad(*p)} for p in _CENTROID],
                                     [ResponseVar("Y", "maximize")])
        recommend(matrix, cfg, results_dir=str(tmp_path), response_name="Y")
        out = capsys.readouterr().out
        assert "Scheffé model (quadratic, R² = 1.0000, Adj R² = 1.0000):" in out
        coefs = _lines(out, "Coefficients:")
        assert [line.split()[0] for line in coefs] == ["A", "B", "C", "A*B", "A*C", "B*C"]
        assert [float(line.split()[1]) for line in coefs] == pytest.approx(
            [1, 2, 3, 0, 8, 0], abs=1e-9)
        assert coefs[0].split()[1] == "+1.0000"
        assert "Model quality: Excellent fit — surface predictions are reliable." in out
        assert _lines(out, "Mixture optimum (Scheffé quadratic model, searched over the "
                           "simplex: every component >= 0, proportions adding to 1):") == [
            "A = 0.375   (proportion 0.3750)", "B = 0   (proportion 0.0000)",
            "C = 0.625   (proportion 0.6250)", "Predicted value: 4.1250"]

    def test_scheffe_minimum_is_the_pure_component(self, tmp_path, capsys):
        """The smallest pure blend is A (y = 1); along every edge y only rises."""
        matrix, cfg = _mixture_study(tmp_path, _CENTROID,
                                     [{"Y": _quad(*p)} for p in _CENTROID],
                                     [ResponseVar("Y", "minimize")])
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Best observed run: #1" in out
        block = _lines(out, "Mixture optimum (Scheffé quadratic model, searched over the "
                            "simplex: every component >= 0, proportions adding to 1):")
        assert block[0] == "A = 1   (proportion 1.0000)"
        assert block[-1] == "Predicted value: 1.0000"

    def test_constrained_optimum_on_the_lattice(self, tmp_path, capsys):
        """C <= 0.5: on the edge A-C, y = 3 + 6a - 8a² at a = 0.5 is 4.0.

        The best lattice point with C at most 0.5 is A = C = 0.5 (with B = 0:
        moving share to B costs 1 + 8a per unit).
        """
        matrix, cfg = _mixture_study(tmp_path, _CENTROID,
                                     [{"Y": _quad(*p)} for p in _CENTROID],
                                     [ResponseVar("Y", "maximize")], constraints=["C <= 0.5"])
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        heading = [line for line in out.splitlines()
                   if "Mixture optimum within the constraints" in line]
        assert len(heading) == 1
        assert "(Scheffé quadratic model, best point of a simplex lattice of step 1/100" \
            in heading[0]
        block = _lines(out, heading[0].strip())
        assert block[:3] == ["A = 0.5   (proportion 0.5000)", "B = 0   (proportion 0.0000)",
                             "C = 0.5   (proportion 0.5000)"]
        assert block[3] == "Predicted value: 4.0000"

    def test_constrained_minimum_on_the_lattice(self, tmp_path, capsys):
        """Minimise with A <= 0.5: along the edge A-B y = 2 - a, so the best
        allowed point is A = B = 0.5, y = 1.5."""
        matrix, cfg = _mixture_study(tmp_path, _CENTROID,
                                     [{"Y": _quad(*p)} for p in _CENTROID],
                                     [ResponseVar("Y", "minimize")], constraints=["A <= 0.5"])
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        heading = [line for line in out.splitlines()
                   if "Mixture optimum within the constraints" in line][0]
        block = _lines(out, heading.strip())
        assert block[:4] == ["A = 0.5   (proportion 0.5000)", "B = 0.5   (proportion 0.5000)",
                             "C = 0   (proportion 0.0000)", "Predicted value: 1.5000"]


class TestMultiObjectiveMixture:
    # Y1 = Y2 = 10A + 20B on the line A + B = 1: 10, 20, 15, 12.5.  The
    # fourth run's result is missing (read with partial=True).
    _LINE = [(1, 0), (0, 1), (.5, .5), (.75, .25)]

    def _run(self, tmp_path, capsys, responses, constraints=()):
        ys = [{"Y1": 10 * a + 20 * b, "Y2": 10 * a + 20 * b} for a, b in self._LINE]
        matrix, cfg = _mixture_study(tmp_path, self._LINE, ys, responses, constraints)
        os.remove(os.path.join(tmp_path, "run_4.json"))
        multi_objective(matrix, cfg, results_dir=str(tmp_path), partial=True)
        return capsys.readouterr().out

    _SETTINGS = "Recommended settings (every component >= 0, proportions adding to 1):"

    def test_bounds_from_the_data(self, tmp_path, capsys):
        """No bounds: [9.5, 20.5].  At share b of B, d1 = (0.5 + 10b)/11 and
        d2 = (10.5 - 10b)/11; their product peaks at b = 1/2: D = 5.5/11 = .5.

        A response with no data at all (Y0, listed first) is skipped, not the
        end of the list.
        """
        out = self._run(tmp_path, capsys, [ResponseVar("Y0", "maximize"),
                                           ResponseVar("Y1", "maximize", unit="g"),
                                           ResponseVar("Y2", "minimize")])
        assert "Warning: no Scheffé model for response 'Y0', skipping." in out
        assert "searched over a simplex lattice of step 1/100" in out
        assert "Overall desirability: D = 0.5000" in out
        assert "Note: the unconstrained optimum" not in out
        assert _lines(out, self._SETTINGS) == [
            "A = 0.5   (proportion 0.5000)", "B = 0.5   (proportion 0.5000)",
            "(from the Scheffé models' predictions)"]
        table = out.split("Direction")[1].splitlines()[2:4]
        assert table[0] == "Y1                           1.0       0.5000       15.00 g   ↑"
        assert table[1] == "Y2                           1.0       0.5000       15.00   ↓"
        assert _lines(out, "Model quality:") == ["Y1: R² = 1.0000 (Scheffé linear)",
                                                 "Y2: R² = 1.0000 (Scheffé linear)"]

    def test_weights_with_fixed_bounds(self, tmp_path, capsys):
        """Bounds [10, 20]: d1 = b, d2 = 1 - b.  Weights 3 and 1: b³(1 - b)
        peaks at b = 3/4, D = (27/256)^(1/4) = .5699."""
        out = self._run(tmp_path, capsys, [
            ResponseVar("Y1", "maximize", weight=3.0, bounds=[10.0, 20.0]),
            ResponseVar("Y2", "minimize", weight=1.0, bounds=[10.0, 20.0])])
        assert "Overall desirability: D = 0.5699" in out
        assert _lines(out, self._SETTINGS)[:2] == [
            "A = 0.25   (proportion 0.2500)", "B = 0.75   (proportion 0.7500)"]

    def test_desirability_is_capped_at_one(self, tmp_path, capsys):
        """Y1 bounds [10, 15]: d1 = min(1, 2b).  Weights 3 and 1 with d2 = 1 - b:
        8b³(1 - b) would peak at b = 3/4, but d1 stops at 1 from b = 1/2, after
        which D only falls: D = (1 x 0.5)^(1/4) = .8409 at b = 1/2."""
        out = self._run(tmp_path, capsys, [
            ResponseVar("Y1", "maximize", weight=3.0, bounds=[10.0, 15.0]),
            ResponseVar("Y2", "minimize", weight=1.0, bounds=[10.0, 20.0])])
        assert "Overall desirability: D = 0.8409" in out
        assert _lines(out, self._SETTINGS)[:2] == [
            "A = 0.5   (proportion 0.5000)", "B = 0.5   (proportion 0.5000)"]

    def test_constraint_and_its_note(self, tmp_path, capsys):
        """As the weighted case, with B <= 0.25: the best allowed point is
        b = 1/4, D = (1/64 x 3/4)^(1/4) = .3290; the note gives .5699."""
        out = self._run(tmp_path, capsys, [
            ResponseVar("Y1", "maximize", weight=3.0, bounds=[10.0, 20.0]),
            ResponseVar("Y2", "minimize", weight=1.0, bounds=[10.0, 20.0])],
            constraints=["B <= 0.25"])
        assert "Overall desirability: D = 0.3290" in out
        assert ("Note: the unconstrained optimum (D = 0.5699) breaks a constraint; "
                "these settings are the best that satisfy every one.") in out
        assert _lines(out, self._SETTINGS)[:2] == [
            "A = 0.75   (proportion 0.7500)", "B = 0.25   (proportion 0.2500)"]


class TestSmallRules:
    def test_model_quality_thresholds_are_strict(self):
        from doe.optimize import model_quality
        assert model_quality(0.9).startswith("Good fit")
        assert model_quality(0.7).startswith("Moderate fit")
        assert model_quality(0.5).startswith("Weak fit")
        assert model_quality(0.95, lof_p=0.05).startswith("Excellent fit")

    def test_equal_adjusted_r_squared_keeps_the_linear_model(self):
        from types import SimpleNamespace

        from doe.optimize import better_model
        lin, quad = SimpleNamespace(adj_r_squared=0.8), SimpleNamespace(adj_r_squared=0.8)
        assert better_model(lin, quad) == (lin, "linear")

    def test_grid_ends_of_levels_starting_and_ending_alike(self):
        """Levels 5, 1, 5 do not fall: the grid runs 1 to 5."""
        from doe.optimize import _grid_ends
        assert _grid_ends(Factor("X", ["5", "1", "5"], type="continuous")) == (1.0, 5.0)

    def test_lattice_steps(self):
        """C(m + 1, 1) = m + 1 points for two components: limit 51 gives m = 50;
        with five components even m = 2 (15 points) is over a limit of 3."""
        from doe.optimize import _lattice_steps
        assert _lattice_steps(2, limit=51) == 50
        assert _lattice_steps(5, limit=3) == 1

    def test_lack_of_fit_with_one_pure_error_df(self):
        """Runs at x = 0, 0, 1, 2 with y = 0, 2, 4, 1: one replicated pair.

        A straight line through (0, 0), (0, 2), (1, 4), (2, 1): mean x 0.75,
        mean y 1.75, Sxx = 2.75, Sxy = 0.75, Syy = 8.75, so its residual SS is
        Syy - Sxy²/Sxx = 8.75 - 0.5625/2.75 = 94/11.  Pure error: the pair
        (0, 2), SS 2 on 1 df; lack of fit 94/11 - 2 = 72/11 on 3 settings - 2
        terms = 1 df: F = (72/11) / 2 = 36/11.
        """
        from scipy.stats import f as f_dist

        from doe.optimize import _lack_of_fit_p
        runs = [ExperimentRun(i, 1, {"x": x}) for i, x in enumerate(["0", "0", "1", "2"], 1)]
        ys = {1: 0.0, 2: 2.0, 3: 4.0, 4: 1.0}
        got = _lack_of_fit_p(94 / 11, 2, runs, ys, ["x"])
        assert got == pytest.approx(f_dist.sf(36 / 11, 1, 1))

    def test_scheffe_lack_of_fit(self):
        """A linear blend fitted to x2 = 0, 0, 1, 1, .5, .5 with y = 10, 12,
        20, 22, 19, 21.  As a line in x2: slope 10, 12.333 at x2 = 0, residual
        SS 82/3; pure error 2 + 2 + 2 = 6 on 3 df; lack of fit 64/3 on 1 df:
        F = (64/3) / 2 = 32/3."""
        from scipy.stats import f as f_dist

        from doe.optimize import scheffe_lack_of_fit_p
        xs = [0, 0, 1, 1, .5, .5]
        ys = [10.0, 12.0, 20.0, 22.0, 19.0, 21.0]
        runs = [ExperimentRun(i, 1, {"A": repr(1.0 - x), "B": repr(float(x))})
                for i, x in enumerate(xs, 1)]
        resp = dict(zip(range(1, 7), ys))
        model = fit_scheffe(runs, resp, ["A", "B"], model_form="linear")
        assert scheffe_lack_of_fit_p(model, runs, resp, ["A", "B"]) == \
            pytest.approx(f_dist.sf(32 / 3, 1, 3))

