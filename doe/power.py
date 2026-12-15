# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Statistical power calculations for DOE main effects.

Two ways to use this module:

* ``achieved_power(...)`` — *post-hoc*. Given the residual MS observed in
  the experiment, compute per-factor power for a chosen effect size and
  the minimum detectable effect at a chosen power target. This is what
  ``doe analyze`` calls automatically.

* The ``doe power`` CLI subcommand still supports the *prospective* case
  (user-supplied ``--sigma`` and ``--delta`` before running anything)
  and uses the same primitives.
"""

from __future__ import annotations


import math
from dataclasses import dataclass

from .models import AchievedPower, AchievedPowerEntry, DesignMatrix, ExperimentRun, Factor


def power_for_factor(
    n_runs: int,
    n_levels: int,
    df_error: int,
    delta: float,
    sigma: float,
    alpha: float = 0.05,
) -> float:
    """Power to detect an effect of size ``delta`` for a factor.

    ``delta`` is the difference between two level means. Uses the one-way
    ANOVA non-central F for a balanced design with ``r = n_runs // n_levels``
    runs per level: ``ncp = sum_i r * (mu_i - mu)**2 / sigma**2``.  For two
    levels that is ``r * delta**2 / (2 * sigma**2)``; with more levels the
    least favourable arrangement (two means ``delta`` apart, the rest at
    their midpoint) gives the same value, so the figure is the power
    guaranteed for any arrangement whose extreme means differ by ``delta``.
    Returns 1.0 when residual MS is zero (no error → guaranteed detection),
    and for a non-centrality too large for scipy to evaluate.
    """
    if sigma <= 0:
        return 1.0
    if df_error < 1 or n_levels < 2:
        return 0.0
    from scipy.stats import f as _f, ncf as _ncf
    df_factor = n_levels - 1
    f_crit = _f.ppf(1.0 - alpha, df_factor, df_error)
    r = max(1, n_runs // n_levels)
    ncp = r * (delta ** 2) / (2.0 * sigma ** 2)
    power = float(1.0 - _ncf.cdf(f_crit, df_factor, df_error, ncp))
    if math.isnan(power) and ncp > 1e6:
        # scipy's ncf.cdf gives NaN for a huge non-centrality (sigma tiny
        # but positive, a near-exact fit): there the power is 1 (DOE-034 F6).
        return 1.0
    return power


def mde_for_factor(
    n_runs: int,
    n_levels: int,
    df_error: int,
    sigma: float,
    target_power: float = 0.8,
    alpha: float = 0.05,
) -> float:
    """Minimum detectable effect to achieve ``target_power``.

    Returns 0.0 when residual MS is zero (no error → MDE collapses to 0).
    Uses bisection on ``delta`` so this stays light on dependencies.
    """
    if sigma <= 0:
        return 0.0
    if df_error < 1 or n_levels < 2:
        return float("inf")

    def _power(delta: float) -> float:
        return power_for_factor(n_runs, n_levels, df_error, delta, sigma, alpha)

    # Start from sigma's own scale: the MDE is proportional to sigma, so a
    # fixed floor (it was 1.0) left a tiny sigma's MDE unresolved.
    lo, hi = 0.0, 8.0 * sigma
    # Expand `hi` until power is at or above target (cap to avoid infinite loop).
    for _ in range(20):
        if _power(hi) >= target_power:
            break
        hi *= 2.0
    else:
        return float("inf")

    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if _power(mid) < target_power:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-6 * sigma:
            break
    return float(0.5 * (lo + hi))


def achieved_power(
    matrix: DesignMatrix,
    factors: list[Factor],
    residual_ms: float,
    df_error: int,
    delta: float | None = None,
    target_power: float = 0.8,
    alpha: float = 0.05,
    whole_plot: tuple[str, float, int] | None = None,
) -> AchievedPower | None:
    """Compute post-hoc power per factor and the minimum detectable effect.

    ``delta`` defaults to ``2 * sigma`` (where ``sigma = sqrt(residual_ms)``)
    so the report always has a "power at a generic 2σ effect" column.

    ``df_error`` is capped at the runs left after the main-effects model
    (``n_runs - 1 - sum(levels - 1)``, counting the levels the design
    runs) so no error df is ever invented.
    Returns ``None`` when that leaves no error degrees of freedom (a
    saturated design with no estimable error term).

    ``whole_plot`` is ``(factor name, MS, df)`` of a split-plot design's
    Whole-Plot Error.  That factor's power and MDE use it instead of the
    residual, as its ANOVA F test does.  The whole-plot means are the
    observations then (``n_plots`` of them, each with variance
    ``MS_wp / runs_per_plot``), which gives the same non-centrality as
    ``n_runs`` runs with variance ``MS_wp``.
    """
    n_runs = len(matrix.runs)
    df_error = min(int(df_error), main_effects_error_df(n_runs, factors, matrix.runs))
    factorial_runs = without_centre_runs(matrix.runs, factors)
    if df_error < 1:
        return None
    sigma = float(residual_ms) ** 0.5
    chosen_delta = float(delta) if delta is not None else 2.0 * sigma

    entries: list[AchievedPowerEntry] = []
    for f in factors:
        # The levels the design runs, not the config's list: a surface
        # design runs three or five levels of a factor given two (DOE-029).
        # Centre runs add to the error and the curvature check, not to a
        # factor's levels, so they are left out.
        counts = level_counts(factorial_runs, f)
        n_levels = len(counts)
        if n_levels < 2:
            continue
        # The smallest level's runs: more runs at any level can only raise
        # the non-centrality, so the power stays a guaranteed figure.
        per_level = min(counts) * n_levels
        if whole_plot is not None and f.name == whole_plot[0]:
            wp_ms, wp_df = float(whole_plot[1]), int(whole_plot[2])
            wp_sigma = wp_ms ** 0.5
            if wp_df < 1:
                # No whole-plot replication: the factor has no F test, so
                # it has no power (an MS of 0 here is not a zero error).
                wp_power, wp_mde = 0.0, float("inf")
            else:
                wp_power = power_for_factor(
                    per_level, n_levels, wp_df, chosen_delta, wp_sigma, alpha)
                wp_mde = mde_for_factor(
                    per_level, n_levels, wp_df, wp_sigma, target_power, alpha)
            entries.append(AchievedPowerEntry(
                factor_name=f.name,
                n_levels=n_levels,
                power_at_delta=wp_power,
                mde_at_target=wp_mde,
                error_term="Whole-Plot Error",
                error_ms=wp_ms,
                error_df=wp_df,
            ))
            continue
        p = power_for_factor(per_level, n_levels, df_error, chosen_delta, sigma, alpha)
        mde = mde_for_factor(per_level, n_levels, df_error, sigma, target_power, alpha)
        entries.append(AchievedPowerEntry(
            factor_name=f.name,
            n_levels=n_levels,
            power_at_delta=p,
            mde_at_target=mde,
        ))

    return AchievedPower(
        n_runs=n_runs,
        df_error=df_error,
        residual_ms=float(residual_ms),
        sigma=sigma,
        alpha=alpha,
        delta=chosen_delta,
        target_power=target_power,
        per_factor=entries,
    )


def _centre_values(factors: list[Factor]) -> dict[str, float]:
    """The centre value of each numeric factor whose centre is not a level.

    A numeric factor (continuous or ordinal, with number levels) is centred
    where ``doe generate --replicate-center`` and ``doe augment`` put it: the
    midpoint of its range, written as the factor writes its levels. A factor
    whose midpoint is one of its own levels (the 2 of 1, 2, 3) is left out:
    there the all-middle run is a point of the factorial, not a centre run.
    """
    from .design import _centre_setting
    centres: dict[str, float] = {}
    for f in factors:
        if f.type not in ("continuous", "ordinal") or len(f.levels) < 2:
            continue
        try:
            levels = [float(v) for v in f.levels]
            centre = float(_centre_setting(f))
        except ValueError:
            continue
        if not any(abs(centre - v) <= 1e-9 * max(1.0, abs(v)) for v in levels):
            centres[f.name] = centre
    return centres


def without_centre_runs(runs: list[ExperimentRun], factors: list[Factor]) -> list[ExperimentRun]:
    """*runs* less the centre runs: those with every numeric factor at its centre.

    A centre run tells nothing about a factor's main effect: it adds to the
    error estimate and the curvature check. A level that other runs also
    set (a Box-Behnken factor's middle) still counts, from those runs.
    """
    centres = _centre_values(factors)
    if not centres:
        return list(runs)

    def at_centre(run: ExperimentRun) -> bool:
        for name, centre in centres.items():
            try:
                value = float(run.factor_values[name])
            except (KeyError, ValueError):
                return False
            if abs(value - centre) > 1e-9 * max(1.0, abs(centre)):
                return False
        return True

    return [r for r in runs if not at_centre(r)]


def level_counts(runs: list[ExperimentRun], factor: Factor) -> list[int]:
    """How many of *runs* are at each level of *factor* that they run.

    The config's levels when no run sets the factor (a design not built
    from this config's factors). Pass the runs through
    :func:`without_centre_runs` first to leave the centre runs out.
    """
    counts: dict[str, int] = {}
    for run in runs:
        if factor.name in run.factor_values:
            value = str(run.factor_values[factor.name])
            counts[value] = counts.get(value, 0) + 1
    if not counts:
        return [max(1, len(runs) // max(1, len(factor.levels)))] * len(factor.levels)
    return list(counts.values())


def main_effects_error_df(n_runs: int, factors: list[Factor],
                          runs: list[ExperimentRun] | None = None) -> int:
    """Error df left after the intercept and every factor's main effect.

    Each factor's main effect has one df per level beyond the first: the
    levels *runs* (the design) sets outside its centre runs, else the
    config's.
    """
    factorial = without_centre_runs(runs, factors) if runs is not None else None

    def n_levels(f: Factor) -> int:
        return len(level_counts(factorial, f)) if factorial is not None else len(f.levels)

    return n_runs - 1 - sum(max(0, n_levels(f) - 1) for f in factors)


@dataclass
class SigmaEstimate:
    """An error standard deviation estimated from results, and where from."""
    sigma: float
    df: int
    source: str     # "pure error" or "main-effects residual"


def estimate_sigma(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
) -> SigmaEstimate | None:
    """Estimate sigma from observed responses.

    Uses pure error (the pooled spread of runs at identical settings, and
    in the same block when there is more than one) when the design has
    replicates.  Otherwise uses the residual of the full main-effects model,
    each factor coded with one indicator per level beyond the first (plus
    block indicators), so curvature in a three-level factor is not mistaken
    for noise.  Returns ``None`` when neither leaves any degrees of freedom.
    """
    import numpy as np

    valid = [r for r in runs if r.run_id in responses]
    multi_block = len({r.block_id for r in valid}) > 1
    groups: dict[tuple[object, ...], list[float]] = {}
    for run in valid:
        key: tuple[object, ...] = tuple(run.factor_values[f] for f in factor_names)
        if multi_block:
            key = (run.block_id,) + key
        groups.setdefault(key, []).append(responses[run.run_id])

    df_pe = sum(len(v) - 1 for v in groups.values())
    if df_pe > 0:
        ss_pe = sum(float(np.sum((np.array(v) - np.mean(v)) ** 2)) for v in groups.values())
        return SigmaEstimate(sigma=float((ss_pe / df_pe) ** 0.5), df=df_pe, source="pure error")

    columns: list[list[float]] = [[1.0] * len(valid)]
    codings: list[list[object]] = [[r.factor_values[f] for r in valid] for f in factor_names]
    if multi_block:
        codings.append([r.block_id for r in valid])
    for values in codings:
        for level in sorted(set(values), key=str)[1:]:
            columns.append([1.0 if v == level else 0.0 for v in values])
    x = np.array(columns).T
    y = np.array([responses[r.run_id] for r in valid])
    df_res = len(valid) - int(np.linalg.matrix_rank(x))
    if df_res < 1:
        return None
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    sse = float(np.sum((y - x @ beta) ** 2))
    return SigmaEstimate(sigma=float((sse / df_res) ** 0.5), df=df_res,
                         source="main-effects residual")
