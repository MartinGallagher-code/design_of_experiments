# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""``doe optimize`` follows each response's goal (DOE-012).

- The optimum "at observed points" is the run with the lowest fitted value
  for a response to minimise, not the highest (it used ``argmax`` for every
  response, so for p99 latency it named the worst run).
- ``--steepest`` honours ``--response``: only that response's path, in its
  direction; ``--multi`` says that ``--response`` does not apply to it.
- The model-quality verdict does not call a model "Excellent ... reliable"
  when its lack of fit is significant.

Deterministic and hermetic (all IO under tmp_path).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from scipy.stats import f as f_dist

from doe.cli import CommandError, _run_optimize
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.optimize import lack_of_fit_p, model_quality, recommend
from doe.report import _run_optimization
from doe.rsm import fit_rsm

FACTORS = [Factor(name="A", levels=["0", "10"], type="continuous", dtype="float"),
           Factor(name="B", levels=["0", "10"], type="continuous", dtype="float")]
NAMES = ["A", "B"]


def _runs(points: list[tuple[float, ...]], names: list[str]) -> list[ExperimentRun]:
    return [ExperimentRun(run_id=i, block_id=1,
                          factor_values={n: f"{v:g}" for n, v in zip(names, p)})
            for i, p in enumerate(points, 1)]


def _study(tmp_path: Any, values: dict[str, Any], responses: list[ResponseVar],
           points: list[tuple[float, ...]] | None = None,
           factors: list[Factor] | None = None,
           ) -> tuple[DesignMatrix, DOEConfig, str]:
    """Runs at *points* (default a 3 x 3 grid over A and B), each response's
    value from ``values[name](*point)``."""
    factors = factors or FACTORS
    names = [f.name for f in factors]
    if points is None:
        points = [(a, b) for a in (0.0, 5.0, 10.0) for b in (0.0, 5.0, 10.0)]
    runs = _runs(points, names)
    results = tmp_path / "results"
    results.mkdir()
    for run, p in zip(runs, points):
        (results / f"run_{run.run_id}.json").write_text(
            json.dumps({name: float(fn(*p)) for name, fn in values.items()}))
    matrix = DesignMatrix(runs=runs, factor_names=names, operation="full_factorial")
    cfg = DOEConfig(factors=list(factors), fixed_factors={}, responses=responses,
                    block_count=1, test_script="", operation="full_factorial",
                    processed_directory="", out_directory=str(results))
    return matrix, cfg, str(results)


def _latency(a: float, b: float) -> float:
    """Lowest at A = 10, B = 0; highest at A = 0, B = 10."""
    return 100.0 - 4.0 * a + 2.0 * b


def _iops(a: float, b: float) -> float:
    return 1000.0 + 30.0 * a + 10.0 * b


def _block(text: str, heading: str) -> str:
    return text.split(heading, 1)[1].split("\n\n", 1)[0]


# -- the optimum at the observed points ---------------------------------------

def test_fit_rsm_picks_the_smallest_fitted_value_to_minimise() -> None:
    runs = _runs([(a, b) for a in (0.0, 10.0) for b in (0.0, 10.0)], NAMES)
    y = {r.run_id: _latency(float(r.factor_values["A"]), float(r.factor_values["B"]))
         for r in runs}
    low = fit_rsm(runs, y, NAMES, FACTORS, direction="minimize")
    assert low.predicted_optimum == {"A": "10", "B": "0"}
    assert low.predicted_value == pytest.approx(60.0)
    high = fit_rsm(runs, y, NAMES, FACTORS)  # default: maximise
    assert high.predicted_optimum == {"A": "0", "B": "10"}
    assert high.predicted_value == pytest.approx(120.0)


