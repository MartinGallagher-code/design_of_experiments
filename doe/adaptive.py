# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Adaptive / sequential experimentation support.

Allows multi-phase experiments where each phase is informed by previous
results.  After running an initial design, use ``plan_next_batch`` to
generate the next batch of runs based on model predictions.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field, asdict
from typing import TYPE_CHECKING, Callable, cast
from collections.abc import Mapping

import numpy as np

if TYPE_CHECKING:
    from .bo import GPModel

from .models import (
    DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar,
)


@dataclass
class AdaptiveConfig:
    strategy: str = "refine"        # refine | explore | balanced
    batch_size: int = 4
    stopping_effect_threshold: float = 0.0   # stop if every fitted |effect| < threshold
    stopping_power_threshold: float = 0.0    # stop if power for the largest effect >= threshold
    stopping_max_phases: int = 10
    response_name: str | None = None         # focus on specific response


@dataclass
class FittedEffect:
    """One factor's effect in the first-order model the stopping rules use.

    ``effect`` is the fitted change in the response across the factor: from
    its lowest level to its highest for a numeric factor, and from its
    lowest-scoring level to its highest-scoring one for a categorical factor.
    ``power`` is the power of the model's partial F test for the factor
    (alpha 0.05) when the true effect equals the fitted one; ``None`` when
    the model leaves no degrees of freedom for error.
    """
    factor_name: str
    effect: float
    power: float | None


# Significance level of the test behind ``stopping_power_threshold``.
STOPPING_ALPHA = 0.05


@dataclass
class AdaptiveState:
    phase: int
    total_runs: int
    completed_phases: list[dict[str, object]] = field(default_factory=list)
    should_stop: bool = False
    stop_reason: str = ""


def plan_next_batch(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    adaptive_cfg: AdaptiveConfig,
    results_dir: str | None = None,
    seed: int | None = None,
    state_name: str | None = None,
) -> tuple[DesignMatrix, AdaptiveState]:
    """Analyse existing results and generate the next batch of runs.

    Parameters
    ----------
    matrix : DesignMatrix
        The original design matrix.
    cfg : DOEConfig
        Experiment configuration.
    adaptive_cfg : AdaptiveConfig
        Adaptive strategy and stopping parameters.
    results_dir : str | None
        Directory with run result files.
    seed : int | None
        Random seed for reproducibility.

    Returns
    -------
    tuple of (DesignMatrix, AdaptiveState)
        The new batch of runs and the current adaptive state.

    Raises
    ------
    ValueError
        If the strategy is not one of ``ADAPTIVE_STRATEGIES`` or
        ``response_name`` names no response (each used to fall back silently,
        to ``balanced`` and to the first response).
    """
    from .config import check_adaptive
    check_adaptive(adaptive_cfg, [r.name for r in cfg.responses])

    results_dir = results_dir or cfg.out_directory or "results"

    # Adaptive state lives at the BASE level (not in any rotating session
    # subdirectory) so phase history survives `--session` switches. The
    # caller can branch trajectories via state_name → adaptive_state_<name>.json.
    state_dir = cfg.out_directory or results_dir
    state = _load_state(state_dir, state_name=state_name)
    if state is None:
        state = AdaptiveState(phase=0, total_runs=0)

    # Load existing results. With none at all, say so here, before
    # _load_all_results prints a "Partial mode" line and raises its own
    # error about a partial analysis (which next-batch does not do).
    if not any(os.path.exists(os.path.join(results_dir, f"run_{r.run_id}.json"))
               for r in matrix.runs):
        raise FileNotFoundError(
            f"No result files found in '{results_dir}'. "
            "Run the initial experiment first."
        )
    from .analysis import _load_all_results, _coerce_response_value
    all_data = _load_all_results(matrix.runs, results_dir, partial=True)

    # Choose the response to optimize
    resp = None
    if adaptive_cfg.response_name:
        resp = next((r for r in cfg.responses if r.name == adaptive_cfg.response_name), None)
    if resp is None:
        resp = cfg.responses[0]

    # Build responses dict for the chosen response
    responses: dict[int, float] = {}
    for run in matrix.runs:
        data = all_data.get(run.run_id, {})
        value = _coerce_response_value(data, resp.name, run.run_id, results_dir)
        if value is not None:
            responses[run.run_id] = value

    valid_runs = [r for r in matrix.runs if r.run_id in responses]
    if not valid_runs:
        raise FileNotFoundError(
            f"No data for response '{resp.name}' in '{results_dir}'."
        )

    # Check stopping criteria
    effects = _fitted_effects(valid_runs, responses, matrix.factor_names, cfg.factors)
    should_stop, stop_reason = _check_stopping(adaptive_cfg, state, effects)

    state.total_runs = len(all_data)
    state.should_stop = should_stop
    state.stop_reason = stop_reason

    if should_stop:
        # A call that recommends stopping generates no batch, so it is not
        # a phase: state.phase stays the number of batches generated.
        _save_state(state, state_dir, state_name=state_name)
        return DesignMatrix(runs=[], factor_names=matrix.factor_names,
                           operation="adaptive", metadata={}), state

    state.phase += 1

    # Generate next batch
    rng = np.random.default_rng(seed)
    max_run_id = max(r.run_id for r in matrix.runs)

    from .constraints import feasibility_check
    feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)

    from .mixture import is_mixture_operation
    mixture = is_mixture_operation(cfg.operation)
    if mixture and adaptive_cfg.strategy == "multi_objective":
        raise ValueError(
            "the multi_objective strategy is not available for a mixture design: "
            "it searches the box of the components' ranges, where almost no point "
            "is a blend. Use refine, explore, balanced, model_guided or bayesian, "
            "which propose blends on the simplex")

    def propose(
        n: int, first_id: int, attempt_seed: int | None,
    ) -> list[ExperimentRun]:
        """``n`` runs from the chosen strategy, numbered after ``first_id``."""
        if mixture:
            return _mixture_batch(
                adaptive_cfg.strategy, valid_runs, responses, resp, cfg, n, rng,
                first_id, feasible, attempt_seed)
        if adaptive_cfg.strategy == "refine":
            return _refine_strategy(
                valid_runs, responses, cfg, matrix, n, rng, first_id,
                direction=resp.optimize, feasible=feasible,
            )
        if adaptive_cfg.strategy == "explore":
            return _explore_strategy(
                valid_runs, cfg, matrix, n, rng, first_id, feasible=feasible,
            )
        if adaptive_cfg.strategy == "model_guided":
            return _model_guided_strategy(
                valid_runs, responses, resp, cfg, matrix, n, rng, first_id,
            )
        if adaptive_cfg.strategy == "bayesian":
            return _bayesian_strategy(
                valid_runs, responses, resp, cfg, matrix,
                n, first_id, seed=attempt_seed,
            )
        if adaptive_cfg.strategy == "multi_objective":
            return _multi_objective_strategy(
                valid_runs, results_dir, cfg, matrix,
                n, first_id, seed=attempt_seed,
            )
        # balanced
        half = n // 2
        refine_n = max(1, half)
        explore_n = max(1, n - refine_n)
        runs = _refine_strategy(
            valid_runs, responses, cfg, matrix, refine_n, rng, first_id,
            direction=resp.optimize, feasible=feasible,
        )
        max_id_after = max((r.run_id for r in runs), default=first_id)
        runs.extend(_explore_strategy(
            valid_runs, cfg, matrix, explore_n, rng, max_id_after,
            feasible=feasible,
        ))
        return runs

    new_runs = propose(adaptive_cfg.batch_size, max_run_id, seed)
    n_infeasible = 0
    if feasible is not None:
        new_runs, n_infeasible = _feasible_batch(
            propose, new_runs, feasible, adaptive_cfg.batch_size, max_run_id, seed,
        )
        if n_infeasible:
            print(
                f"Constraints removed {n_infeasible} proposed run(s) that broke them; "
                f"{len(new_runs)} feasible run(s) kept"
                + (" (replacements drawn)." if len(new_runs) == adaptive_cfg.batch_size
                   else f" (no feasible replacement found for the other "
                        f"{adaptive_cfg.batch_size - len(new_runs)})."),
                file=sys.stderr,
            )

    state.completed_phases.append({
        "phase": state.phase,
        "n_runs": len(new_runs),
        "strategy": adaptive_cfg.strategy,
    })
    _save_state(state, state_dir, state_name=state_name)

    new_matrix = DesignMatrix(
        runs=new_runs,
        factor_names=matrix.factor_names,
        operation=f"adaptive_phase_{state.phase}",
        metadata={
            "n_factors": len(cfg.factors),
            "n_base_runs": len(new_runs),
            "n_blocks": 1,
            "n_total_runs": len(new_runs),
            "phase": state.phase,
            "strategy": adaptive_cfg.strategy,
            "n_infeasible_dropped": n_infeasible,
        },
    )

    return new_matrix, state


