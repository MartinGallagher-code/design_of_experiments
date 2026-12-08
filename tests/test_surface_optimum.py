# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""``optimize_surface`` does not withhold a good optimum (DOE-003).

On some machines, scipy's L-BFGS-B ended its run on a surface whose values
are in the hundreds of thousands (IOPS, say) with "ABNORMAL_TERMINATION_IN_LNSRCH"
at the right point, and ``doe optimize`` then printed no optimum at all.
The solver now sees the surface scaled to its own size, with its exact
gradient, and a point it did not finish cleanly is still accepted when it
passes the solver's own test computed exactly. These tests hold both: the
surfaces that failed, the same surface at four scales, a run that really did
fail (still refused, with the reason), and the output quarterdeck reads.

Deterministic (seeded) and hermetic (all IO under tmp_path).
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import scipy.optimize
from scipy.optimize import OptimizeResult

from doe.adaptive import _model_guided_strategy
from doe.cli import _run_optimize
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.optimize import multi_objective, recommend
from doe.rsm import SURFACE_PGTOL, RSMModel, optimize_surface

# Continuous on purpose (``dtype="float"``): these tests measure the solver
# against the surface's true maximum. With no dtype, 1..32 and 1..8 are
# whole-number factors (DOE-005), and the optimum is rounded; that has its
# own tests in test_whole_numbers.py.
FACTORS = [Factor(name="iodepth", levels=["1", "32"], type="continuous", dtype="float"),
           Factor(name="numjobs", levels=["1", "8"], type="continuous", dtype="float")]
NAMES = ["iodepth", "numjobs"]

# The reproduction (QD-077): f = S(1 - a(x-cx)^2 - b(y-cy)^2 + cxy) in coded
# units, (cx, cy, a, b, c) drawn from default_rng(0). These two, at
# S = 100,000, came back "not converged" from doehelper 0.5.1, with maxima of
# 98,799.6 and 96,485.8 that a grid search agrees with.
FAILED_AT_1E5 = [
    (1.1116529046115031, -0.07119442503294571, 0.9163791257181184,
     0.56773996262162, 0.15307086393607622),
    (0.8767105071492203, -1.2621917584613496, 0.7745770120745346,
     0.5187827542279297, -0.0005944152060991525),
]
SCALES = (1.0, 1e3, 1e5, 1e6)


def _coefficients(S: float, cx: float, cy: float, a: float, b: float,
                  c: float) -> dict[str, float]:
    return {"intercept": S * (1 - a * cx ** 2 - b * cy ** 2),
            "iodepth": S * 2 * a * cx, "numjobs": S * 2 * b * cy,
            "iodepth*numjobs": S * c,
            "iodepth^2": -S * a, "numjobs^2": -S * b}


def _value(S: float, surface: tuple[float, ...], x: Any, y: Any) -> Any:
    cx, cy, a, b, c = surface
    return S * (1 - a * (x - cx) ** 2 - b * (y - cy) ** 2 + c * x * y)


def _grid_max(S: float, surface: tuple[float, ...], n: int = 401) -> float:
    g = np.linspace(-1.0, 1.0, n)
    X, Y = np.meshgrid(g, g, indexing="ij")
    return float(np.max(_value(S, surface, X, Y)))


def _model(coefficients: dict[str, float]) -> RSMModel:
    return RSMModel(response_name="y", coefficients=dict(coefficients),
                    r_squared=1.0, adj_r_squared=1.0, predicted_optimum={},
                    predicted_value=0.0)


def _reproduction_surfaces() -> list[tuple[float, ...]]:
    rng = np.random.default_rng(0)
    out = []
    for _ in range(50):
        cx, cy = rng.uniform(-1.3, 1.3, size=2)
        a, b = rng.uniform(0.2, 1.0, size=2)
        c = rng.uniform(-0.3, 0.3)
        out.append((float(cx), float(cy), float(a), float(b), float(c)))
    return out