def test_recommend_gives_a_minimise_response_its_smallest_run(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    matrix, cfg, results = _study(
        tmp_path, {"p99_ms": _latency},
        [ResponseVar(name="p99_ms", optimize="minimize")])
    recommend(matrix, cfg, results_dir=results)
    out = capsys.readouterr().out
    block = _block(out, "Predicted optimum (from")
    assert "A = 10" in block and "B = 0" in block
    assert "Predicted value: 60.0000" in block


def test_the_report_gives_a_minimise_response_its_smallest_run(tmp_path: Any) -> None:
    matrix, cfg, results = _study(
        tmp_path, {"p99_ms": _latency},
        [ResponseVar(name="p99_ms", optimize="minimize")])
    data = _run_optimization(matrix, cfg, results)
    assert data[0]["predicted_optimum"] == {"A": "10", "B": "0"}
    assert data[0]["predicted_value"] == pytest.approx(60.0)


# -- --steepest and --multi with --response ------------------------------------

def _args(results: str, **kw: Any) -> SimpleNamespace:
    base = {"steepest": False, "multi": False, "results_dir": results,
            "partial": False, "response": None}
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("name, heading, other", [
    ("p99_ms", "Steepest Descent: p99_ms", "iops"),
    ("iops", "Steepest Ascent: iops", "p99_ms"),
])
def test_steepest_follows_only_the_named_response(
        tmp_path: Any, capsys: pytest.CaptureFixture[str],
        name: str, heading: str, other: str) -> None:
    matrix, cfg, results = _study(
        tmp_path, {"iops": _iops, "p99_ms": _latency},
        [ResponseVar(name="iops", optimize="maximize"),
         ResponseVar(name="p99_ms", optimize="minimize")])
    _run_optimize(matrix, cfg, _args(results, steepest=True, response=name))  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert out.count("=== Steepest") == 1
    assert heading in out and other not in out
    rows = out.split("---\n", 1)[1].strip().splitlines()
    predicted = [float(row.split()[-1]) for row in rows]
    # Ascent climbs, descent falls, from the centre (step 0).
    if "Descent" in heading:
        assert predicted == sorted(predicted, reverse=True) and predicted[-1] < predicted[0]
    else:
        assert predicted == sorted(predicted) and predicted[-1] > predicted[0]


def test_steepest_without_response_still_follows_every_response(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    matrix, cfg, results = _study(
        tmp_path, {"iops": _iops, "p99_ms": _latency},
        [ResponseVar(name="iops", optimize="maximize"),
         ResponseVar(name="p99_ms", optimize="minimize")])
    _run_optimize(matrix, cfg, _args(results, steepest=True))  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert "Steepest Ascent: iops" in out and "Steepest Descent: p99_ms" in out


def test_steepest_with_an_unknown_response_says_so(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    matrix, cfg, results = _study(
        tmp_path, {"iops": _iops}, [ResponseVar(name="iops", optimize="maximize")])
    with pytest.raises(CommandError, match="response 'nope' not found in config."):
        _run_optimize(matrix, cfg, _args(results, steepest=True, response="nope"))  # type: ignore[arg-type]
    assert "Steepest" not in capsys.readouterr().out


def test_multi_says_that_response_does_not_apply(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    matrix, cfg, results = _study(
        tmp_path, {"iops": _iops, "p99_ms": _latency},
        [ResponseVar(name="iops", optimize="maximize"),
         ResponseVar(name="p99_ms", optimize="minimize")])
    _run_optimize(matrix, cfg, _args(results, multi=True, response="iops"))  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert "Note: --response iops does not apply to --multi" in out
    assert "Recommended settings:" in out
    _run_optimize(matrix, cfg, _args(results, multi=True))  # type: ignore[arg-type]
    assert "does not apply" not in capsys.readouterr().out


# -- lack of fit and the model-quality verdict --------------------------------

X1 = [Factor(name="x", levels=["-1", "1"], type="continuous", dtype="float")]


def _one_factor(points: list[float], ys: list[float]) -> tuple[list[ExperimentRun], dict[int, float]]:
    runs = _runs([(p,) for p in points], ["x"])
    return runs, {r.run_id: y for r, y in zip(runs, ys)}


def test_lack_of_fit_p_matches_a_hand_computed_f() -> None:
    # x = -1, 0, 1, each twice: y = 1, 1.2 | 0, 0.2 | 1, 1.2. The straight
    # line is flat at the mean, 0.7667. Group means 1.1, 0.1, 1.1:
    # SS_pe = 6 * 0.1^2 = 0.06 on 3 df; SS_lof = 2(1/3)^2 * 2 + 2(2/3)^2
    # = 4/3 on 3 - 2 = 1 df; F = (4/3) / 0.02 = 66.67.
    runs, y = _one_factor([-1, -1, 0, 0, 1, 1], [1.0, 1.2, 0.0, 0.2, 1.0, 1.2])
    model = fit_rsm(runs, y, ["x"], X1, model_type="linear")
    assert lack_of_fit_p(model, runs, y, ["x"]) == pytest.approx(
        float(f_dist.sf(200.0 / 3.0, 1, 3)))


def test_lack_of_fit_p_is_none_when_it_cannot_be_tested() -> None:
    # No replicates: no pure error.
    runs, y = _one_factor([-1, 0, 1], [1.0, 0.0, 1.0])
    model = fit_rsm(runs, y, ["x"], X1)
    assert lack_of_fit_p(model, runs, y, ["x"]) is None
    # Replicates, but no setting more than the model has terms.
    runs, y = _one_factor([-1, -1, 1, 1], [0.0, 0.1, 1.0, 1.1])
    model = fit_rsm(runs, y, ["x"], X1)
    assert lack_of_fit_p(model, runs, y, ["x"]) is None
    # Replicates that agree exactly: SS_pe = 0.
    runs, y = _one_factor([-1, -1, 0, 0, 1, 1], [1.0, 1.0, 0.0, 0.0, 1.0, 1.0])
    model = fit_rsm(runs, y, ["x"], X1)
    assert lack_of_fit_p(model, runs, y, ["x"]) is None
    # No diagnostics on the model.
    model.diagnostics = None
    assert lack_of_fit_p(model, runs, y, ["x"]) is None


def test_model_quality_verdicts() -> None:
    assert model_quality(0.95).startswith("Excellent fit")
    assert model_quality(0.95, 0.2).startswith("Excellent fit")
    assert model_quality(0.8).startswith("Good fit")
    assert model_quality(0.6).startswith("Moderate fit")
    assert model_quality(0.3).startswith("Weak fit")
    verdict = model_quality(0.9998, 6.4e-6)
    assert verdict.startswith("Significant lack of fit (p=6.4e-06")
    assert "reliable" not in verdict.replace("not rely", "") and "Excellent" not in verdict
    assert " = " not in verdict  # quarterdeck reads lines with " = " as settings


def test_optimize_does_not_call_a_model_with_lack_of_fit_reliable(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    # y = 10x + 0.5x^3 at four levels, each twice (replicates 0.01 apart):
    # R² 0.9998 for both the linear and the quadratic model, but neither
    # has the cubic term, and the replicates show the miss is real.
    xs = [-1.0, -1.0, -1 / 3, -1 / 3, 1 / 3, 1 / 3, 1.0, 1.0]
    jitter = [0.0, 0.01] * 4
    points = [(x,) for x in xs]
    runs = _runs(points, ["x"])
    results = tmp_path / "results"
    results.mkdir()
    for run, x, j in zip(runs, xs, jitter):
        (results / f"run_{run.run_id}.json").write_text(
            json.dumps({"y": 10 * x + 0.5 * x ** 3 + j}))
    matrix = DesignMatrix(runs=runs, factor_names=["x"], operation="full_factorial")
    cfg = DOEConfig(factors=list(X1), fixed_factors={},
                    responses=[ResponseVar(name="y", optimize="maximize")],
                    block_count=1, test_script="", operation="full_factorial",
                    processed_directory="", out_directory=str(results))
    recommend(matrix, cfg, results_dir=str(results))
    line = next(ln for ln in capsys.readouterr().out.splitlines()
                if "Model quality:" in ln)
    assert "Significant lack of fit" in line and "Excellent" not in line
    data = _run_optimization(matrix, cfg, str(results))
    assert data[0]["quality"].startswith("Significant lack of fit")