# How many more times plan_next_batch asks a strategy for runs to replace
# the ones a constraint dropped, and the most it asks for at once.
_MAX_REPLACEMENT_ROUNDS = 8
_MAX_REPLACEMENT_FACTOR = 64


def _feasible_batch(
    propose: Callable[[int, int, int | None], list[ExperimentRun]],
    proposed: list[ExperimentRun],
    feasible: Callable[[Mapping[str, str]], bool],
    batch_size: int,
    max_run_id: int,
    seed: int | None,
) -> tuple[list[ExperimentRun], int]:
    """Drop the proposed runs that break a constraint and ask the strategy
    for replacements, a larger draw each round, until the batch is full or
    the rounds run out. Returns the feasible runs, numbered after
    ``max_run_id``, and how many proposed runs were dropped.

    A seeded strategy (bayesian, multi_objective) is given a different seed
    each round, so it does not propose the same runs again.
    """
    kept = [r for r in proposed if feasible(r.factor_values)]
    n_dropped = len(proposed) - len(kept)
    # The balanced strategy proposes two runs for a batch of one.
    batch_size = max(batch_size, len(proposed))
    for attempt in range(1, _MAX_REPLACEMENT_ROUNDS + 1):
        if len(kept) >= batch_size:
            break
        missing = batch_size - len(kept)
        n_ask = min(missing * 2 ** attempt, batch_size * _MAX_REPLACEMENT_FACTOR)
        attempt_seed = None if seed is None else seed + attempt
        for run in propose(n_ask, max_run_id, attempt_seed):
            # A strategy that always proposes its model optimum would add it
            # again each round: a replacement must be a new setting.
            if (len(kept) < batch_size and feasible(run.factor_values)
                    and all(run.factor_values != k.factor_values for k in kept)):
                kept.append(run)
    kept = kept[:batch_size]
    for offset, run in enumerate(kept, start=1):
        run.run_id = max_run_id + offset
    return kept, n_dropped


def _fitted_effects(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
) -> list[FittedEffect]:
    """Fit a first-order model to every run and return each factor's effect.

    A numeric factor is one column, coded -1 at its lowest level and +1 at
    its highest (as ``doe.rsm`` codes it), so its effect is twice its
    coefficient, whatever settings the adaptive batches added in between. A
    categorical factor gets an indicator column for each level seen in the
    runs but the first, and its effect is the spread of its fitted level
    effects. Comparing level means instead, as ``doe analyze``'s main
    effects do, makes every new adaptive setting a level of its own, and the
    spread of those single-run "levels" only grows with the runs.

    Returns ``[]`` when the model cannot be estimated (fewer independent
    runs than terms).
    """
    from scipy.stats import f as f_dist, ncf
    from .rsm import _encode_factor_value, _factor_range

    factor_map = {f.name: f for f in factors}
    n = len(valid_runs)
    columns: list[np.ndarray] = [np.ones(n)]
    # Per factor: (name, indices of its columns in X, numeric?)
    terms: list[tuple[str, list[int], bool]] = []
    for fname in factor_names:
        factor = factor_map[fname]
        values = [run.factor_values[fname] for run in valid_runs]
        numeric = factor.type in ("continuous", "ordinal")
        if numeric:
            try:
                _factor_range(factor)
                for v in values:
                    float(v)
            except ValueError:
                numeric = False
        if numeric:
            columns.append(np.array([_encode_factor_value(v, factor) for v in values]))
            terms.append((fname, [len(columns) - 1], True))
        else:
            seen = sorted(set(values))
            idx = []
            for level in seen[1:]:
                columns.append(np.array([1.0 if v == level else 0.0 for v in values]))
                idx.append(len(columns) - 1)
            terms.append((fname, idx, False))

    X = np.column_stack(columns)
    y = np.array([responses[run.run_id] for run in valid_runs])
    p = X.shape[1]
    if np.linalg.matrix_rank(X) < p:
        return []
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    df_error = n - p
    xtx_inv = np.linalg.inv(X.T @ X)
    mse = float(np.sum((y - X @ beta) ** 2)) / df_error if df_error > 0 else 0.0

    effects: list[FittedEffect] = []
    for fname, idx, numeric in terms:
        coefs = beta[idx]
        if numeric:
            effect = 2.0 * float(coefs[0])
        else:
            levels = [0.0] + [float(c) for c in coefs]
            effect = max(levels) - min(levels)
        power: float | None = None
        if df_error > 0 and idx:
            if mse <= 1e-12 * max(1.0, float(np.mean(y ** 2))):
                power = 1.0  # no noise: any effect is detected
            else:
                v = xtx_inv[np.ix_(idx, idx)]
                ncp = float(coefs @ np.linalg.solve(v, coefs)) / mse
                crit = f_dist.ppf(1.0 - STOPPING_ALPHA, len(idx), df_error)
                power = float(ncf.sf(crit, len(idx), df_error, ncp))
        effects.append(FittedEffect(factor_name=fname, effect=effect, power=power))
    return effects


