# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-040: the whole printed reports of ``doe optimize`` and its relatives.

DOE-032's tests pinned the values these reports compute; mutmut's survivors
in them were mostly the words around the values (a heading's case, a unit
dropped, a rule one character longer) and the branches that print a message
and stop. These tests compare the whole output, line for line, on studies
whose every number is worked by hand in the docstring, so a change to a word
or a value is caught alike. docs/mutation-survivors.txt lists the mutants
that are left and why.
"""

import itertools
import json
import os

import pytest

from doe.models import DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar
from doe.optimize import model_quality, multi_objective, recommend

from .test_mutation_optimize import _CENTROID, _mixture_study, _quad, _study, _y1, _y2

_BANNER = """\
============================================================
MULTI-OBJECTIVE OPTIMIZATION
Method: Derringer-Suich Desirability Function
============================================================
"""

_HEADER = """\
Response                  Weight Desirability    Predicted  Direction
---------------------------------------------------------------------
"""

_B10 = {"bounds": [0.0, 10.0]}


def _two(**kw):
    """Y1 maximised and Y2 minimised, both with bounds [0, 10]."""
    return [ResponseVar("Y1", "maximize", **_B10, **kw.get("y1", {})),
            ResponseVar("Y2", "minimize", **_B10, **kw.get("y2", {}))]


# Y1 = 5 + 2a + b: 2, 6, 4, 8.  Y2 = 5 + a - 2b: 6, 8, 2, 4 (runs 1 to 4).
# With bounds [0, 10], d1 = Y1/10 and d2 = (10 - Y2)/10: run 4 D = sqrt(.48)
# = .6928, run 3 sqrt(.32) = .5657, run 2 sqrt(.12) = .3464, run 1
# sqrt(.08) = .2828.  No grid point beats run 4: along b = 1,
# (6 + 2a)(7 - a) rises all the way to a = 1.
_RUN_4 = _BANNER + """
Overall desirability: D = 0.6928

""" + _HEADER + """\
Y1                           1.0       0.8000        8.00   ↑
Y2                           1.0       0.6000        4.00   ↓

