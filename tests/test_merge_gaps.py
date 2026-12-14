# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The gaps found while merging DOE-010 to DOE-027 (shared_tools DOE-028).

1. ``doe optimize`` names the directory it searched (--results-dir) when
   there are no results.
2. ``doe optimize`` and ``--multi`` honour the constraints on a mixture.
3. A constrained optimum keeps the note on the combinations of levels tried.
4. The lack-of-fit test counts the rank of the model matrix.
5. Cross-validation predicts each held-out run with its block's shift.
6. ``shortest_word_length`` does not try every set of a full factorial's
   columns.

(7, the test suite's own leftovers, is in ``conftest.py``, ``test_doe.py``
and ``test_coverage_improvements.py``.)
"""

from __future__ import annotations

import json
import sys
from itertools import combinations, product

import numpy as np
import pytest
from scipy.stats import f as f_dist

import doe.aliasing
import doe.cli
from doe.aliasing import shortest_word_length
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.optimize import (
    _lattice_steps, _simplex_lattice, lack_of_fit_p, multi_objective, recommend,
)
from doe.rsm import compute_cross_validation, fit_rsm, optimize_surface


# ---------------------------------------------------------------------------
# 1. optimize: the 'No results found' message names --results-dir
# ---------------------------------------------------------------------------

def test_optimize_no_results_names_the_results_dir(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "factors": [{"name": "A", "type": "continuous", "levels": ["1", "5"]},
                    {"name": "B", "type": "continuous", "levels": ["2", "8"]}],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "block_count": 1,
                     "test_script": "", "out_directory": str(tmp_path / "out")},
    }))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setattr(sys, "argv", ["doe", "optimize", "--config", str(config),
                                      "--results-dir", str(elsewhere)])
    with pytest.raises(SystemExit) as exc:
        doe.cli.main()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert f"No results found in '{elsewhere}/'" in err
    assert f"No results found in '{tmp_path / 'out'}" not in err


# ---------------------------------------------------------------------------
# 2. Mixture optimum and --multi within the constraints
# ---------------------------------------------------------------------------

def _truth(a: float, b: float, c: float) -> float:
    return 10 * a + 20 * b + 30 * c + 40 * a * b - 20 * b * c


def _mixture(tmp_path, constraints, responses=None, z=False):
    """The {3, 4} simplex lattice with exact responses, its results written."""
    runs = []
    rdir = tmp_path / "r"
    rdir.mkdir(exist_ok=True)
    for i, steps in enumerate(_simplex_lattice(3, 4), 1):
        a, b, c = (s / 4 for s in steps)
        runs.append(ExperimentRun(i, 1, {"a": f"{a:.6g}", "b": f"{b:.6g}", "c": f"{c:.6g}"}))
        data = {"y": _truth(a, b, c)}
        if z:
            data["z"] = 40.0 - _truth(a, b, c)
        (rdir / f"run_{i}.json").write_text(json.dumps(data))
    matrix = DesignMatrix(runs=runs, factor_names=["a", "b", "c"],
                          operation="mixture_simplex_lattice")
    cfg = DOEConfig(
        factors=[Factor(name=n, levels=["0", "1"], type="continuous") for n in "abc"],
        fixed_factors={"cap": "0.5"},
        responses=responses or [ResponseVar(name="y", optimize="maximize")],
        block_count=1, test_script="", operation="mixture_simplex_lattice",
        processed_directory="", out_directory="", constraints=list(constraints),
    )
    return matrix, cfg, str(rdir)


def _shares(out):
    return [float(line.split("proportion ")[1].rstrip(")"))
            for line in out.splitlines() if "(proportion " in line]


def test_mixture_optimum_moves_inside_the_constraints(tmp_path, capsys):
    # Unconstrained, the c vertex (30) is best; with c <= cap (a fixed
    # factor, 0.5) the best lattice point is found instead.
    matrix, cfg, rdir = _mixture(tmp_path, ["c <= cap"])
    recommend(matrix, cfg, results_dir=rdir)
    out = capsys.readouterr().out
    assert "Mixture optimum within the constraints" in out
    assert "breaks the constraint 'c <= cap'" in out
    assert "c=1" in out  # the unconstrained settings are named
    a, b, c = _shares(out)
    assert c <= 0.5 + 1e-12 and a + b + c == pytest.approx(1.0)
    # No feasible point of the same lattice is better (the fit is exact).
    m = _lattice_steps(3)
    best = max(_truth(*(s / m for s in steps)) for steps in _simplex_lattice(3, m)
               if steps[2] / m <= 0.5)
    value = float(out.split("Predicted value: ")[1].split()[0])
    assert value == pytest.approx(best, abs=1e-6)


def test_mixture_optimum_already_inside_the_constraints(tmp_path, capsys):
    matrix, cfg, rdir = _mixture(tmp_path, ["c >= 0"])
    recommend(matrix, cfg, results_dir=rdir)
    out = capsys.readouterr().out
    assert "Mixture optimum (Scheffé" in out and "within the constraints" not in out
    assert _shares(out)[2] == pytest.approx(1.0, abs=1e-6)


def test_mixture_optimum_with_no_feasible_point(tmp_path, capsys):
    matrix, cfg, rdir = _mixture(tmp_path, ["a + b + c <= cap"])
    recommend(matrix, cfg, results_dir=rdir)
    out = capsys.readouterr().out
    assert "Mixture optimum not found within the constraints" in out
    assert "no point of the simplex lattice" in out
    assert "Predicted value" not in out


def _two(tmp_path, constraints):
    responses = [ResponseVar(name="y", optimize="maximize"),
                 ResponseVar(name="z", optimize="minimize")]
    return _mixture(tmp_path, constraints, responses=responses, z=True)


def test_multi_mixture_recommends_only_feasible_settings(tmp_path, capsys):
    matrix, cfg, rdir = _two(tmp_path, ["c <= cap"])
    multi_objective(matrix, cfg, results_dir=rdir)
    out = capsys.readouterr().out
    assert _shares(out)[2] <= 0.5 + 1e-12
    assert "Note: the unconstrained optimum (D = " in out
    assert ") breaks a constraint; these settings are the best" in out


def test_multi_mixture_with_no_feasible_point(tmp_path, capsys):
    matrix, cfg, rdir = _two(tmp_path, ["a + b + c <= cap"])
    multi_objective(matrix, cfg, results_dir=rdir)
    out = capsys.readouterr().out
    assert "No point of the simplex lattice satisfies the constraints" in out
    assert "Recommended settings" not in out


# ---------------------------------------------------------------------------
# 3. The constrained optimum keeps the levels note
# ---------------------------------------------------------------------------

def test_constrained_optimum_keeps_the_combinations_note():
    factors = [Factor(name="x", levels=["0", "10"], type="continuous", dtype="float"),
               Factor(name="sched", levels=["mq-deadline", "none", "bfq"],
                      type="categorical")]
    model_coefs = {"intercept": 50.0, "x": 5.0, "sched[mq-deadline]": 3.0,
                   "sched[none]": -1.0}
    from doe.rsm import RSMModel
    model = RSMModel(response_name="y", coefficients=model_coefs, r_squared=1.0,
                     adj_r_squared=1.0, predicted_optimum={}, predicted_value=0.0)
    best = optimize_surface(model, ["x", "sched"], factors, constraints=["x <= 4"])
    assert best["broken_constraint"] == "x <= 4"
    assert best["optimal_settings"]["sched"] == "mq-deadline"
    assert float(best["optimal_settings"]["x"]) <= 4.0
    reason = str(best["reason"])
    assert "breaks the constraint 'x <= 4'" in reason
    assert reason.endswith("; at the best of the 3 combinations of the levels of sched")


# ---------------------------------------------------------------------------
# 4. Lack of fit counts the rank, not the coefficients
# ---------------------------------------------------------------------------

def test_lack_of_fit_uses_the_rank_of_a_rank_deficient_fit():
    # A and B are always equal, so the linear model's A and B columns are one
    # column: 3 coefficients but rank 2. Four settings, each run twice.
    factors = [Factor(name=n, levels=["0", "10"], type="continuous") for n in "AB"]
    xs = [0, 3, 6, 10]
    wobble = [0.4, -0.4, 0.1, -0.1, -0.3, 0.3, 0.2, -0.2]
    runs, responses = [], {}
    for i, x in enumerate(xs * 2):
        runs.append(ExperimentRun(i + 1, 1, {"A": str(x), "B": str(x)}))
        responses[i + 1] = x * x / 10 + wobble[i]
    model = fit_rsm(runs, responses, ["A", "B"], factors, model_type="linear")
    assert len(model.coefficients) == 3

    # By hand: a straight line in x, n = 8 runs at m = 4 settings, so
    # df_pe = 4 and df_lof = 4 - 2 = 2.
    x = np.array([float(r.factor_values["A"]) for r in runs])
    y = np.array([responses[r.run_id] for r in runs])
    ss_res = float(np.sum((y - np.polyval(np.polyfit(x, y, 1), x)) ** 2))
    ss_pe = sum(sum((v - np.mean(g)) ** 2 for v in g)
                for g in ([y[i], y[i + 4]] for i in range(4)))
    f_value = ((ss_res - ss_pe) / 2) / (ss_pe / 4)
    expected = float(f_dist.sf(f_value, 2, 4))
    assert lack_of_fit_p(model, runs, responses, ["A", "B"]) == pytest.approx(expected)


# ---------------------------------------------------------------------------
# 5. Cross-validation with a block term
# ---------------------------------------------------------------------------

def test_cross_validation_predicts_with_the_block_shift():
    # y = 2x + 5 in block 2 and 2x - 5 in block 1: the linear model with a
    # block term fits it exactly, so every held-out run is predicted exactly.
    factors = [Factor(name="x", levels=["0", "10"], type="continuous")]
    runs, responses = [], {}
    for i, (block, x) in enumerate(product([1, 2], [0, 2, 4, 6, 8, 10]), 1):
        runs.append(ExperimentRun(i, block, {"x": str(x)}))
        responses[i] = 2 * x + (5.0 if block == 2 else -5.0)
    cv = compute_cross_validation(runs, responses, ["x"], factors, "linear",
                                  k_folds=len(runs), seed=1)
    assert cv is not None
    assert cv.rmse == pytest.approx(0.0, abs=1e-9)
    assert cv.r_squared_cv == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 6. shortest_word_length
# ---------------------------------------------------------------------------

def _full_factorial(k):
    return np.array(list(product([-1, 1], repeat=k)), dtype=float)


def _brute_force(coded, start):
    """The original search: every set of columns, shortest first."""
    n_runs, n_cols = coded.shape
    for size in range(max(1, start), n_cols + 1):
        for combo in combinations(range(n_cols), size):
            product_col = np.prod(coded[:, list(combo)], axis=1)
            if abs(product_col.sum()) == n_runs:
                return size
    return None


def test_full_factorial_has_no_word_without_trying_column_sets(monkeypatch):
    # 2^10 runs of 10 factors: no defining word. Answered from the rank,
    # without enumerating any set of columns.
    def refuse(*args, **kwargs):
        raise AssertionError("enumerated column sets")
    monkeypatch.setattr(doe.aliasing, "combinations", refuse)
    assert shortest_word_length(_full_factorial(10), start=5) is None


@pytest.mark.parametrize("n_runs, n_cols, seed", [
    (8, 7, 0), (8, 10, 1), (12, 11, 2), (16, 9, 3), (16, 15, 4), (4, 20, 5), (4, 20, 6),
])
@pytest.mark.parametrize("start", [1, 3, 5])
def test_shortest_word_matches_the_brute_force_search(n_runs, n_cols, seed, start):
    # Random ±1 designs, regular or not; (4, 20) has a word space of more
    # than 2^16 words, so it is searched set by set.
    rng = np.random.default_rng(seed)
    coded = rng.choice([-1.0, 1.0], size=(n_runs, n_cols))
    assert shortest_word_length(coded, start=start) == _brute_force(coded, start)


def test_regular_fraction_with_a_long_word_and_a_short_one():
    # 2^(6-2) with E = ABC and F = BCD: words ABCE, BCDF and ADEF, all of
    # length 4; from start 5 there is none.
    base = _full_factorial(4)
    a, b, c, d = base.T
    coded = np.column_stack([a, b, c, d, a * b * c, b * c * d])
    assert shortest_word_length(coded) == 4
    assert shortest_word_length(coded, start=5) is None


def test_set_by_set_search_finds_nothing_above_every_length():
    rng = np.random.default_rng(7)
    coded = rng.choice([-1.0, 1.0], size=(4, 20))
    assert shortest_word_length(coded, start=21) is None