def _check_stopping(
    adaptive_cfg: AdaptiveConfig,
    state: AdaptiveState,
    effects: list[FittedEffect],
) -> tuple[bool, str]:
    """Check if the adaptive experiment should stop.

    ``state.phase`` is the number of batches generated so far, so
    ``stopping_max_phases = N`` lets N batches be generated. The effect and
    power rules look at the factor with the largest fitted effect.
    """
    if adaptive_cfg.stopping_max_phases > 0 and state.phase >= adaptive_cfg.stopping_max_phases:
        return True, f"Maximum phases reached ({adaptive_cfg.stopping_max_phases})"

    if not effects:
        return False, ""
    largest = max(effects, key=lambda e: abs(e.effect))
    max_effect = abs(largest.effect)

    if adaptive_cfg.stopping_effect_threshold > 0:
        if max_effect < adaptive_cfg.stopping_effect_threshold:
            return True, (
                f"Max effect ({max_effect:.4f}) below threshold "
                f"({adaptive_cfg.stopping_effect_threshold})"
            )

    if adaptive_cfg.stopping_power_threshold > 0 and largest.power is not None:
        if largest.power >= adaptive_cfg.stopping_power_threshold:
            return True, (
                f"Power ({largest.power:.4f}) for the largest effect "
                f"({largest.factor_name}: {max_effect:.4f}) reached threshold "
                f"({adaptive_cfg.stopping_power_threshold})"
            )

    return False, ""


def _per_point_noise_from_replicates(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
) -> np.ndarray | None:
    """Estimate variance per training point from replicate scatter.

    For each unique factor-setting tuple with k > 1 observations, compute
    the unbiased sample variance ``Var = sum((y - mean)^2) / (k - 1)`` and
    assign it to every replicate of that setting. Singletons fall back to
    the pooled variance across all replicate groups (or zero if there
    are no replicates at all → returns ``None`` so fit_gp uses a single
    homoscedastic σ_n²).
    """
    from collections import defaultdict
    groups: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for i, run in enumerate(valid_runs):
        key = tuple(run.factor_values.get(f, "") for f in factor_names)
        groups[key].append(i)

    has_replicate = any(len(idxs) > 1 for idxs in groups.values())
    if not has_replicate:
        return None

    n = len(valid_runs)
    noise = np.zeros(n)
    pooled_sq_dev = 0.0
    pooled_df = 0
    group_var: dict[tuple[str, ...], float] = {}
    for key, idxs in groups.items():
        if len(idxs) <= 1:
            continue
        vals = np.asarray([float(responses[valid_runs[i].run_id]) for i in idxs])
        mean = vals.mean()
        sq_dev = float(np.sum((vals - mean) ** 2))
        var = sq_dev / (len(idxs) - 1)
        group_var[key] = var
        pooled_sq_dev += sq_dev
        pooled_df += len(idxs) - 1
    pooled_var = pooled_sq_dev / pooled_df if pooled_df > 0 else 0.0

    for key, idxs in groups.items():
        if key in group_var:
            for i in idxs:
                noise[i] = group_var[key]
        else:
            for i in idxs:
                noise[i] = pooled_var
    return noise


def _multi_objective_strategy(
    valid_runs: list[ExperimentRun],
    results_dir: str,
    cfg: DOEConfig,
    matrix: DesignMatrix,
    batch_size: int,
    start_run_id: int,
    seed: int | None = None,
) -> list[ExperimentRun]:
    """Multi-objective BO across every response in ``cfg.responses``.

    Fits one GP per response and picks the batch via random Tchebycheff
    scalarisations of expected improvement. Falls back to ``model_guided``
    on the first response if the multi-objective fit fails (e.g. the
    user only declared one response, or there's not enough data per
    response).
    """
    from .bo import fit_gp, propose_batch_multi_objective

    if len(cfg.responses) < 2:
        # Reuse the single-response BO path for mono-objective cases.
        return _bayesian_strategy(
            valid_runs,
            _load_response_dict(matrix, results_dir, cfg.responses[0].name),
            cfg.responses[0], cfg, matrix,
            batch_size, start_run_id, seed=seed,
        )

    encoder = _build_factor_encoder(matrix.factor_names, cfg.factors)
    if encoder is None:
        return _model_guided_strategy(
            valid_runs,
            _load_response_dict(matrix, results_dir, cfg.responses[0].name),
            cfg.responses[0], cfg, matrix,
            batch_size, np.random.default_rng(seed), start_run_id,
        )

    X_train = np.array(
        [encoder.encode(run.factor_values) for run in valid_runs], dtype=float,
    )

    gps: list[GPModel] = []
    directions: list[str] = []
    for resp in cfg.responses:
        responses = _load_response_dict(matrix, results_dir, resp.name)
        usable_idx = [i for i, run in enumerate(valid_runs)
                      if run.run_id in responses]
        if len(usable_idx) < 2:
            return _bayesian_strategy(
                valid_runs,
                _load_response_dict(matrix, results_dir, cfg.responses[0].name),
                cfg.responses[0], cfg, matrix,
                batch_size, start_run_id, seed=seed,
            )
        X_resp = X_train[usable_idx]
        y_resp = np.asarray(
            [responses[valid_runs[i].run_id] for i in usable_idx], dtype=float,
        )
        try:
            gp = fit_gp(X_resp, y_resp, seed=seed)
        except Exception:
            return _bayesian_strategy(
                valid_runs,
                _load_response_dict(matrix, results_dir, cfg.responses[0].name),
                cfg.responses[0], cfg, matrix,
                batch_size, start_run_id, seed=seed,
            )
        gps.append(gp)
        directions.append(resp.optimize)

    # Multi-objective candidate scoring needs raw bounds; we pass [-1, 1]
    # for numeric dims and let propose_batch_multi_objective fantasise on
    # the encoded space. Because each categorical block is a 1-of-k
    # indicator, treating it as continuous in [0, 1] still produces
    # legal one-hot vectors after we decode via argmax.
    bounds = np.array(
        [[-1.0, 1.0]] * encoder.n_numeric_dims +
        [[0.0, 1.0]] * (encoder.n_dims - encoder.n_numeric_dims)
    )
    try:
        proposed = propose_batch_multi_objective(
            gps, bounds, batch_size, directions, seed=seed,
        )
    except Exception:
        return _bayesian_strategy(
            valid_runs,
            _load_response_dict(matrix, results_dir, cfg.responses[0].name),
            cfg.responses[0], cfg, matrix,
            batch_size, start_run_id, seed=seed,
        )

    runs: list[ExperimentRun] = []
    run_id = start_run_id
    for coded_row in proposed:
        run_id += 1
        factor_values = encoder.decode(coded_row)
        runs.append(ExperimentRun(
            run_id=run_id, block_id=1, factor_values=factor_values,
        ))
    return runs


