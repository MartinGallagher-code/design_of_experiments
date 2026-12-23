# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Fit free parameters in a parametric simulator to observed data.

When a user has both:
  * a Python simulator they can control via parameters
    (e.g. a digital twin with knobs like noise_level, leak_rate)
  * real-world results from running the actual experiment

``calibrate`` finds the parameter values that minimise the weighted
sum of squared residuals between the simulator's output and the
observations, using ``scipy.optimize.minimize`` with bounds.

Example simulator signature::

    def simulate(factors, *, noise_level=0.1, leak_rate=0.05):
        return {"yield": ..., "purity": ...}

CLI::

    doe calibrate --config config.json \
        --func sim.py:simulate \
        --params noise_level:0.0:1.0 leak_rate:0.0:0.5 \
        --observed results/baseline-20260101 \
        --report calibration.json
"""

from __future__ import annotations

import inspect
import json
import math
import os
from dataclasses import dataclass, field, asdict
from collections.abc import Callable

import numpy as np
import numpy.typing as npt

from .models import ExperimentRun
from .simulate import _resolve_target


@dataclass
class CalibrationParam:
    name: str
    initial: float
    low: float
    high: float


@dataclass
class CalibrationResult:
    fitted_params: dict[str, float]
    initial_params: dict[str, float]
    bounds: dict[str, tuple[float, float]]
    rmse_before: float
    rmse_after: float
    converged: bool
    n_iterations: int
    per_response_rmse: dict[str, float] = field(default_factory=dict)


def calibrate(
    runs: list[ExperimentRun],
    observed: dict[int, dict[str, float]],
    func: Callable[..., dict[str, float]] | str,
    params: list[CalibrationParam],
    response_weights: dict[str, float] | None = None,
    seed: int | None = None,
) -> CalibrationResult:
    """Fit ``params`` so that ``func(factors, **params)`` matches ``observed``.

    Parameters
    ----------
    runs
        The runs whose factor settings are passed to the simulator.
    observed
        ``{run_id: {response_name: value}}`` — the ground-truth data.
    func
        Simulator (callable or ``module:function`` string). Must accept
        a factor dict plus the calibration parameters as keyword
        arguments and return a ``dict[str, float]`` of response values.
    params
        Parameter specs with bounds and initial values.
    response_weights
        Optional ``{response_name: weight}`` for weighting residuals.
        Missing weights default to 1.0.
    seed
        Reserved for future stochastic-simulator support; currently
        unused (the optimiser is deterministic given a deterministic
        simulator).
    """
    if isinstance(func, str):
        sim = _resolve_target(func)
    else:
        sim = func

    if not params:
        raise ValueError("calibrate requires at least one parameter.")
    names = [p.name for p in params]
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        raise ValueError(f"parameter(s) given more than once: {', '.join(repeated)}")
    _check_signature(sim, names)

    weights = response_weights or {}
    runs_with_data = [r for r in runs if r.run_id in observed]
    if not runs_with_data:
        raise ValueError("No runs have observed values to calibrate against.")

    # Discover the response set from the observed data, intersected with what
    # the simulator returns at the initial parameters (so we don't ask the
    # optimiser to chase residuals on responses the simulator can't produce).
    initial_kwargs = {p.name: p.initial for p in params}
    sample = sim(dict(runs_with_data[0].factor_values), **initial_kwargs)
    if not isinstance(sample, dict):
        # A ValueError, so the command prints one "Error:" line and exits 1
        # rather than a TypeError traceback (DOE-034 follow-up).
        raise ValueError(
            f"Simulator returned {type(sample).__name__}; expected dict "
            f"of response name -> value (e.g. {{\"y\": 1.5}})."
        )
    candidate_responses = set(sample.keys()) & {
        k for r in runs_with_data for k in observed[r.run_id]
    }
    if not candidate_responses:
        raise ValueError(
            "Simulator output and observed data have no responses in common."
        )
    response_names = sorted(candidate_responses)

    initial_params = {p.name: p.initial for p in params}
    rmse_before, _per_resp_before = _residual_metrics(
        sim, runs_with_data, observed, response_names, initial_params, weights,
    )

    # scipy.optimize.minimize works on a vector; assemble bounds + objective.
    x0 = np.array([p.initial for p in params], dtype=float)
    bounds = [(p.low, p.high) for p in params]

    def objective(x: npt.NDArray[np.float64]) -> float:
        kwargs = {p.name: float(v) for p, v in zip(params, x)}
        try:
            return _weighted_sse(
                sim, runs_with_data, observed, response_names, kwargs, weights,
            )
        except Exception:
            return 1e18

    n_iters = 0
    converged = False
    fitted_x = x0.copy()
    try:
        from scipy.optimize import minimize
        result = minimize(
            objective, x0, method="L-BFGS-B", bounds=bounds,
            options={"maxiter": 200, "ftol": 1e-9},
        )
        fitted_x = result.x
        converged = bool(result.success)
        n_iters = int(result.nit)
    except Exception:
        # Fallback: keep initial params if scipy fails outright
        converged = False

    fitted_params = {p.name: float(v) for p, v in zip(params, fitted_x)}
    rmse_after, per_resp_after = _residual_metrics(
        sim, runs_with_data, observed, response_names, fitted_params, weights,
    )
    if not math.isfinite(rmse_after):
        # A fit that produced nothing is a failure, not a result (DOE-034 F32).
        raise ValueError(
            f"the calibration gave no finite residuals (RMSE {rmse_after}): the "
            f"simulator returned NaN or infinite values, or failed, at the "
            f"fitted parameters {fitted_params}."
        )

    return CalibrationResult(
        fitted_params=fitted_params,
        initial_params=initial_params,
        bounds={p.name: (p.low, p.high) for p in params},
        rmse_before=rmse_before,
        rmse_after=rmse_after,
        converged=converged,
        n_iterations=n_iters,
        per_response_rmse=per_resp_after,
    )


def _check_signature(sim: Callable[..., dict[str, float]], names: list[str]) -> None:
    """Refuse --params that the simulator does not take, or that miss one it
    needs.

    The simulator is called as ``sim(factors, **params)``. A wrong name used
    to end in a ``TypeError`` traceback on the first call (DOE-034 F32). A
    callable whose signature cannot be read is not checked.
    """
    try:
        sig = inspect.signature(sim)
    except (TypeError, ValueError):
        return
    plist = list(sig.parameters.values())
    positional = (inspect.Parameter.POSITIONAL_ONLY,
                  inspect.Parameter.POSITIONAL_OR_KEYWORD)
    if plist and plist[0].kind in positional:
        plist = plist[1:]  # the factor dict
    var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in plist)
    takes = [p.name for p in plist if p.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)]
    needs = [p.name for p in plist if p.name in takes and p.default is p.empty]
    extra = [] if var_kw else [n for n in names if n not in takes]
    missing = [n for n in needs if n not in names]
    problems = []
    if extra:
        problems.append(f"it takes no parameter {', '.join(extra)}")
    if missing:
        problems.append(f"it needs {', '.join(missing)}, which --params does not give")
    if problems:
        raise ValueError(
            f"--params do not match the simulator {getattr(sim, '__name__', sim)}"
            f"{sig}: " + "; ".join(problems)
        )


def _weighted_sse(
    sim: Callable[..., dict[str, float]],
    runs: list[ExperimentRun],
    observed: dict[int, dict[str, float]],
    response_names: list[str],
    kwargs: dict[str, float],
    weights: dict[str, float],
) -> float:
    total = 0.0
    for run in runs:
        result = sim(dict(run.factor_values), **kwargs)
        for name in response_names:
            if name not in observed[run.run_id] or name not in result:
                continue
            w = float(weights.get(name, 1.0))
            diff = float(result[name]) - float(observed[run.run_id][name])
            total += w * diff * diff
    return total


def _residual_metrics(
    sim: Callable[..., dict[str, float]],
    runs: list[ExperimentRun],
    observed: dict[int, dict[str, float]],
    response_names: list[str],
    kwargs: dict[str, float],
    weights: dict[str, float],
) -> tuple[float, dict[str, float]]:
    sq_total = 0.0
    n_total = 0
    per_resp: dict[str, list[float]] = {name: [] for name in response_names}
    for run in runs:
        try:
            raw: object = sim(dict(run.factor_values), **kwargs)
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue  # counted as a failed run, as an exception is
        result = raw
        for name in response_names:
            if name not in observed[run.run_id] or name not in result:
                continue
            diff = float(result[name]) - float(observed[run.run_id][name])
            per_resp[name].append(diff * diff)
            w = float(weights.get(name, 1.0))
            sq_total += w * diff * diff
            n_total += 1
    rmse = float(np.sqrt(sq_total / n_total)) if n_total else float("inf")
    per_rmse = {
        name: float(np.sqrt(np.mean(sq))) if sq else float("inf")
        for name, sq in per_resp.items()
    }
    return rmse, per_rmse


def parse_param_spec(spec: str) -> CalibrationParam:
    """Parse 'name:low:high' or 'name:initial:low:high'."""
    name, *numbers = spec.split(":")
    if len(numbers) not in (2, 3):
        raise ValueError(
            f"Param spec must be 'name:low:high' or 'name:initial:low:high', "
            f"got {spec!r}"
        )
    if not name:
        raise ValueError(f"Param spec {spec!r} has no name")
    try:
        values = [float(v) for v in numbers]
    except ValueError:
        raise ValueError(f"Param {name!r} needs numbers, got {spec!r}") from None
    low_f, high_f = values[-2:]
    initial = values[0] if len(values) == 3 else (low_f + high_f) / 2.0
    # Infinite or NaN bounds made the starting value NaN, and the fit
    # reported NaN with status 0 (DOE-034 F32).
    if not (math.isfinite(low_f) and math.isfinite(high_f) and math.isfinite(initial)):
        raise ValueError(f"Param {name!r} needs finite numbers, got {spec!r}")
    if low_f > high_f:
        raise ValueError(f"Param {name!r} bounds reversed: low={low_f} > high={high_f}")
    if not low_f <= initial <= high_f:
        raise ValueError(f"Param {name!r} initial value {initial:g} is outside "
                         f"its bounds [{low_f:g}, {high_f:g}]")
    return CalibrationParam(name=name, initial=initial, low=low_f, high=high_f)


def load_observed(session_dir: str, runs: list[ExperimentRun]) -> dict[int, dict[str, float]]:
    """Load run_*.json from a session directory keyed by run_id."""
    if not os.path.isdir(session_dir):
        raise FileNotFoundError(
            f"Observed-data session directory not found: '{session_dir}'"
        )
    out: dict[int, dict[str, float]] = {}
    for run in runs:
        path = os.path.join(session_dir, f"run_{run.run_id}.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path) as f:
                payload = json.load(f)
        except ValueError:  # not JSON, or not UTF-8
            continue
        if not isinstance(payload, dict):
            continue
        coerced: dict[str, float] = {}
        for k, v in payload.items():
            try:
                coerced[k] = float(v)
            except (TypeError, ValueError):
                continue
        if coerced:
            out[run.run_id] = coerced
    if not out:
        raise FileNotFoundError(
            f"No usable run_*.json files found in '{session_dir}'."
        )
    return out


def write_calibration_report(result: CalibrationResult, path: str) -> None:
    output_dir = os.path.dirname(path)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    with open(path, "w") as f:
        json.dump(asdict(result), f, indent=2)