Recommended settings:
  A = 1
  B = 1
  (from observed run #4)

Trade-off summary:
  Y1: 8.00 (best observed: 8.00, sacrifice: +0.00)
  Y2: 4.00 (best observed: 2.00, sacrifice: +2.00)

Model quality:
  Y1: R² = 1.0000 (linear)
  Y2: R² = 1.0000 (linear)

Top 3 observed runs by overall desirability:
  1. Run #4 (D=0.6928): A=1, B=1
  2. Run #3 (D=0.5657): A=0, B=1
  3. Run #2 (D=0.3464): A=1, B=0
"""


class TestMultiObjectiveReport:
    def test_best_observed_run(self, tmp_path, capsys):
        matrix, cfg = _study(tmp_path, _y1, _y2, _two())
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == _RUN_4

    def test_results_directory_defaults_to_results(self, tmp_path, capsys, monkeypatch):
        """No directory given and none in the configuration: ./results."""
        matrix, cfg = _study(tmp_path, _y1, _y2, _two())
        os.mkdir(tmp_path / "results")
        for i in range(1, 5):
            os.rename(tmp_path / f"run_{i}.json", tmp_path / "results" / f"run_{i}.json")
        cfg.out_directory = ""
        monkeypatch.chdir(tmp_path)
        multi_objective(matrix, cfg)
        assert capsys.readouterr().out == _RUN_4

    def test_a_missing_result_is_an_error_unless_partial(self, tmp_path):
        matrix, cfg = _study(tmp_path, _y1, _y2, _two())
        os.remove(tmp_path / "run_2.json")
        with pytest.raises(FileNotFoundError, match=r"run IDs: \[2\]"):
            multi_objective(matrix, cfg, results_dir=str(tmp_path))

    def test_grid_optimum_with_units(self, tmp_path, capsys):
        """Y1 = 5 + 3a + b (max), Y2 = 5 + 3a - b (min), bounds [2, 8].

        At b = 1, D² = (4 + 3a)(4 - 3a)/36 is largest at a = 0 (A = 0.5):
        D = 4/6, Y1 = 6, Y2 = 4.  Runs 3 and 4 tie at sqrt(1/6) = .4082
        (run 3: Y1 = 3, Y2 = 1 below its low bound; run 4: Y1 = 9 above its
        high one, Y2 = 7) and keep their order; run 1 has Y1 = 1, d1 = 0.
        """
        matrix, cfg = _study(
            tmp_path, lambda a, b: 5.0 + 3 * a + b, lambda a, b: 5.0 + 3 * a - b,
            [ResponseVar("Y1", "maximize", bounds=[2.0, 8.0], unit="g"),
             ResponseVar("Y2", "minimize", bounds=[2.0, 8.0])])
        cfg.factors[0].unit = "mm"
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == _BANNER + """
Overall desirability: D = 0.6667

""" + _HEADER + """\
Y1                           1.0       0.6667        6.00 g   ↑
Y2                           1.0       0.6667        4.00   ↓

Recommended settings:
  A = 0.5 mm
  B = 1
  (from RSM model prediction)

Trade-off summary:
  Y1: 6.00 (best observed: 9.00, sacrifice: +3.00)
  Y2: 4.00 (best observed: 1.00, sacrifice: +3.00)

Model quality:
  Y1: R² = 1.0000 (linear)
  Y2: R² = 1.0000 (linear)

Top 3 observed runs by overall desirability:
  1. Run #3 (D=0.4082): A=0, B=1
  2. Run #4 (D=0.4082): A=1, B=1
  3. Run #1 (D=0.0000): A=0, B=0
"""

    def test_one_response_is_not_enough(self, tmp_path, capsys):
        matrix, cfg = _study(tmp_path, _y1, _y2, [ResponseVar("Y1", "maximize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == (
            "Multi-objective optimization requires at least 2 responses.\n"
            "Use 'doe optimize' without --multi for single-response optimization.\n")

    def test_one_response_with_data_is_not_enough(self, tmp_path, capsys):
        matrix, cfg = _study(tmp_path, _y1, _y2, [ResponseVar("Y1", "maximize"),
                                                  ResponseVar("Y0", "minimize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == (
            "Warning: no data for response 'Y0', skipping.\n"
            "Not enough responses with data for multi-objective optimization.\n")

    def test_a_response_without_data_is_skipped_everywhere(self, tmp_path, capsys):
        """Y0 has no data, and run 4 has no Y2.

        The observed runs ranked are 1 to 3 (those with both responses):
        run 3 .5657, run 2 .3464, run 1 sqrt(.2 x .4) = .2828.  Y2's line
        through runs 1 to 3 is still 5 + a - 2b, so the grid finds run 4's
        corner, D = .6928, from the models.  Before DOE-040 a response with
        no data ruled every grid point out, and the report fell back on run 3.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, [ResponseVar("Y0", "maximize")] + _two())
        with open(tmp_path / "run_4.json", "w") as f:
            json.dump({"Y1": 8.0}, f)
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == (
            "Warning: no data for response 'Y0', skipping.\n" + _BANNER + """
Overall desirability: D = 0.6928

""" + _HEADER + """\
Y1                           1.0       0.8000        8.00   ↑
Y2                           1.0       0.6000        4.00   ↓

Recommended settings:
  A = 1
  B = 1
  (from RSM model prediction)

Trade-off summary:
  Y1: 8.00 (best observed: 8.00, sacrifice: +0.00)
  Y2: 4.00 (best observed: 2.00, sacrifice: +2.00)

Model quality:
  Y1: R² = 1.0000 (linear)
  Y2: R² = 1.0000 (linear)

Top 3 observed runs by overall desirability:
  1. Run #3 (D=0.5657): A=0, B=1
  2. Run #2 (D=0.3464): A=1, B=0
  3. Run #1 (D=0.2828): A=0, B=0
""")

    def test_constraint_moves_the_optimum_and_says_so(self, tmp_path, capsys):
        """B <= 0.5 rules out runs 3 and 4 (B = 1) and the grid's b > 0.

        At b = 0, D² = (5 + 2a)(5 - a)/100 rises to a = 1 (its peak is at
        a = 1.25): D = sqrt(.28) = .5292, Y1 = 7, Y2 = 6.  The note gives
        run 4's .6928.
        """
        matrix, cfg = _study(tmp_path, _y1, _y2, _two())
        cfg.constraints = ["B <= 0.5"]
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == _BANNER + """
Overall desirability: D = 0.5292
Note: the unconstrained optimum (D = 0.6928) breaks a constraint; these settings are the best that satisfy every one.

""" + _HEADER + """\
Y1                           1.0       0.7000        7.00   ↑
Y2                           1.0       0.4000        6.00   ↓

Recommended settings:
  A = 1
  B = 0.5
  (from RSM model prediction)

Trade-off summary:
  Y1: 7.00 (best observed: 8.00, sacrifice: +1.00)
  Y2: 6.00 (best observed: 2.00, sacrifice: +4.00)

Model quality:
  Y1: R² = 1.0000 (linear)
  Y2: R² = 1.0000 (linear)

Top 3 observed runs by overall desirability:
  1. Run #4 (D=0.6928): A=1, B=1
  2. Run #3 (D=0.5657): A=0, B=1
  3. Run #2 (D=0.3464): A=1, B=0
"""

    def test_nothing_satisfies_the_constraints(self, tmp_path, capsys):
        matrix, cfg = _study(tmp_path, _y1, _y2, _two())
        cfg.constraints = ["A > 5"]
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == _BANNER + (
            "\nNo observed run and no grid point satisfies the constraints: "
            "there are no settings to recommend.\n")

    def test_a_constant_response_is_fully_desirable(self, tmp_path, capsys):
        """Y2 is 3 in every run and has no bounds: its range is empty, so
        d2 = 1 everywhere and D = sqrt(d1): run 4 sqrt(.8) = .8944, run 2
        sqrt(.6) = .7746, run 3 sqrt(.4) = .6325."""
        matrix, cfg = _study(tmp_path, _y1, lambda a, b: 3.0, [
            ResponseVar("Y1", "maximize", **_B10), ResponseVar("Y2", "minimize")])
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Overall desirability: D = 0.8944\n" in out
        assert "Y2                           1.0       1.0000        3.00   ↓\n" in out
        assert out.endswith("""\
Top 3 observed runs by overall desirability:
  1. Run #4 (D=0.8944): A=1, B=1
  2. Run #2 (D=0.7746): A=1, B=0
  3. Run #3 (D=0.6325): A=0, B=1
""")

    def test_zero_weights_give_zero_desirability(self, tmp_path, capsys):
        """Weights that add to 0 leave no geometric mean: D = 0 for every
        run and grid point, and the first run is reported (a stable sort)."""
        matrix, cfg = _study(tmp_path, _y1, _y2, _two(y1={"weight": 0.0},
                                                      y2={"weight": 0.0}))
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Overall desirability: D = 0.0000\n" in out
        assert "  (from observed run #1)\n" in out
        assert "Y1                           0.0       0.2000        2.00   ↑\n" in out