def _load_response_dict(
    matrix: DesignMatrix, results_dir: str, response_name: str,
) -> dict[int, float]:
    from .analysis import _load_all_results, _coerce_response_value
    all_data = _load_all_results(matrix.runs, results_dir, partial=True)
    out: dict[int, float] = {}
    for run in matrix.runs:
        data = all_data.get(run.run_id, {})
        v = _coerce_response_value(data, response_name, run.run_id, results_dir)
        if v is not None:
            out[run.run_id] = v
    return out


def _bayesian_strategy(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    resp: ResponseVar,
    cfg: DOEConfig,
    matrix: DesignMatrix,
    batch_size: int,
    start_run_id: int,
    seed: int | None = None,
) -> list[ExperimentRun]:
    """Use a GP surrogate + Expected Improvement to pick the next batch.

    Encodes numeric factors to coded ``[-1, 1]`` and categorical factors
    to one-hot blocks so the GP can see both. Falls back to
    ``model_guided`` if no factor is usable or the GP fit fails outright.
    """
    from .bo import fit_gp

    encoder = _build_factor_encoder(matrix.factor_names, cfg.factors)
    if encoder is None or len(valid_runs) < 2:
        return _model_guided_strategy(
            valid_runs, responses, resp, cfg, matrix,
            batch_size, np.random.default_rng(seed), start_run_id,
        )

    X_train = np.array(
        [encoder.encode(run.factor_values) for run in valid_runs], dtype=float,
    )
    y_train = np.array(
        [float(responses[run.run_id]) for run in valid_runs], dtype=float,
    )

    noise = _per_point_noise_from_replicates(valid_runs, responses, matrix.factor_names)

    try:
        gp = fit_gp(X_train, y_train, seed=seed, noise_per_point=noise)
    except Exception:
        return _model_guided_strategy(
            valid_runs, responses, resp, cfg, matrix,
            batch_size, np.random.default_rng(seed), start_run_id,
        )

    try:
        proposed = encoder.propose_with_gp(
            gp, batch_size, direction=resp.optimize, seed=seed,
        )
    except Exception:
        return _model_guided_strategy(
            valid_runs, responses, resp, cfg, matrix,
            batch_size, np.random.default_rng(seed), start_run_id,
        )

    runs: list[ExperimentRun] = []
    run_id = start_run_id
    for coded_row in proposed:
        run_id += 1
        factor_values = encoder.decode(coded_row)
        runs.append(ExperimentRun(
            run_id=run_id, block_id=1, factor_values=factor_values,
        ))
    return runs