def _solver_stops_early(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every restart runs for real, then reports what CI's machines did:
    the right point, flagged as a failed line search."""
    real = scipy.optimize.minimize

    def stops_early(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        result.success = False
        result.status = 2
        result.message = "ABNORMAL_TERMINATION_IN_LNSRCH"
        return result

    monkeypatch.setattr(scipy.optimize, "minimize", stops_early)


def _solver_gives_up_at_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that really failed: it stops where it started."""
    def gives_up(fun: Any, x0: Any, **kwargs: Any) -> OptimizeResult:
        x = np.asarray(x0, dtype=float)
        return OptimizeResult(x=x, fun=fun(x), success=False, status=2,
                              message="ABNORMAL_TERMINATION_IN_LNSRCH")

    monkeypatch.setattr(scipy.optimize, "minimize", gives_up)


def _solver_returns(monkeypatch: pytest.MonkeyPatch, *results: OptimizeResult) -> None:
    """Restart i returns results[i]."""
    queue = list(results)
    monkeypatch.setattr(scipy.optimize, "minimize",
                        lambda *a, **k: queue.pop(0))


# -- end to end: `doe optimize`'s output, as quarterdeck reads it ----------

def _quarterdeck_reads(text: str) -> dict[str, Any] | None:
    """The surface optimum as quarterdeck's ``optimize_text`` reads it
    (quarterdeck/doe.py): None where doe printed none."""
    m = re.search(r"Surface optimum \(via [^,]+, (\w+) model\):\n"
                  r"((?:[ \t]+.*\n?)+)", text)
    if not m:
        return None
    settings: dict[str, str] = {}
    predicted = None
    for ln in m.group(2).splitlines():
        ln = ln.strip()
        if ln.startswith("Predicted value:"):
            predicted = float(ln.split(":", 1)[1])
        elif " = " in ln:
            k, v = ln.split(" = ", 1)
            settings[k.strip()] = v.strip()
    return {"model": m.group(1), "settings": settings, "predicted": predicted}


def _study(tmp_path: Any, S: float, surface: tuple[float, ...]) -> tuple[DesignMatrix, DOEConfig, str]:
    """A 5 x 5 grid over iodepth and numjobs, each run's IOPS the surface's."""
    coded = [-1.0, -0.5, 0.0, 0.5, 1.0]
    runs, rid = [], 0
    results = tmp_path / f"results-{S:g}"
    results.mkdir()
    for x in coded:
        for y in coded:
            rid += 1
            runs.append(ExperimentRun(run_id=rid, block_id=1, factor_values={
                "iodepth": f"{16.5 + 15.5 * x:g}", "numjobs": f"{4.5 + 3.5 * y:g}"}))
            (results / f"run_{rid}.json").write_text(
                json.dumps({"iops": float(_value(S, surface, x, y))}))
    matrix = DesignMatrix(runs=runs, factor_names=list(NAMES), operation="full_factorial")
    cfg = DOEConfig(factors=list(FACTORS), fixed_factors={},
                    responses=[ResponseVar(name="iops", optimize="maximize")],
                    block_count=1, test_script="", operation="full_factorial",
                    processed_directory="", out_directory=str(results))
    return matrix, cfg, str(results)


@pytest.mark.parametrize("surface", FAILED_AT_1E5)
def test_reproduction_surfaces_converge_and_match_the_grid(surface: tuple[float, ...]) -> None:
    """The two surfaces that failed now converge, within 0.01% of the true maximum."""
    S = 1e5
    result = optimize_surface(_model(_coefficients(S, *surface)), NAMES, FACTORS)
    assert result["accepted"] is True
    assert result["converged"] is True
    assert str(result["reason"]).startswith("L-BFGS-B converged")
    grid = _grid_max(S, surface)
    # Never worse than the grid's best point, and no more than 0.01% above it.
    assert -1e-9 <= (float(result["predicted_value"]) - grid) / grid <= 1e-4


@pytest.mark.parametrize("surface", FAILED_AT_1E5)
def test_optimum_printed_when_the_solver_stops_early_at_it(
        tmp_path: Any, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch, surface: tuple[float, ...]) -> None:
    """What CI's machines saw: the right point, flagged as not converged.
    `doe optimize` prints it, with a note on a line of its own, and
    quarterdeck reads the same settings and value as before."""
    S = 1e5
    matrix, cfg, results = _study(tmp_path, S, surface)
    _solver_stops_early(monkeypatch)
    recommend(matrix, cfg, results_dir=results)
    out = capsys.readouterr().out
    read = _quarterdeck_reads(out)
    assert read is not None, out
    assert read["model"] == "quadratic"
    assert set(read["settings"]) == {"iodepth", "numjobs"}
    for name, factor in zip(NAMES, FACTORS):
        assert float(factor.levels[0]) <= float(read["settings"][name]) <= float(factor.levels[1])
    grid = _grid_max(S, surface)
    assert abs(read["predicted"] - grid) / grid <= 1e-4
    note = re.search(r"\n    Predicted value: \S+\n    (Note: .*)\n\n", out)
    assert note, out
    assert note.group(1).startswith(
        "Note: L-BFGS-B stopped early (ABNORMAL_TERMINATION_IN_LNSRCH), "
        "but the point passes the optimality check: its largest projected gradient is ")
    assert " = " not in note.group(1)


def test_optimum_still_refused_when_the_solver_really_failed(
        tmp_path: Any, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that stopped where it started fails the check: `doe optimize`
    says no optimum was found, and why, in words quarterdeck does not read
    as an optimum."""
    S = 1e5
    surface = FAILED_AT_1E5[0]
    result_holder: dict[str, Any] = {}
    _solver_gives_up_at_start(monkeypatch)
    result_holder.update(optimize_surface(_model(_coefficients(S, *surface)), NAMES, FACTORS))
    assert result_holder["accepted"] is False
    assert result_holder["converged"] is False
    assert result_holder["optimal_settings"]  # still returned, for whoever wants it
    reason = str(result_holder["reason"])
    assert reason.startswith("L-BFGS-B did not converge (ABNORMAL_TERMINATION_IN_LNSRCH), "
                             "and the point fails the optimality check: its largest "
                             "projected gradient is ")
    assert f"above the limit of {SURFACE_PGTOL:g}" in reason

    matrix, cfg, results = _study(tmp_path, S, surface)
    recommend(matrix, cfg, results_dir=results)
    out = capsys.readouterr().out
    assert _quarterdeck_reads(out) is None
    assert "  Surface optimum not found (L-BFGS-B, quadratic model):\n" \
           "    L-BFGS-B did not converge (ABNORMAL_TERMINATION_IN_LNSRCH), and the point " \
           "fails the optimality check" in out


def test_no_finite_optimum_is_reported_as_not_found(
        tmp_path: Any, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Every restart raising leaves no point at all, and says so."""
    def raises(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("no")

    monkeypatch.setattr(scipy.optimize, "minimize", raises)
    result = optimize_surface(_model(_coefficients(1e5, *FAILED_AT_1E5[0])), NAMES, FACTORS)
    assert result["optimal_settings"] == {}
    assert result["accepted"] is False
    assert result["reason"] == ("No L-BFGS-B restart returned a finite optimum "
                                "(the last one raised RuntimeError: no)")
    matrix, cfg, results = _study(tmp_path, 1e5, FAILED_AT_1E5[0])
    recommend(matrix, cfg, results_dir=results)
    out = capsys.readouterr().out
    assert _quarterdeck_reads(out) is None
    assert "  Surface optimum not found (L-BFGS-B, quadratic model):\n" \
           "    No L-BFGS-B restart returned a finite optimum (the last one raised " \
           "RuntimeError: no).\n" in out


def test_a_surface_with_no_finite_value_has_no_optimum() -> None:
    result = optimize_surface(_model({"intercept": 1.0, "iodepth": float("nan")}),
                              NAMES, FACTORS)
    assert result["optimal_settings"] == {}
    assert result["accepted"] is False
    assert result["reason"] == "No L-BFGS-B restart returned a finite optimum"


def test_converged_output_is_unchanged(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """When the solver converges, the block is exactly as before: no note."""
    matrix, cfg, results = _study(tmp_path, 1e5, FAILED_AT_1E5[0])
    recommend(matrix, cfg, results_dir=results)
    out = capsys.readouterr().out
    block = re.search(r"  Surface optimum \(via L-BFGS-B, quadratic model\):\n"
                      r"    iodepth = \S+\n    numjobs = \S+\n"
                      r"    Predicted value: \S+\n\n", out)
    assert block, out
    assert "Note:" not in out
    assert "not found" not in out


# -- the result does not depend on the response's units ---------------------

def test_the_same_surface_at_four_scales_gives_the_same_settings() -> None:
    surface = FAILED_AT_1E5[0]
    results = [optimize_surface(_model(_coefficients(S, *surface)), NAMES, FACTORS)
               for S in SCALES]
    assert all(r["accepted"] and r["converged"] for r in results)
    assert all(r["optimal_settings"] == results[0]["optimal_settings"] for r in results)
    for S, r in zip(SCALES, results):
        assert float(r["predicted_value"]) == pytest.approx(
            S * float(results[0]["predicted_value"]), rel=1e-9)


def test_a_response_in_small_units_is_not_left_where_the_solver_started() -> None:
    """The other side of the same absolute tolerance: a response of about
    10^-6 (a latency in seconds) has a gradient below 10^-5 everywhere, so
    the raw solver stopped at its first point and called it converged, with
    a wrong optimum. Scaled, it gives the same settings as at scale 1."""
    surface = FAILED_AT_1E5[0]
    base = optimize_surface(_model(_coefficients(1.0, *surface)), NAMES, FACTORS)
    for S in (1e-6, 1e-9):
        r = optimize_surface(_model(_coefficients(S, *surface)), NAMES, FACTORS)
        assert r["accepted"] is True and r["converged"] is True, (S, r)
        assert r["optimal_settings"] == base["optimal_settings"], (S, r)
        grid = _grid_max(S, surface)
        assert -1e-9 <= (float(r["predicted_value"]) - grid) / grid <= 1e-4


def test_a_large_baseline_does_not_change_the_settings() -> None:
    """A small effect on a large response (a latency of 10^9 ns that the
    factors move by a few ns). L-BFGS-B's tolerances were absolute, so on the
    raw surface its finite-difference gradient was rounding noise and its
    "relative reduction" test stopped it at once, at a wrong point it called
    converged. The solver now never sees the baseline."""
    surface = FAILED_AT_1E5[0]
    base = optimize_surface(_model(_coefficients(1.0, *surface)), NAMES, FACTORS)
    for baseline in (1e3, 1e6, 1e9):
        coefficients = _coefficients(1.0, *surface)
        coefficients["intercept"] += baseline
        r = optimize_surface(_model(coefficients), NAMES, FACTORS)
        assert r["accepted"] is True and r["converged"] is True, (baseline, r)
        assert r["optimal_settings"] == base["optimal_settings"], (baseline, r)
        assert float(r["predicted_value"]) - baseline == pytest.approx(
            float(base["predicted_value"]), abs=1e-6)


def test_every_reproduction_surface_at_every_scale() -> None:
    """All 50 of the reproduction's surfaces, at 1, 10^3, 10^5 and 10^6:
    each is reported, within 0.01% of the true maximum, and with the same
    settings at every scale."""
    for surface in _reproduction_surfaces():
        settings = []
        for S in SCALES:
            r = optimize_surface(_model(_coefficients(S, *surface)), NAMES, FACTORS)
            assert r["accepted"] is True, (surface, S, r)
            grid = _grid_max(S, surface, n=201)
            assert -1e-9 <= (float(r["predicted_value"]) - grid) / grid <= 1e-4, (surface, S, r)
            settings.append(r["optimal_settings"])
        assert all(s == settings[0] for s in settings), (surface, settings)


def _two_responses_study(tmp_path: Any, S: float) -> tuple[DesignMatrix, DOEConfig, str]:
    """iops (to maximise) and latency (to minimise), both multiplied by S."""
    surface = FAILED_AT_1E5[1]
    matrix, cfg, results = _study(tmp_path, S, surface)
    for run in matrix.runs:
        path = f"{results}/run_{run.run_id}.json"
        with open(path) as f:
            data = json.load(f)
        x = (float(run.factor_values["iodepth"]) - 16.5) / 15.5
        y = (float(run.factor_values["numjobs"]) - 4.5) / 3.5
        data["latency"] = S * (2.0 + 0.6 * x + 0.9 * y + 0.4 * x * x + 0.3 * x * y)
        with open(path, "w") as f:
            json.dump(data, f)
    cfg.responses.append(ResponseVar(name="latency", optimize="minimize"))
    return matrix, cfg, results


def _settings_lines(text: str, heading: str) -> list[str]:
    block = text.split(heading, 1)[1].split("\n\n", 1)[0]
    return [ln for ln in block.splitlines() if " = " in ln]


def test_multi_gives_the_same_settings_at_every_scale(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """`doe optimize --multi` searches a grid of desirabilities, which are
    relative to each response's own range: it uses no solver, and its
    recommended settings do not move with the units."""
    seen = []
    for S in SCALES:
        matrix, cfg, results = _two_responses_study(tmp_path, S)
        multi_objective(matrix, cfg, results_dir=results)
        seen.append(_settings_lines(capsys.readouterr().out, "Recommended settings:"))
    assert seen[0] and all(s == seen[0] for s in seen)


def test_steepest_gives_the_same_path_at_every_scale(
        tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """`doe optimize --steepest` follows the linear model's gradient,
    normalised to its largest coefficient: no solver, and the same path
    whatever the units (only the predicted column scales)."""
    seen = []
    for S in SCALES:
        matrix, cfg, results = _study(tmp_path, S, FAILED_AT_1E5[0])
        args = SimpleNamespace(steepest=True, multi=False, results_dir=results,
                               partial=False, response=None)
        _run_optimize(matrix, cfg, args)  # type: ignore[arg-type]
        rows = capsys.readouterr().out.split("---\n", 1)[1].strip().splitlines()
        seen.append([row.split()[:3] for row in rows])
    assert len(seen[0]) == 11 and all(s == seen[0] for s in seen)


# -- the check itself --------------------------------------------------------

LINEAR = {"intercept": 5.0, "iodepth": 3.0, "numjobs": 1.0}  # best at the top corner


def test_a_point_on_its_bounds_with_the_gradient_pushing_out_is_accepted(
        monkeypatch: pytest.MonkeyPatch) -> None:
    corner = np.array([1.0, 1.0])
    _solver_returns(monkeypatch, OptimizeResult(
        x=corner, fun=-4.0 / 3.0, success=False, message="ABNORMAL_TERMINATION_IN_LNSRCH"))
    r = optimize_surface(_model(LINEAR), NAMES, FACTORS, n_restarts=1)
    assert r["accepted"] is True and r["converged"] is False
    assert r["optimal_settings"] == {"iodepth": "32", "numjobs": "8"}
    assert str(r["reason"]).startswith("L-BFGS-B stopped early (ABNORMAL_TERMINATION_IN_LNSRCH), "
                                       "but the point passes the optimality check: its largest "
                                       "projected gradient is 0.0e+00, within the limit of 1e-05")


def test_a_point_on_its_bounds_with_the_gradient_pointing_in_is_refused(
        monkeypatch: pytest.MonkeyPatch) -> None:
    _solver_returns(monkeypatch, OptimizeResult(
        x=np.array([-1.0, -1.0]), fun=4.0 / 3.0, success=False, message="ABNORMAL"))
    r = optimize_surface(_model(LINEAR), NAMES, FACTORS, n_restarts=1)
    assert r["accepted"] is False
    assert r["reason"] == ("L-BFGS-B did not converge (ABNORMAL), and the point fails the "
                           "optimality check: its largest projected gradient is 1, above "
                           "the limit of 1e-05 of the surface's scale")


def test_a_saddle_point_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zero gradient, but the surface still rises along numjobs: not an optimum."""
    _solver_returns(monkeypatch, OptimizeResult(
        x=np.array([0.0, 0.0]), fun=0.0, success=False, message="ABNORMAL"))
    saddle = {"intercept": 1e5, "iodepth^2": -1e5, "numjobs^2": 1e5}
    r = optimize_surface(_model(saddle), NAMES, FACTORS, direction="maximize", n_restarts=1)
    assert r["accepted"] is False
    assert r["reason"] == ("L-BFGS-B did not converge (ABNORMAL), and the point fails the "
                           "optimality check: it is a saddle point of the surface, not an optimum")
    # The same point is the minimum of the surface's mirror image.
    _solver_returns(monkeypatch, OptimizeResult(
        x=np.array([0.0, 0.0]), fun=0.0, success=False, message="ABNORMAL"))
    bowl = {"intercept": 1e5, "iodepth^2": 1e5, "numjobs^2": 1e5}
    r = optimize_surface(_model(bowl), NAMES, FACTORS, direction="minimize", n_restarts=1)
    assert r["accepted"] is True


def test_a_tie_goes_to_the_restart_that_converged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two restarts at the same point, one a rounding error lower but not
    converged: the converged one is kept, so no check is needed."""
    _solver_returns(
        monkeypatch,
        OptimizeResult(x=np.array([1.0, 1.0]), fun=-4.0 / 3.0 - 1e-12,
                       success=False, message="ABNORMAL"),
        OptimizeResult(x=np.array([1.0, 1.0]), fun=-4.0 / 3.0, success=True,
                       message="CONVERGENCE: NORM OF PROJECTED GRADIENT <= PGTOL"),
    )
    r = optimize_surface(_model(LINEAR), NAMES, FACTORS, n_restarts=2)
    assert r["converged"] is True and r["accepted"] is True
    assert r["reason"] == "L-BFGS-B converged (CONVERGENCE: NORM OF PROJECTED GRADIENT <= PGTOL)"


def test_a_clearly_better_point_is_not_a_tie(monkeypatch: pytest.MonkeyPatch) -> None:
    """A converged restart that is worse than one that did not converge is
    not used in its place: the better point goes to the check."""
    _solver_returns(
        monkeypatch,
        OptimizeResult(x=np.array([1.0, 1.0]), fun=-4.0 / 3.0, success=False, message="ABNORMAL"),
        OptimizeResult(x=np.array([1.0, -1.0]), fun=-2.0 / 3.0, success=True, message="CONVERGENCE"),
    )
    r = optimize_surface(_model(LINEAR), NAMES, FACTORS, n_restarts=2)
    assert r["converged"] is False and r["accepted"] is True
    assert r["optimal_settings"] == {"iodepth": "32", "numjobs": "8"}


# -- adaptive model_guided: the same rule -----------------------------------

def _guided(monkeypatch: pytest.MonkeyPatch, opt: dict[str, object]) -> list[ExperimentRun]:
    factors = [Factor(name="A", levels=["0", "10"], type="continuous"),
               Factor(name="B", levels=["0", "10"], type="continuous")]
    runs = [ExperimentRun(run_id=i + 1, block_id=1, factor_values={"A": a, "B": b})
            for i, (a, b) in enumerate([("0", "0"), ("10", "0"), ("0", "10"), ("10", "10")])]
    matrix = DesignMatrix(runs=runs, factor_names=["A", "B"], operation="full_factorial")
    resp = ResponseVar(name="y", optimize="maximize")
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[resp], block_count=1,
                    test_script="", operation="full_factorial", processed_directory="",
                    out_directory="")
    monkeypatch.setattr("doe.rsm.optimize_surface", lambda *a, **k: dict(opt))
    return _model_guided_strategy(runs, {1: 75.0, 2: 90.0, 3: 88.0, 4: 100.0}, resp, cfg,
                                  matrix, batch_size=3, rng=np.random.default_rng(0),
                                  start_run_id=10)


def test_model_guided_proposes_an_optimum_that_passed_the_check(
        monkeypatch: pytest.MonkeyPatch) -> None:
    out = _guided(monkeypatch, {"optimal_settings": {"A": "7.77", "B": "3.33"},
                                "converged": False, "accepted": True, "reason": "x"})
    assert out[0].factor_values == {"A": "7.77", "B": "3.33"}


def test_model_guided_leaves_out_an_optimum_that_failed_it(
        monkeypatch: pytest.MonkeyPatch) -> None:
    out = _guided(monkeypatch, {"optimal_settings": {"A": "7.77", "B": "3.33"},
                                "converged": False, "accepted": False, "reason": "x"})
    assert len(out) == 3
    assert {"A": "7.77", "B": "3.33"} not in [r.factor_values for r in out]