# A 2² factorial in A, B (levels 0.5 and 1.5, coded a, b) with three centre
# runs, of y = 10 + 2a + 0.5b + 0.4ab - 1.2a² - 1.2b² plus 0.1, -0.1, 0 at
# the centres: corners 5.5, 8.7, 5.7, 10.5; centres 10.1, 9.9, 10.0.
_CENTRE_Y = [5.5, 8.7, 5.7, 10.5, 10.1, 9.9, 10.0]

# The linear fit: intercept the mean, 60.4/7 = 8.6286; A = (-5.5 + 8.7 - 5.7
# + 10.5)/4 = 2, B = (-5.5 - 8.7 + 5.7 + 10.5)/4 = 0.5.  Its regression SS
# is 4(2²) + 4(0.5²) = 17 of a total 27.5343: R² = .6174, adjusted
# 1 - (10.5343/4)/(27.5343/6) = .4261.  The quadratic fits the five
# settings exactly, leaving the centres' pure error .02: R² = .9993,
# adjusted 1 - (.02/2)/(27.5343/6) = .9978.  Only the sum of the squares'
# coefficients is estimable (corner mean minus centre, -2.4), so the
# surface has no located optimum.  The importance is each factor's range of
# level means: A 10.0 - 5.6 = 4.4, B 10.0 - 7.1 = 2.9 (60.3% and 39.7%).
_CURVATURE_NOTE = (
    "The squared terms A^2, B^2 are not separately estimable (the runs give "
    "them 1 degree of freedom between them, as centre points do), so the "
    "surface's curvature is known only in total and it has no located optimum; "
    "add axial runs (doe augment) to estimate each one")