@dataclass
class _FactorEncoder:
    """Numeric-RBF + one-hot-categorical encoder for the GP surrogate.

    Numeric factors with a numeric range become one column in coded
    ``[-1, 1]`` space, from their lowest level to their highest
    (``rsm._factor_range``, the range the fit codes them over, however many
    levels they have). Categorical factors with k levels become a
    block of k columns whose values are 1 / k-1 (one-hot scaled to keep
    Euclidean distances comparable across blocks). A factor with neither
    a numeric range nor categorical levels is ignored — the user can
    pin it via ``fixed_factors``.
    """
    factor_names: list[str]                              # original order
    numeric_names: list[str]
    numeric_bounds: list[tuple[float, float]]
    categorical_names: list[str]
    categorical_levels: list[list[str]]
    factor_map: dict[str, Factor]
    n_numeric_dims: int
    cat_offsets: list[int]                               # start index per categorical block
    n_dims: int

    @classmethod
    def _build(
        cls, factor_names: list[str], factors: list[Factor],
    ) -> _FactorEncoder | None:
        from .rsm import _factor_range
        factor_map = {f.name: f for f in factors}
        numeric_names: list[str] = []
        numeric_bounds: list[tuple[float, float]] = []
        categorical_names: list[str] = []
        categorical_levels: list[list[str]] = []

        for fname in factor_names:
            f = factor_map[fname]
            if f.type in ("continuous", "ordinal"):
                try:
                    low, high = _factor_range(f)
                except (TypeError, ValueError):
                    continue
                if low == high:
                    continue
                numeric_names.append(fname)
                numeric_bounds.append((low, high))
            else:
                lvls = list(dict.fromkeys(f.levels))  # preserve order, dedup
                if len(lvls) >= 2:
                    categorical_names.append(fname)
                    categorical_levels.append(lvls)

        if not numeric_names and not categorical_names:
            return None

        n_num = len(numeric_names)
        cat_offsets: list[int] = []
        running = n_num
        for lvls in categorical_levels:
            cat_offsets.append(running)
            running += len(lvls)
        return cls(
            factor_names=list(factor_names),
            numeric_names=numeric_names,
            numeric_bounds=numeric_bounds,
            categorical_names=categorical_names,
            categorical_levels=categorical_levels,
            factor_map=factor_map,
            n_numeric_dims=n_num,
            cat_offsets=cat_offsets,
            n_dims=running,
        )

    def encode(self, factor_values: dict[str, str]) -> list[float]:
        row = [0.0] * self.n_dims
        for j, fname in enumerate(self.numeric_names):
            low, high = self.numeric_bounds[j]
            try:
                v = float(factor_values[fname])
            except (TypeError, ValueError):
                v = (low + high) / 2.0
            row[j] = 2.0 * (v - low) / (high - low) - 1.0
        for j, fname in enumerate(self.categorical_names):
            lvls = self.categorical_levels[j]
            v_cat = factor_values.get(fname, lvls[0])
            try:
                idx = lvls.index(v_cat)
            except ValueError:
                idx = 0
            offset = self.cat_offsets[j]
            row[offset + idx] = 1.0
        return row

    def decode(self, coded_row: np.ndarray) -> dict[str, str]:
        from .rsm import _format_factor_value
        out: dict[str, str] = {}
        for j, fname in enumerate(self.numeric_names):
            low, high = self.numeric_bounds[j]
            cv = float(np.clip(coded_row[j], -1.0, 1.0))
            decoded = low + (cv + 1.0) / 2.0 * (high - low)
            out[fname] = _format_factor_value(self.factor_map[fname], decoded)
        for j, fname in enumerate(self.categorical_names):
            offset = self.cat_offsets[j]
            block = coded_row[offset:offset + len(self.categorical_levels[j])]
            idx = int(np.argmax(block))
            out[fname] = self.categorical_levels[j][idx]
        # Fill un-encoded factors with their first level (e.g. fixed factors).
        for fname in self.factor_names:
            if fname not in out:
                f = self.factor_map.get(fname)
                out[fname] = f.levels[0] if (f and f.levels) else ""
        return out

    def sample_candidate_set(
        self, n_candidates: int, rng: np.random.Generator,
    ) -> np.ndarray:
        """Random candidate matrix in the encoded space."""
        X = np.zeros((n_candidates, self.n_dims))
        if self.n_numeric_dims:
            X[:, :self.n_numeric_dims] = rng.uniform(
                -1.0, 1.0, size=(n_candidates, self.n_numeric_dims),
            )
        for j, fname in enumerate(self.categorical_names):
            offset = self.cat_offsets[j]
            n_lvls = len(self.categorical_levels[j])
            picks = rng.integers(low=0, high=n_lvls, size=n_candidates)
            for i, p in enumerate(picks):
                X[i, offset + int(p)] = 1.0
        return X

    def propose_with_gp(
        self,
        gp: GPModel,
        batch_size: int,
        direction: str = "maximize",
        n_candidates: int = 2000,
        seed: int | None = None,
    ) -> np.ndarray:
        """Pick a batch by EI on a randomly sampled candidate set, with
        constant-liar fantasising. Same logic as :func:`doe.bo.propose_batch`
        but on the mixed candidate space — categorical levels are
        sampled discretely each iteration, numerics uniformly in [-1, 1]."""
        return _propose_ei_batch(gp, batch_size, self.sample_candidate_set,
                                 direction, n_candidates, seed)


def _propose_ei_batch(
    gp: GPModel,
    batch_size: int,
    sample: Callable[[int, np.random.Generator], np.ndarray],
    direction: str = "maximize",
    n_candidates: int = 2000,
    seed: int | None = None,
) -> np.ndarray:
    """A batch picked by expected improvement over the candidates *sample*
    draws (``sample(n, rng)``, one candidate per row), with constant-liar
    fantasising: each pick is added to the GP at the best value so far
    before the next is chosen."""
    from .bo import expected_improvement, fit_gp, predict
    rng = np.random.default_rng(seed)
    chosen: list[np.ndarray] = []
    if direction == "minimize":
        best_norm = float(np.min(gp.y_train))
    else:
        best_norm = float(np.max(gp.y_train))
    best_orig = best_norm * gp.y_std + gp.y_mean

    current_gp = gp
    for _ in range(batch_size):
        candidates = sample(n_candidates, rng)
        ei = expected_improvement(
            current_gp, candidates, best_orig, direction=direction,
        )
        for c in chosen:
            dists = np.linalg.norm(candidates - c, axis=1)
            ei = ei * (1.0 - np.exp(-(dists ** 2) / 0.04))
        if not np.any(ei > 0):
            _, var = predict(current_gp, candidates)
            idx = int(np.argmax(var))
        else:
            idx = int(np.argmax(ei))
        chosen.append(candidates[idx].copy())

        X_new = np.vstack([current_gp.X_train, candidates[idx][None, :]])
        y_new_norm = np.append(current_gp.y_train, best_norm)
        y_new = y_new_norm * current_gp.y_std + current_gp.y_mean
        try:
            current_gp = fit_gp(X_new, y_new, seed=seed)
        except Exception:
            pass

    return np.vstack(chosen)


def _build_factor_encoder(
    factor_names: list[str], factors: list[Factor],
) -> _FactorEncoder | None:
    return _FactorEncoder._build(factor_names, factors)


def _model_guided_strategy(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    resp: ResponseVar,
    cfg: DOEConfig,
    matrix: DesignMatrix,
    batch_size: int,
    rng: np.random.Generator,
    start_run_id: int,
) -> list[ExperimentRun]:
    """Pick a batch combining model-optimum and max-uncertainty candidates.

    Fits a quadratic RSM on the existing results (linear if the design
    can't support quadratic), finds the predicted optimum via
    ``optimize_surface``, and adds runs at points with the highest
    leverage-scaled prediction variance — i.e. the locations the current
    model is least sure about. Uses no new dependencies (the GP-style
    acquisition functions of full Bayesian optimization are out of
    scope; this is a pragmatic surrogate that uses what we already
    compute).
    """
    from .rsm import fit_rsm, optimize_surface

    factor_names = matrix.factor_names
    runs: list[ExperimentRun] = []
    run_id = start_run_id
    if not valid_runs:
        return runs

    # Pick model order based on whether we have enough runs for quadratic.
    n = len(valid_runs)
    k = len(factor_names)
    n_quad_params = 1 + 2 * k + k * (k - 1) // 2
    model_type = "quadratic" if n >= n_quad_params + 1 else "linear"

    try:
        model = fit_rsm(valid_runs, responses, factor_names, cfg.factors,
                        model_type=model_type)
    except Exception as exc:
        # Fall back to refine if the fit fails outright, and say so.
        print(f"Note: model_guided could not fit a {model_type} model ({exc}); "
              "these runs come from the refine strategy instead.")
        return _refine_strategy(
            valid_runs, responses, cfg, matrix, batch_size, rng, start_run_id,
            direction=resp.optimize,
        )

    # 1) Model-predicted optimum
    opt_runs: list[ExperimentRun] = []
    try:
        opt = optimize_surface(model, factor_names, cfg.factors,
                               direction=resp.optimize,
                               constraints=list(cfg.constraints or []),
                               fixed_factors=cfg.fixed_factors)
        optimal_settings = opt.get("optimal_settings")
        # The same rule as `doe optimize`: a point is the model's optimum
        # only if optimize_surface accepted it.
        if opt.get("accepted") and optimal_settings:
            run_id += 1
            opt_runs.append(ExperimentRun(
                run_id=run_id, block_id=1,
                factor_values=dict(cast("dict[str, str]", optimal_settings)),
            ))
    except Exception:
        pass

    n_remaining = max(0, batch_size - len(opt_runs))

    # 2) Max-uncertainty candidates: sample many random points in coded space,
    # score each by predicted variance proxy = (x' (X'X)^-1 x), and pick the
    # ones with the largest values that are also distant from each other.
    try:
        X_existing = _coded_matrix(valid_runs, factor_names, cfg.factors,
                                   model_type=model_type)
        XtX_inv = _safe_pinv(X_existing.T @ X_existing)
    except Exception:
        XtX_inv = None

    if n_remaining and XtX_inv is not None:
        n_candidates = max(200, n_remaining * 50)
        candidate_coded = rng.uniform(-1.0, 1.0, size=(n_candidates, k))
        # Build candidate design rows in the same coded basis as X_existing.
        from .rsm import _is_indicator_coded
        factor_map = {f.name: f for f in cfg.factors}
        if any(_is_indicator_coded(factor_map[f]) for f in factor_names):
            # A factor with more than two levels has several columns: snap
            # each candidate to settings and expand it as the fit does.
            candidate_X = _coded_matrix(
                [_decoded_run(0, c, factor_names, cfg.factors) for c in candidate_coded],
                factor_names, cfg.factors, model_type=model_type)
        else:
            candidate_X = _build_candidate_X(candidate_coded, model_type, k)
        leverages = np.einsum("ij,jk,ik->i", candidate_X, XtX_inv, candidate_X)
        order = np.argsort(-leverages)
        chosen_idx: list[int] = []
        chosen_coded: list[np.ndarray] = []
        # Greedy: pick top-leverage points but enforce a minimum spacing
        # so we don't waste the batch on a single high-uncertainty cluster.
        for idx in order:
            cand = candidate_coded[idx]
            if all(np.linalg.norm(cand - other) > 0.4 for other in chosen_coded):
                chosen_idx.append(int(idx))
                chosen_coded.append(cand)
                if len(chosen_idx) >= n_remaining:
                    break
        # If spacing was too aggressive, top up with remaining best leverages.
        if len(chosen_idx) < n_remaining:
            for idx in order:
                if int(idx) in chosen_idx:
                    continue
                chosen_idx.append(int(idx))
                if len(chosen_idx) >= n_remaining:
                    break
        for idx in chosen_idx:
            run_id += 1
            opt_runs.append(_decoded_run(
                run_id=run_id,
                coded=candidate_coded[idx],
                factor_names=factor_names,
                factors=cfg.factors,
            ))

    # If we still don't have a full batch (e.g. on tiny designs), pad with
    # explore-style runs.
    if len(opt_runs) < batch_size:
        print(f"Note: model_guided found {len(opt_runs)} of {batch_size} run(s) "
              "from its model; the rest come from the explore strategy.")
    while len(opt_runs) < batch_size:
        max_id = max((r.run_id for r in opt_runs), default=start_run_id)
        opt_runs.extend(_explore_strategy(
            valid_runs, cfg, matrix, batch_size - len(opt_runs), rng, max_id,
        ))

    return opt_runs[:batch_size]


def _coded_matrix(
    runs: list[ExperimentRun],
    factor_names: list[str],
    factors: list[Factor],
    model_type: str,
) -> np.ndarray:
    """Build the same coded design matrix the RSM fitter uses (no intercept-stripping)."""
    from .rsm import _build_design_matrix
    X, _names = _build_design_matrix(runs, factor_names, factors, model_type=model_type)
    return X


def _build_candidate_X(
    candidate_coded: np.ndarray, model_type: str, k: int,
) -> np.ndarray:
    """Construct the design-row matrix for candidate coded points so we can
    apply the same X'X^-1 used to score leverage."""
    n = candidate_coded.shape[0]
    cols = [np.ones((n, 1))]
    cols.append(candidate_coded)
    if model_type == "quadratic":
        # Interaction columns
        for i in range(k):
            for j in range(i + 1, k):
                cols.append((candidate_coded[:, i] * candidate_coded[:, j]).reshape(-1, 1))
        # Squared columns
        for i in range(k):
            cols.append((candidate_coded[:, i] ** 2).reshape(-1, 1))
    return np.hstack(cols)


def _safe_pinv(M: np.ndarray) -> np.ndarray:
    return np.linalg.pinv(M)


def _decoded_run(
    run_id: int,
    coded: np.ndarray,
    factor_names: list[str],
    factors: list[Factor],
) -> ExperimentRun:
    from .rsm import _decode_categorical, _decode_factor_value, _format_factor_value
    factor_map = {f.name: f for f in factors}
    factor_values: dict[str, str] = {}
    for i, fname in enumerate(factor_names):
        f = factor_map[fname]
        cv = float(coded[i])
        if f.type in ("continuous", "ordinal"):
            try:
                factor_values[fname] = _format_factor_value(f, _decode_factor_value(cv, f))
                continue
            except ValueError:
                pass
        # Categorical: snap to nearest level
        factor_values[fname] = _decode_categorical(cv, f)
    return ExperimentRun(run_id=run_id, block_id=1, factor_values=factor_values)