def _centre_study(tmp_path, responses, constraints=()):
    factors = [Factor("A", ["0.5", "1.5"], type="continuous"),
               Factor("B", ["0.5", "1.5"], type="continuous")]
    points = [(-1, -1), (1, -1), (-1, 1), (1, 1), (0, 0), (0, 0), (0, 0)]
    runs = []
    for i, ((a, b), y) in enumerate(zip(points, _CENTRE_Y), start=1):
        runs.append(ExperimentRun(i, 1, {"A": repr(1 + a / 2), "B": repr(1 + b / 2)}))
        with open(tmp_path / f"run_{i}.json", "w") as f:
            json.dump({"Y": y}, f)
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=responses, block_count=1,
                    test_script="t.sh", operation="full_factorial", processed_directory="",
                    out_directory=str(tmp_path), constraints=list(constraints))
    return DesignMatrix(runs, ["A", "B"], "full_factorial"), cfg


def _recommend_report(direction, best, optimum, where="at observed points"):
    return f"""\
=== Optimization: Y ===
Direction: {direction}

{best}
RSM Model (linear, R² = 0.6174, Adj R² = 0.4261):
  Coefficients:
    intercept                      +8.6286
    A                              +2.0000
    B                              +0.5000

RSM Model (quadratic, R² = 0.9993, Adj R² = 0.9978):
  Coefficients:
    intercept                      +10.0000
    A                              +2.0000
    B                              +0.5000
    A*B                            +0.4000
    A^2+B^2                        -2.4000

  Curvature analysis:
    total curvature                coef=-2.4000  centre above the corners
    Note: {_CURVATURE_NOTE}.

  Notable interactions:
    A*B                            coef=+0.4000  (synergistic)

  Predicted optimum (from quadratic model, {where}):
{optimum}
  Surface optimum not found (L-BFGS-B, quadratic model):
    {_CURVATURE_NOTE}.

  Model quality: Excellent fit — surface predictions are reliable.

Factor importance:
  1. A  (effect: 4.4, contribution: 60.3%)
  2. B  (effect: 2.9, contribution: 39.7%)

"""