def _refine_strategy(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    cfg: DOEConfig,
    matrix: DesignMatrix,
    batch_size: int,
    rng: np.random.Generator,
    start_run_id: int,
    direction: str = "maximize",
    feasible: Callable[[Mapping[str, str]], bool] | None = None,
) -> list[ExperimentRun]:
    """Generate new runs near the current best observed region.

    The best run is the one with the largest response when ``direction``
    is ``"maximize"`` (the default, as for a response that gives no
    ``optimize``) and the smallest when it is ``"minimize"``.

    With ``feasible`` (the config's constraints), the best run is the best
    of those that satisfy them (of all, if none does), and each new run is
    redrawn, up to ``_REDRAWS`` times, until it satisfies them; one that
    never does is returned anyway, for ``plan_next_batch`` to drop and
    replace.
    """
    pick = min if direction == "minimize" else max
    centres = valid_runs
    if feasible is not None:
        centres = [r for r in valid_runs if feasible(r.factor_values)] or valid_runs
    best_run = pick(centres, key=lambda r: responses[r.run_id])

    factor_names = matrix.factor_names
    runs = []
    run_id = start_run_id

    for _ in range(batch_size):
        run_id += 1
        for _draw in range(_REDRAWS):
            factor_values = _refine_draw(best_run, factor_names, cfg, rng)
            if feasible is None or feasible(factor_values):
                break
        runs.append(ExperimentRun(run_id=run_id, block_id=1, factor_values=factor_values))

    return runs


# How many times a sampling strategy redraws a run that breaks a constraint.
_REDRAWS = 50


def _refine_draw(
    best_run: ExperimentRun,
    factor_names: list[str],
    cfg: DOEConfig,
    rng: np.random.Generator,
) -> dict[str, str]:
    """One refine run: each numeric factor drawn within a quarter of its
    range of the best run's setting, each categorical kept at it."""
    from .rsm import _factor_range, _format_factor_value
    factor_values: dict[str, str] = {}
    for fname in factor_names:
        factor = next(f for f in cfg.factors if f.name == fname)
        best_val_str = best_run.factor_values[fname]

        if factor.type in ("continuous", "ordinal"):
            try:
                # The factor's whole range, lowest level to highest.
                low, high = _factor_range(factor)
                best_val = float(best_val_str)
                # Perturb within ±25% of original range, centered on best
                half_range = (high - low) * 0.25
                new_low = max(low, best_val - half_range)
                new_high = min(high, best_val + half_range)
                new_val = rng.uniform(new_low, new_high)
                factor_values[fname] = _format_factor_value(factor, new_val)
                continue
            except ValueError:
                pass

        # Categorical: keep best value
        factor_values[fname] = best_val_str
    return factor_values


def _explore_strategy(
    valid_runs: list[ExperimentRun],
    cfg: DOEConfig,
    matrix: DesignMatrix,
    batch_size: int,
    rng: np.random.Generator,
    start_run_id: int,
    feasible: Callable[[Mapping[str, str]], bool] | None = None,
) -> list[ExperimentRun]:
    """Generate space-filling runs that are distant from existing points.

    With ``feasible`` (the config's constraints), each run is the candidate
    farthest from the existing points among those that satisfy them; if no
    candidate does, the farthest is returned anyway, for
    ``plan_next_batch`` to drop and replace.

    A numeric factor is scaled to 0..1 over its whole range, lowest level
    to highest (``rsm._factor_range``), both for the runs it has and for
    the runs it proposes.
    """
    from .rsm import _factor_range, _format_factor_value
    factor_names = matrix.factor_names

    # Encode existing runs to numeric space for distance calculations
    existing_points = []
    for run in valid_runs:
        point = []
        for fname in factor_names:
            factor = next(f for f in cfg.factors if f.name == fname)
            try:
                low, high = _factor_range(factor)
                val = float(run.factor_values[fname])
                point.append((val - low) / (high - low) if high > low else 0.5)
            except ValueError:
                # Categorical: use index
                try:
                    idx = factor.levels.index(run.factor_values[fname])
                    point.append(idx / max(1, len(factor.levels) - 1))
                except ValueError:
                    point.append(0.5)
        existing_points.append(point)

    existing_arr = np.array(existing_points)

    def decode(candidate: np.ndarray) -> dict[str, str]:
        factor_values = {}
        for j, fname in enumerate(factor_names):
            factor = next(f for f in cfg.factors if f.name == fname)
            try:
                low, high = _factor_range(factor)
                val = low + candidate[j] * (high - low)
                factor_values[fname] = _format_factor_value(factor, val)
            except ValueError:
                idx = int(candidate[j] * len(factor.levels))
                idx = min(idx, len(factor.levels) - 1)
                factor_values[fname] = factor.levels[idx]
        return factor_values

    runs = []
    run_id = start_run_id
    n_candidates = max(100, batch_size * 20)

    for _ in range(batch_size):
        run_id += 1

        # Generate random candidates and pick the one farthest from existing
        candidates = rng.uniform(0, 1, size=(n_candidates, len(factor_names)))
        # Minimum distance to any existing point
        min_dists = np.min(
            np.sqrt(np.sum((candidates[:, np.newaxis, :] - existing_arr[np.newaxis, :, :]) ** 2, axis=2)),
            axis=1,
        )
        best_idx = int(np.argmax(min_dists))
        factor_values = decode(candidates[best_idx])
        if feasible is not None and not feasible(factor_values):
            for idx in np.argsort(-min_dists):
                values = decode(candidates[idx])
                if feasible(values):
                    best_idx, factor_values = int(idx), values
                    break
        best_candidate = candidates[best_idx]

        runs.append(ExperimentRun(run_id=run_id, block_id=1, factor_values=factor_values))
        # Add new point to existing for subsequent distance calculations
        existing_arr = np.vstack([existing_arr, best_candidate])

    return runs


# How far refine moves from the best blend for a mixture: up to this share
# of the way to a random blend, as the box version draws within a quarter of
# each factor's range.
_MIXTURE_REFINE_STEP = 0.25


def _mixture_batch(
    strategy: str,
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    resp: ResponseVar,
    cfg: DOEConfig,
    batch_size: int,
    rng: np.random.Generator,
    start_run_id: int,
    feasible: Callable[[Mapping[str, str]], bool] | None,
    seed: int | None,
) -> list[ExperimentRun]:
    """The next batch for a mixture design: every run a blend on the
    simplex (each component >= 0, the proportions adding to 1), written in
    the components' units as the design writes its runs (DOE-034 F18).

    - ``refine``: blends drawn up to ``_MIXTURE_REFINE_STEP`` of the way
      from the best observed blend towards a uniformly random blend;
    - ``explore``: of uniformly random blends, the one farthest from the
      blends run so far, one at a time;
    - ``balanced``: half of each;
    - ``model_guided``: the Scheffé model's optimum on the simplex
      (``doe optimize``'s), then the blends where its prediction variance is
      highest;
    - ``bayesian``: a Gaussian process over the proportions and expected
      improvement over random blends.

    Each strategy that cannot use its model says so and explores instead.
    """
    from .design import _mixture_settings
    from .mixture import proportions
    names = [f.name for f in cfg.factors]
    q = len(names)
    known = np.array([proportions([float(r.factor_values[n]) for n in names], cfg.factors)
                      for r in valid_runs])

    def run(run_id: int, shares: np.ndarray) -> ExperimentRun:
        return ExperimentRun(run_id=run_id, block_id=1,
                             factor_values=_mixture_settings(cfg, list(shares)))

    def explore(n: int, first_id: int) -> list[ExperimentRun]:
        out = []
        points = known
        for i in range(n):
            candidates = rng.dirichlet(np.ones(q), size=max(100, n * 20))
            dists = np.min(np.linalg.norm(
                candidates[:, None, :] - points[None, :, :], axis=2), axis=1)
            order = np.argsort(-dists)
            pick = int(order[0])
            if feasible is not None:
                pick = next((int(j) for j in order
                             if feasible(_mixture_settings(cfg, list(candidates[j])))),
                            pick)
            out.append(run(first_id + i + 1, candidates[pick]))
            points = np.vstack([points, candidates[pick]])
        return out

    def refine(n: int, first_id: int) -> list[ExperimentRun]:
        centres = list(range(len(valid_runs)))
        if feasible is not None:
            centres = [i for i in centres if feasible(valid_runs[i].factor_values)] or centres
        pick = min if resp.optimize == "minimize" else max
        best = known[pick(centres, key=lambda i: responses[valid_runs[i].run_id])]
        out = []
        for i in range(n):
            for _draw in range(_REDRAWS):
                step = rng.uniform(0.0, _MIXTURE_REFINE_STEP)
                shares = (1.0 - step) * best + step * rng.dirichlet(np.ones(q))
                if feasible is None or feasible(_mixture_settings(cfg, list(shares))):
                    break
            out.append(run(first_id + i + 1, shares))
        return out

    if strategy == "refine":
        return refine(batch_size, start_run_id)
    if strategy == "explore":
        return explore(batch_size, start_run_id)
    if strategy == "model_guided":
        return _mixture_model_guided(valid_runs, responses, resp, cfg, batch_size,
                                     rng, start_run_id, known, run, explore)
    if strategy == "bayesian":
        from .bo import fit_gp
        y = np.array([responses[r.run_id] for r in valid_runs], dtype=float)
        try:
            gp = fit_gp(known, y, seed=seed)
            chosen = _propose_ei_batch(
                gp, batch_size, lambda n, g: g.dirichlet(np.ones(q), size=n),
                direction=resp.optimize, seed=seed)
        except Exception as exc:
            print(f"Note: bayesian could not fit its Gaussian process ({exc}); "
                  "these runs come from the explore strategy instead.")
            return explore(batch_size, start_run_id)
        return [run(start_run_id + i + 1, shares) for i, shares in enumerate(chosen)]
    # balanced
    refine_n = max(1, batch_size // 2)
    runs = refine(refine_n, start_run_id)
    return runs + explore(max(1, batch_size - refine_n), start_run_id + len(runs))


def _mixture_model_guided(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    resp: ResponseVar,
    cfg: DOEConfig,
    batch_size: int,
    rng: np.random.Generator,
    start_run_id: int,
    known: np.ndarray,
    run: Callable[[int, np.ndarray], ExperimentRun],
    explore: Callable[[int, int], list[ExperimentRun]],
) -> list[ExperimentRun]:
    """``model_guided`` for a mixture: the Scheffé model's optimum on the
    simplex, then the random blends with the largest prediction variance
    ``x'(X'X)^-1 x`` under that model, at least 0.2 apart."""
    from .mixture import fit_scheffe, optimize_on_simplex, scheffe_form, scheffe_row
    names = [f.name for f in cfg.factors]
    model = fit_scheffe(valid_runs, responses, names, response_name=resp.name,
                        model_form=scheffe_form(len(names), len(valid_runs)))
    if model is None or model.not_estimable:
        print("Note: model_guided has no Scheffé model that estimates every term "
              "from these runs; these runs come from the explore strategy instead.")
        return explore(batch_size, start_run_id)
    opt = optimize_on_simplex(model, cfg.factors, resp.optimize)
    runs = [run(start_run_id + 1, np.array(opt.proportions))]
    X = np.array([scheffe_row(list(p), model.model_form) for p in known])
    inverse = np.linalg.pinv(X.T @ X)
    candidates = rng.dirichlet(np.ones(len(names)), size=max(200, batch_size * 50))
    rows = np.array([scheffe_row(list(c), model.model_form) for c in candidates])
    variance = np.einsum("ij,jk,ik->i", rows, inverse, rows)
    chosen = [np.array(opt.proportions)]
    for idx in np.argsort(-variance):
        if len(runs) >= batch_size:
            break
        if all(np.linalg.norm(candidates[idx] - c) > 0.2 for c in chosen):
            chosen.append(candidates[idx])
            runs.append(run(start_run_id + len(runs) + 1, candidates[idx]))
    if len(runs) < batch_size:
        runs += explore(batch_size - len(runs), start_run_id + len(runs))
    return runs[:batch_size]


def _state_filename(state_name: str | None) -> str:
    if not state_name:
        return "adaptive_state.json"
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in state_name)
    safe = safe.strip("_") or "state"
    return f"adaptive_state_{safe}.json"


def _load_state(
    results_dir: str, state_name: str | None = None,
) -> AdaptiveState | None:
    """Load adaptive state from ``adaptive_state[_<name>].json`` in *results_dir*."""
    path = os.path.join(results_dir, _state_filename(state_name))
    if not os.path.exists(path):
        return None
    with open(path) as f:
        data = json.load(f)
    return AdaptiveState(
        phase=data.get("phase", 0),
        total_runs=data.get("total_runs", 0),
        completed_phases=data.get("completed_phases", []),
        should_stop=data.get("should_stop", False),
        stop_reason=data.get("stop_reason", ""),
    )


def _save_state(
    state: AdaptiveState, results_dir: str, state_name: str | None = None,
) -> None:
    """Save adaptive state to ``adaptive_state[_<name>].json`` in *results_dir*."""
    os.makedirs(results_dir, exist_ok=True)
    path = os.path.join(results_dir, _state_filename(state_name))
    with open(path, "w") as f:
        json.dump(asdict(state), f, indent=2)