class TestRecommendReport:
    def test_pooled_curvature(self, tmp_path, capsys):
        matrix, cfg = _centre_study(tmp_path, [ResponseVar("Y", "maximize")])
        recommend(matrix, cfg, results_dir=str(tmp_path))
        assert capsys.readouterr().out == _recommend_report(
            "maximize",
            "Best observed run: #4\n  A = 1.5\n  B = 1.5\n  Value: 10.5\n",
            "    A = 1.5\n    B = 1.5\n    Predicted value: 10.5000\n")

    def test_constraint_and_a_response_without_data(self, tmp_path, capsys, monkeypatch):
        """Z has no data and is skipped, not the end of the list.  Minimising
        Y with A <= 1: the lowest run, 1, is allowed anyway.  The results
        are read from ./results when no directory is given."""
        matrix, cfg = _centre_study(tmp_path, [ResponseVar("Z", "maximize"),
                                               ResponseVar("Y", "minimize")],
                                    constraints=["A <= 1"])
        os.mkdir(tmp_path / "results")
        for i in range(1, 8):
            os.rename(tmp_path / f"run_{i}.json", tmp_path / "results" / f"run_{i}.json")
        cfg.out_directory = ""
        monkeypatch.chdir(tmp_path)
        recommend(matrix, cfg)
        assert capsys.readouterr().out == (
            "Warning: no data found for response 'Z', skipping.\n" + _recommend_report(
                "minimize",
                "Best observed run: #1\n  A = 0.5\n  B = 0.5\n  Value: 5.5\n",
                "    A = 0.5\n    B = 0.5\n    Predicted value: 5.5000\n",
                where="at observed points within the constraints"))

    def test_the_best_allowed_run_is_the_predicted_optimum(self, tmp_path, capsys):
        """Maximising with A <= 1: the best allowed runs are the centres,
        predicted at 10.0 (their mean)."""
        matrix, cfg = _centre_study(tmp_path, [ResponseVar("Y", "maximize")],
                                    constraints=["A <= 1"])
        recommend(matrix, cfg, results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert ("  Predicted optimum (from quadratic model, at observed points within "
                "the constraints):\n    A = 1.0\n    B = 1.0\n    Predicted value: 10.0000\n\n"
                in out)

    def test_unknown_response_and_missing_results(self, tmp_path):
        matrix, cfg = _centre_study(tmp_path, [ResponseVar("Y", "maximize")])
        with pytest.raises(ValueError, match="response 'Q' not found in config"):
            recommend(matrix, cfg, results_dir=str(tmp_path), response_name="Q")
        os.remove(tmp_path / "run_3.json")
        with pytest.raises(FileNotFoundError, match=r"run IDs: \[3\]"):
            recommend(matrix, cfg, results_dir=str(tmp_path))


def _mixture_report(out):
    """The printed report, with a zero coefficient's sign (from rounding
    error in the fit) made '+'."""
    return out.replace("-0.0000", "+0.0000")


_SCHEFFE_COEFFICIENTS = """\
Scheffé model (quadratic, R² = 1.0000, Adj R² = 1.0000):
  Coefficients:
    A                              +1.0000
    B                              +2.0000
    C                              +3.0000
    A*B                            +0.0000
    A*C                            +8.0000
    B*C                            +0.0000

"""

_BEST_RUN_5 = """\
=== Optimization: Y ===
Direction: maximize

Best observed run: #5
  A = 0.5
  B = 0.0
  C = 0.5
  Value: 4.0

"""


class TestRecommendMixtureReport:
    """y = A + 2B + 3C + 8AC on the simplex centroid (see test_mutation_optimize)."""

    def _run(self, tmp_path, capsys, points, constraints=()):
        matrix, cfg = _mixture_study(tmp_path, points, [{"Y": _quad(*p)} for p in points],
                                     [ResponseVar("Y", "maximize")], constraints)
        recommend(matrix, cfg, results_dir=str(tmp_path))
        return _mixture_report(capsys.readouterr().out)

    def test_optimum_on_an_edge(self, tmp_path, capsys):
        """On the edge A-C, 3 + 6a - 8a² peaks at a = 3/8: 4.125."""
        assert self._run(tmp_path, capsys, _CENTROID) == _BEST_RUN_5 + _SCHEFFE_COEFFICIENTS + """\
  Mixture optimum (Scheffé quadratic model, searched over the simplex: every component >= 0, proportions adding to 1):
    A = 0.375   (proportion 0.3750)
    B = 0   (proportion 0.0000)
    C = 0.625   (proportion 0.6250)
    Predicted value: 4.1250

  Model quality: Excellent fit — surface predictions are reliable.

"""

    def test_constrained_optimum(self, tmp_path, capsys):
        """C <= 0.5: the edge's 3 + 6a - 8a² at a = 0.5 is 4.0."""
        out = self._run(tmp_path, capsys, _CENTROID, constraints=["C <= 0.5"])
        assert out == _BEST_RUN_5 + _SCHEFFE_COEFFICIENTS + """\
  Mixture optimum within the constraints (Scheffé quadratic model, best point of a simplex lattice of step 1/100 that satisfies every constraint):
    A = 0.5   (proportion 0.5000)
    B = 0   (proportion 0.0000)
    C = 0.5   (proportion 0.5000)
    Predicted value: 4.0000
    Note: The unconstrained optimum (A=0.375, B=0, C=0.625) breaks the constraint 'C <= 0.5'; this is the best lattice point that satisfies every constraint.

  Model quality: Excellent fit — surface predictions are reliable.

"""

    def test_saturated_model(self, tmp_path, capsys):
        """Three pure blends fit A + 2B + 3C exactly with nothing left over:
        no R², no model quality, and the best blend is pure C."""
        assert self._run(tmp_path, capsys, _CENTROID[:3]) == """\
=== Optimization: Y ===
Direction: maximize

Best observed run: #3
  A = 0.0
  B = 0.0
  C = 1.0
  Value: 3.0

Scheffé model (linear, saturated: no run is left to judge the fit):
  Coefficients:
    A                              +1.0000
    B                              +2.0000
    C                              +3.0000

  Mixture optimum (Scheffé linear model, searched over the simplex: every component >= 0, proportions adding to 1):
    A = 0   (proportion 0.0000)
    B = 0   (proportion 0.0000)
    C = 1   (proportion 1.0000)
    Predicted value: 3.0000

"""


_MIXTURE_BANNER = """\
============================================================
MULTI-OBJECTIVE OPTIMIZATION (mixture)
Method: Derringer-Suich Desirability Function, Scheffé models,
        searched over a simplex lattice of step 1/100
============================================================

"""

# Y1 = Y2 = 10A + 20B on the line A + B = 1 (runs 10, 20, 15, 12.5); Y3 = 7.
_LINE = [(1, 0), (0, 1), (.5, .5), (.75, .25)]
_LINE_YS = [{"Y1": 10 * a + 20 * b, "Y2": 10 * a + 20 * b, "Y3": 7.0} for a, b in _LINE]


class TestMultiObjectiveMixtureReport:
    def _run(self, tmp_path, capsys, responses, constraints=(), units=False):
        matrix, cfg = _mixture_study(tmp_path, _LINE, _LINE_YS, responses, constraints)
        if units:
            cfg.factors[0].unit = "kg"
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        return capsys.readouterr().out

    def test_report_with_units(self, tmp_path, capsys):
        """Bounds from the data, [9.5, 20.5]: D peaks at b = 1/2, D = .5
        (test_mutation_optimize works it).  Y0 has no data."""
        out = self._run(tmp_path, capsys, [ResponseVar("Y0", "maximize"),
                                           ResponseVar("Y1", "maximize", unit="g"),
                                           ResponseVar("Y2", "minimize")], units=True)
        assert out == ("Warning: no Scheffé model for response 'Y0', skipping.\n"
                       + _MIXTURE_BANNER + """\
Overall desirability: D = 0.5000

""" + _HEADER + """\
Y1                           1.0       0.5000       15.00 g   ↑
Y2                           1.0       0.5000       15.00   ↓

Recommended settings (every component >= 0, proportions adding to 1):
  A = 0.5 kg   (proportion 0.5000)
  B = 0.5   (proportion 0.5000)
  (from the Scheffé models' predictions)

Model quality:
  Y1: R² = 1.0000 (Scheffé quadratic)
  Y2: R² = 1.0000 (Scheffé quadratic)

""")

    def test_weights_with_bounds_from_the_data(self, tmp_path, capsys):
        """Bounds [9.5, 20.5] (the range 10 to 20 and 5% of it each side):
        d1 = (0.5 + 10b)/11, d2 = (10.5 - 10b)/11.  Weights 3 and 1:
        d1³ d2 peaks where 3(10.5 - 10b) = 0.5 + 10b, b = .775; of the
        lattice's b = .77 and .78, .77 is higher: d1 = 8.2/11 = .7455,
        d2 = 2.8/11 = .2545, D = (d1³ d2)^(1/4) = .5698."""
        out = self._run(tmp_path, capsys, [ResponseVar("Y1", "maximize", weight=3.0),
                                           ResponseVar("Y2", "minimize")])
        assert out == _MIXTURE_BANNER + """\
Overall desirability: D = 0.5698

""" + _HEADER + """\
Y1                           3.0       0.7455       17.70   ↑
Y2                           1.0       0.2545       17.70   ↓

Recommended settings (every component >= 0, proportions adding to 1):
  A = 0.23   (proportion 0.2300)
  B = 0.77   (proportion 0.7700)
  (from the Scheffé models' predictions)

Model quality:
  Y1: R² = 1.0000 (Scheffé quadratic)
  Y2: R² = 1.0000 (Scheffé quadratic)

"""

    def test_a_constant_response_is_fully_desirable(self, tmp_path, capsys):
        """Y3 = 7 everywhere: d3 = 1, so D = sqrt(d1), largest at pure B:
        sqrt(10.5/11) = .9770."""
        out = self._run(tmp_path, capsys, [ResponseVar("Y1", "maximize"),
                                           ResponseVar("Y3", "minimize")])
        assert "Overall desirability: D = 0.9770\n" in out
        assert "Y3                           1.0       1.0000        7.00   ↓\n" in out

    def test_nothing_satisfies_the_constraints(self, tmp_path, capsys):
        out = self._run(tmp_path, capsys, [ResponseVar("Y1", "maximize"),
                                           ResponseVar("Y2", "minimize")],
                        constraints=["A > 2"])
        assert out == ("No point of the simplex lattice satisfies the constraints: "
                       "there are no settings to recommend.\n")


class TestModelQualityText:
    def test_every_verdict_in_full(self):
        assert model_quality(0.95, lof_p=0.01) == (
            "Significant lack of fit (p=0.01, R² 0.9500) — the model misses "
            "structure the replicated runs show is real; do not rely on its surface "
            "predictions. Try a higher-order model or more levels.")
        assert model_quality(0.95) == "Excellent fit — surface predictions are reliable."
        assert model_quality(0.8, lof_p=0.5) == (
            "Good fit — general trends are captured, some noise remains.")
        assert model_quality(0.6) == (
            "Moderate fit — use predictions directionally, not precisely.")
        assert model_quality(0.2) == (
            "Weak fit — consider adding center points or using a different design.")


class TestMultiObjectiveQuadratic:
    def test_a_curved_response_gets_its_quadratic_model(self, tmp_path, capsys):
        """A 3² factorial (A, B from 0 to 2, coded a, b) of Y1 = 10 - a² - b²
        (maximised, bounds [8, 10]) and Y2 = 5 + a (minimised, bounds [4, 6]).

        Y1 needs its quadratic model (the linear one explains nothing), Y2
        keeps its linear one.  d1 = (2 - a² - b²)/2, d2 = (1 - a)/2, so
        D² = (2 - a² - b²)(1 - a)/4 is largest at b = 0 and, on the grid's
        steps of 0.2, a = -0.6 (A = 0.4; the exact peak is a = -0.549):
        D = sqrt(2.624/4) = .8099, Y1 = 9.64, Y2 = 4.40.  The best runs, a = -1
        or 0 with b = 0, reach sqrt(.5) = .7071.
        """
        factors = [Factor("A", ["0", "2"], type="continuous", dtype="float"),
                   Factor("B", ["0", "2"], type="continuous", dtype="float")]
        runs = []
        for i, (a, b) in enumerate(itertools.product((-1, 0, 1), repeat=2), start=1):
            runs.append(ExperimentRun(i, 1, {"A": str(a + 1), "B": str(b + 1)}))
            with open(tmp_path / f"run_{i}.json", "w") as f:
                json.dump({"Y1": 10.0 - a * a - b * b, "Y2": 5.0 + a}, f)
        cfg = DOEConfig(factors=factors, fixed_factors={}, block_count=1,
                        responses=[ResponseVar("Y1", "maximize", bounds=[8.0, 10.0]),
                                   ResponseVar("Y2", "minimize", bounds=[4.0, 6.0])],
                        test_script="t.sh", operation="full_factorial",
                        processed_directory="", out_directory=str(tmp_path))
        multi_objective(DesignMatrix(runs, ["A", "B"], "full_factorial"), cfg,
                        results_dir=str(tmp_path))
        out = capsys.readouterr().out
        assert "Overall desirability: D = 0.8099\n" in out
        assert "  A = 0.4\n  B = 1\n  (from RSM model prediction)\n" in out
        assert "  Y1: 9.64 (best observed: 10.00, sacrifice: +0.36)\n" in out
        assert "  Y2: 4.40 (best observed: 4.00, sacrifice: +0.40)\n" in out
        assert "  Y1: R² = 1.0000 (quadratic)\n" in out
        assert "  Y2: R² = 1.0000 (linear)\n" in out
