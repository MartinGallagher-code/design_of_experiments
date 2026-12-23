# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
from __future__ import annotations

import csv
import json
import math
import os
from itertools import combinations
from typing import TYPE_CHECKING, cast
from collections.abc import Iterable

import numpy as np

if TYPE_CHECKING:
    from .rsm import ModelDiagnostics

from .mixture import is_mixture_operation, scheffe_form
from .rsm import is_exact_fit
from .models import (
    AnalysisReport, AnovaRow, AnovaTable,
    CrossValidation, DesignMatrix, DOEConfig,
    EffectResult, ExperimentRun, Factor, InteractionEffect, KneePointResult,
    LenthAnalysis, LenthEffect, ModelAdequacy, OrdinalTrendResult, ResponseAnalysis, StationaryPoint,
)


def _numeric_sort_key(x: str) -> tuple[int, float | str]:
    """Sort key that orders numeric strings numerically, falling back to lexicographic."""
    try:
        return (0, float(x))
    except (ValueError, TypeError):
        return (1, x)


def _level_order(levels: Iterable[str], factor: Factor | None = None) -> list[str]:
    """The observed *levels* of a factor, lowest first.

    Numbers go in numeric order. Text levels of a categorical or ordinal
    factor go in the order the config lists them (``Factor.levels``): an
    ordinal factor's levels are ordered steps, and a two-level effect is
    "the second level minus the first", so levels written ``low, high``
    give mean(high) - mean(low) (DOE-034 F2/F53). Without the factor, or
    for a level the config does not list, the order is ``_numeric_sort_key``'s
    (alphabetical for text), as before.
    """
    observed = sorted(set(levels), key=_numeric_sort_key)
    if factor is None or factor.type == "continuous":
        return observed
    if all(_numeric_sort_key(v)[0] == 0 for v in observed):
        return observed
    declared = [lv for lv in dict.fromkeys(factor.levels) if lv in observed]
    return declared + [lv for lv in observed if lv not in declared]


def _factor_lookup(factors: list[Factor] | None) -> dict[str, Factor]:
    return {f.name: f for f in factors or []}


def _coerce_response_value(
    data: dict[str, object], resp_name: str, run_id: int, results_dir: str,
) -> float | None:
    """Return a float response value, or None if missing/blank.

    Raises ValueError with a clear pointer to the offending file when the
    stored value is present but cannot be parsed as a number.
    """
    if resp_name not in data:
        return None
    raw = data[resp_name]
    if raw is None:
        return None
    if isinstance(raw, str) and raw.strip() == "":
        return None
    try:
        value = float(cast("str | float", raw))
    except (TypeError, ValueError):
        value = math.nan
    if not math.isfinite(value):
        # NaN / inf would turn every effect and SS into nan (DOE-034 F48).
        path = os.path.join(results_dir, f"run_{run_id}.json")
        raise ValueError(
            f"Invalid value for response '{resp_name}' in '{path}': {raw!r}. "
            f"Expected a finite number. Edit the file or re-record the run."
        ) from None
    return value


def analyze(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    results_dir: str | None = None,
    no_plots: bool = False,
    pareto_threshold: float = 80,
    partial: bool = False,
    detect_knee: bool = False,
    filter_factors: list[str] | None = None,
    exclude_run_ids: list[int] | None = None,
    fit_rsm: bool = True,
    cv_folds: int | None = None,
) -> AnalysisReport:
    results_dir = results_dir or cfg.out_directory or "results"
    processed_dir = cfg.processed_directory or results_dir

    all_data = _load_all_results(matrix.runs, results_dir, partial=partial)
    # The cross-validation folds are drawn with the seed the design was
    # generated with (`doe generate --seed`), else rsm.CV_DEFAULT_SEED: the
    # same results always give the same CV figures.
    design_seed = matrix.metadata.get("seed")
    cv_seed = design_seed if isinstance(design_seed, int) else None

    # Apply run-id exclusion filter (used to drop outliers without editing
    # the on-disk result files). Exclusions apply to every response and
    # every analysis path that iterates matrix.runs below.
    excluded = set(exclude_run_ids or [])
    if excluded:
        unknown = excluded - {r.run_id for r in matrix.runs}
        if unknown:
            raise ValueError(
                f"Unknown run id(s) in exclude_run_ids: {sorted(unknown)}. "
                f"Available run ids: {sorted(r.run_id for r in matrix.runs)}"
            )
        # Build a filtered matrix; keep the original metadata for context.
        from .models import DesignMatrix as _DesignMatrix
        kept = [r for r in matrix.runs if r.run_id not in excluded]
        if not kept:
            raise ValueError(
                "exclude_run_ids removed every run; nothing left to analyse."
            )
        matrix = _DesignMatrix(
            runs=kept,
            factor_names=matrix.factor_names,
            operation=matrix.operation,
            metadata={**matrix.metadata, "excluded_run_ids": sorted(excluded)},
        )

    # Apply factor filter
    factor_names = matrix.factor_names
    if filter_factors:
        unknown_factors = [f for f in filter_factors if f not in factor_names]
        if unknown_factors:
            raise ValueError(
                f"Unknown factor(s): {', '.join(unknown_factors)}. "
                f"Available factors: {', '.join(factor_names)}"
            )
        factor_names = [f for f in factor_names if f in filter_factors]

    results_by_response: dict[str, ResponseAnalysis] = {}
    pareto_chart_paths: dict[str, str] = {}
    effects_plot_paths: dict[str, str] = {}
    normal_plot_paths: dict[str, str] = {}
    half_normal_plot_paths: dict[str, str] = {}
    diagnostics_plot_paths: dict[str, str] = {}
    knee_point_results: dict[str, list[KneePointResult]] = {}
    knee_point_plot_paths: dict[str, str] = {}
    ordinal_trend_plot_paths: dict[str, str] = {}

    for resp in cfg.responses:
        responses: dict[int, float] = {}
        missing_keys: list[int] = []

        for run in matrix.runs:
            data = all_data.get(run.run_id, {})
            value = _coerce_response_value(data, resp.name, run.run_id, results_dir)
            if value is None:
                missing_keys.append(run.run_id)
            else:
                responses[run.run_id] = value

        if missing_keys:
            print(
                f"Warning: response '{resp.name}' missing in result files for "
                f"run IDs: {missing_keys}. Those runs will be excluded."
            )

        if not responses:
            print(f"Warning: no data found for response '{resp.name}', skipping.")
            continue

        valid_runs = [r for r in matrix.runs if r.run_id in responses]
        effects = _compute_main_effects(valid_runs, responses, factor_names, cfg.factors)
        interactions = _compute_interaction_effects(valid_runs, responses, factor_names, cfg.factors)
        summary_stats = _compute_summary_stats(valid_runs, responses, factor_names, cfg.factors)

        # ANOVA table — split-plot designs need a two-error path. None for a
        # mixture: its components add to 1, so they are not separate factors
        # with effects to test; the Scheffé fit below tests its terms instead.
        mixture = is_mixture_operation(cfg.operation)
        anova_table = None
        if len(valid_runs) > len(factor_names) and not mixture:
            try:
                if cfg.operation == "split_plot":
                    anova_table = _compute_split_plot_anova(
                        valid_runs, responses, factor_names, cfg.factors,
                    )
                else:
                    anova_table = _compute_anova(
                        valid_runs, responses, factor_names, cfg.factors,
                    )
            except Exception:
                pass  # graceful fallback if ANOVA fails

        if anova_table:
            _effect_errors_from_anova(effects, summary_stats, anova_table)

        # Ordinal trend analysis
        ms_error = 0.0
        df_error = 0
        if anova_table and anova_table.error_row:
            ms_error = anova_table.error_row.ms
            df_error = anova_table.error_row.df
        ordinal_trends = _compute_ordinal_trends(
            valid_runs, responses, cfg.factors, factor_names,
            resp.name, ms_error, df_error,
            whole_plot=_whole_plot_error(anova_table, cfg.factors) if anova_table else None,
        )

        # Knee-point detection
        if detect_knee:
            knee_results = _detect_knee_points(
                valid_runs, responses, cfg.factors, factor_names, resp.name,
                plot_dir=None if no_plots else processed_dir,
                plot_paths=knee_point_plot_paths,
                response_unit=resp.unit,
            )
            if knee_results:
                knee_point_results[resp.name] = knee_results

        # Model adequacy + stationary-point characterization. Quadratic where
        # the design supports it, linear otherwise.  Skipped when the caller
        # passed fit_rsm=False (e.g. on big designs where the quadratic refit
        # dominates analyze() runtime).
        if fit_rsm:
            model_adequacy, stationary_point = _compute_model_adequacy_and_stationary(
                valid_runs, responses, factor_names, cfg.factors,
            )
            cross_validation = _compute_cross_validation_safe(
                valid_runs, responses, factor_names, cfg.factors,
                model_adequacy.model_type if model_adequacy else "linear",
                k_folds=cv_folds, seed=cv_seed,
            )
            if mixture:
                # The unconstrained surface's stationary point ignores the
                # components' sum, so it is no point of the mixture.
                stationary_point = None
        else:
            model_adequacy, stationary_point = None, None
            cross_validation = None

        # Mixture-design Scheffé canonical fit (when the operation is mixture-style).
        scheffe = None
        try:
            from .mixture import fit_scheffe
            if mixture:
                # Quadratic when the design supports it, else linear.
                form = scheffe_form(len(factor_names), len(valid_runs))
                scheffe = fit_scheffe(
                    valid_runs, responses, factor_names,
                    response_name=resp.name, model_form=form,
                )
        except Exception:
            scheffe = None

        # Achieved-power retrospective from the actual residual MS.
        achieved_power_result = None
        # Lenth's pseudo standard error is not a residual MS with real error
        # df, so no power is reported from it.
        if (anova_table and anova_table.error_row and anova_table.error_row.df > 0
                and anova_table.error_method != "lenth"):
            try:
                from .power import achieved_power as _achieved_power
                # The runs analysed, not the design's: with --partial (or a
                # response missing in some runs) the others have no
                # observation to count (DOE-034 F3).
                achieved_power_result = _achieved_power(
                    matrix=DesignMatrix(
                        runs=valid_runs, factor_names=matrix.factor_names,
                        operation=matrix.operation, metadata=matrix.metadata,
                    ),
                    factors=cfg.factors,
                    residual_ms=anova_table.error_row.ms,
                    df_error=anova_table.error_row.df,
                    whole_plot=_whole_plot_error(anova_table, cfg.factors),
                )
            except Exception:
                achieved_power_result = None

        # Taguchi signal-to-noise ratios: on a taguchi design by default, on
        # any design whose response sets sn_ratio.
        from .taguchi import compute_signal_to_noise, sn_type_for
        sn_type = sn_type_for(resp, cfg.operation)
        signal_to_noise = (compute_signal_to_noise(
            valid_runs, responses, factor_names, cfg.factors, sn_type)
            if sn_type else None)

        results_by_response[resp.name] = ResponseAnalysis(
            response_name=resp.name,
            effects=effects,
            summary_stats=summary_stats,
            interactions=interactions,
            anova_table=anova_table,
            ordinal_trends=ordinal_trends,
            model_adequacy=model_adequacy,
            stationary_point=stationary_point,
            achieved_power=achieved_power_result,
            cross_validation=cross_validation,
            scheffe_model=scheffe,
            signal_to_noise=signal_to_noise,
        )

        if not no_plots:
            try:
                import matplotlib
                matplotlib.use("Agg")
                os.makedirs(processed_dir, exist_ok=True)

                safe = resp.name.replace("/", "_").replace(" ", "_")
                unit_label = f" ({resp.unit})" if resp.unit else ""
                ylabel = f"Mean {resp.name}{unit_label}"
                title = f"Pareto Chart — {resp.name}{unit_label}"

                pareto_path = os.path.join(processed_dir, f"pareto_{safe}.png")
                plot_pareto(effects, pareto_path, title=title, threshold=pareto_threshold)
                pareto_chart_paths[resp.name] = pareto_path

                effects_path = os.path.join(processed_dir, f"main_effects_{safe}.png")
                plot_main_effects(valid_runs, responses, factor_names, effects_path, ylabel=ylabel,
                                  factors=cfg.factors)
                effects_plot_paths[resp.name] = effects_path

                # Normal/half-normal probability plots of effects
                try:
                    from scipy.stats import norm as _norm_check  # noqa: F401
                    normal_path = os.path.join(processed_dir, f"normal_effects_{safe}.png")
                    plot_normal_effects(effects, normal_path,
                                       title=f"Normal Probability Plot — {resp.name}{unit_label}")
                    normal_plot_paths[resp.name] = normal_path

                    half_normal_path = os.path.join(processed_dir, f"half_normal_effects_{safe}.png")
                    plot_half_normal_effects(effects, half_normal_path,
                                           title=f"Half-Normal Plot — {resp.name}{unit_label}")
                    half_normal_plot_paths[resp.name] = half_normal_path
                except ImportError:
                    pass  # scipy not available

                # RSM surface plots for designs with continuous factors. Not
                # for a mixture: a surface over two components' box, the
                # others held, is almost nowhere a mixture.
                rsm_paths = [] if mixture else plot_rsm_surface(
                    valid_runs, responses, cfg.factors, factor_names,
                    resp.name, processed_dir, response_unit=resp.unit,
                )
                for p in rsm_paths:
                    print(f"  RSM surface: {os.path.basename(p)}")

                # Model diagnostic plots (fit RSM and plot residuals), of
                # the model Model Adequacy reports: quadratic where the
                # design supports it, linear otherwise.
                try:
                    from .rsm import fit_rsm as _fit_rsm
                    valid_runs_for_rsm = [r for r in matrix.runs if r.run_id in responses]
                    diag_type = model_adequacy.model_type if model_adequacy else "linear"
                    diag_model = _fit_rsm(valid_runs_for_rsm, responses, factor_names, cfg.factors,
                                          model_type=diag_type)
                    if diag_model.diagnostics and len(diag_model.diagnostics.residuals) >= 3:
                        diag_path = os.path.join(processed_dir, f"diagnostics_{safe}.png")
                        plot_diagnostics(diag_model.diagnostics, diag_path,
                                        title=f"Model Diagnostics ({diag_type}) — {resp.name}{unit_label}")
                        diagnostics_plot_paths[resp.name] = diag_path
                except Exception:
                    pass

            except ImportError:
                print("Warning: matplotlib not available; skipping plots.")

    # Alias / confounding structure for screening designs
    alias_structure = None
    try:
        from .aliasing import compute_alias_structure
        alias_structure = compute_alias_structure(matrix, factor_names=factor_names)
    except Exception:
        pass

    return AnalysisReport(
        results_by_response=results_by_response,
        pareto_chart_paths=pareto_chart_paths,
        effects_plot_paths=effects_plot_paths,
        normal_plot_paths=normal_plot_paths,
        half_normal_plot_paths=half_normal_plot_paths,
        diagnostics_plot_paths=diagnostics_plot_paths,
        knee_point_results=knee_point_results,
        knee_point_plot_paths=knee_point_plot_paths,
        ordinal_trend_plot_paths=ordinal_trend_plot_paths,
        alias_structure=alias_structure,
    )


def _load_result_file(path: str, run_id: int) -> dict[str, object]:
    """The responses in result file *path*: a JSON object, or an error that
    names the file."""
    try:
        with open(path) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"expected a JSON object of responses, not {data!r:.40}")
    except ValueError as e:  # not JSON, not UTF-8, or not an object
        raise ValueError(
            f"Corrupt result file '{path}': {e}. "
            f"Delete or fix this file and re-run the experiment for run {run_id}."
        ) from None
    return data


def _response_values(
    runs: list[ExperimentRun], all_data: dict[int, dict[str, object]],
    resp_name: str, results_dir: str,
) -> dict[int, float]:
    """The response's value for each run that has one; ``null`` and blanks
    are missing, and anything else that is not a finite number is an error
    (``_coerce_response_value``)."""
    values: dict[int, float] = {}
    for run in runs:
        value = _coerce_response_value(
            all_data.get(run.run_id, {}), resp_name, run.run_id, results_dir)
        if value is not None:
            values[run.run_id] = value
    return values


def _load_all_results(runs: list[ExperimentRun], results_dir: str, partial: bool = False) -> dict[int, dict[str, object]]:
    """Load all run_{N}.json files.

    When *partial* is False (default), raises FileNotFoundError if any file
    is missing.  When *partial* is True, missing files are skipped with a
    warning and only existing results are returned.  An error is still raised
    if **no** result files exist at all.
    """
    result_data: dict[int, dict[str, object]] = {}
    missing: list[int] = []

    for run in runs:
        path = os.path.join(results_dir, f"run_{run.run_id}.json")
        if not os.path.exists(path):
            missing.append(run.run_id)
            continue
        result_data[run.run_id] = _load_result_file(path, run.run_id)

    if missing and partial:
        n_completed = len(result_data)
        n_total = len(runs)
        missing_str = ", ".join(str(m) for m in missing)
        print(
            f"Partial mode: analyzing {n_completed}/{n_total} completed runs "
            f"(missing: {missing_str})"
        )
        if n_completed == 0:
            raise FileNotFoundError(
                f"No result files found in: {results_dir}. "
                f"Cannot perform partial analysis with zero results."
            )
    elif missing:
        raise FileNotFoundError(
            f"Missing result files for run IDs: {missing}. "
            f"Expected in: {results_dir}"
        )
    return result_data


def _compute_model_adequacy_and_stationary(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
) -> tuple[ModelAdequacy | None, StationaryPoint | None]:
    """Fit an RSM (quadratic where supported, linear otherwise) and compute
    model-adequacy diagnostics and stationary-point characterization.

    Returns ``(ModelAdequacy | None, StationaryPoint | None)``. Failures
    are swallowed so analyze() always returns the rest of the report.
    """
    try:
        from .rsm import (
            fit_rsm, compute_model_adequacy, characterize_stationary_point,
        )
    except Exception:
        return None, None

    n = len(runs)
    k = len(factor_names)
    # Quadratic model has 1 + k + k*(k-1)/2 + k parameters.
    n_quad_params = 1 + 2 * k + k * (k - 1) // 2
    model_type = "quadratic" if n >= n_quad_params + 1 else "linear"

    try:
        model = fit_rsm(runs, responses, factor_names, factors, model_type=model_type)
    except Exception:
        return None, None

    run_order = [r.run_id for r in runs]
    try:
        adequacy = compute_model_adequacy(model, run_ids_in_order=run_order)
    except Exception:
        adequacy = None

    stationary = None
    if model_type == "quadratic":
        try:
            stationary = characterize_stationary_point(
                model, factor_names, factors,
            )
        except Exception:
            stationary = None

    return adequacy, stationary


def _compute_cross_validation_safe(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
    model_type: str,
    k_folds: int | None,
    seed: int | None = None,
) -> CrossValidation | None:
    """Wrapper that swallows failures so analyze() always returns the rest."""
    try:
        from .rsm import compute_cross_validation
        return compute_cross_validation(
            runs=runs, responses=responses,
            factor_names=factor_names, factors=factors,
            model_type=model_type, k_folds=k_folds, seed=seed,
        )
    except Exception:
        return None


def _compute_main_effects(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor] | None = None,
) -> list[EffectResult]:
    # Try to import scipy for confidence intervals
    try:
        from scipy.stats import t as t_dist
        _has_scipy = True
    except ImportError:
        _has_scipy = False

    by_name = _factor_lookup(factors)
    effects = []
    for factor_name in factor_names:
        level_responses: dict[str, list[float]] = {}
        for run in runs:
            level = run.factor_values[factor_name]
            level_responses.setdefault(level, []).append(responses[run.run_id])

        levels = _level_order(level_responses, by_name.get(factor_name))
        if len(levels) == 2:
            low_mean = sum(level_responses[levels[0]]) / len(level_responses[levels[0]])
            high_mean = sum(level_responses[levels[1]]) / len(level_responses[levels[1]])
            effect = high_mean - low_mean
        else:
            all_means = [sum(vals) / len(vals) for vals in level_responses.values()]
            effect = max(all_means) - min(all_means)

        # Standard error of the effect, and its 95% confidence interval, for
        # 2-level factors: the effect is a difference of two means, so its
        # SE is the pooled within-level SD times sqrt(1/n_low + 1/n_high).
        # A factor with 3+ levels reports a range of means, which has no
        # standard error, so it gets None (shown as a dash).
        std_error: float | None = None
        ci_low = 0.0
        ci_high = 0.0
        if len(levels) == 2:
            n_low = len(level_responses[levels[0]])
            n_high = len(level_responses[levels[1]])
            var_low = sum((v - low_mean) ** 2 for v in level_responses[levels[0]]) / max(n_low - 1, 1)
            var_high = sum((v - high_mean) ** 2 for v in level_responses[levels[1]]) / max(n_high - 1, 1)
            df = n_low + n_high - 2
            if df > 0:
                pooled_var = ((n_low - 1) * var_low + (n_high - 1) * var_high) / df
                pooled_se = math.sqrt(pooled_var)
                std_error = pooled_se * math.sqrt(1.0 / n_low + 1.0 / n_high)
                if _has_scipy:
                    t_crit = t_dist.ppf(0.975, df)
                    ci_low = effect - t_crit * std_error
                    ci_high = effect + t_crit * std_error

        effects.append(EffectResult(
            factor_name=factor_name,
            main_effect=effect,
            std_error=std_error,
            pct_contribution=0.0,
            ci_low=ci_low,
            ci_high=ci_high,
        ))

    total_abs = sum(abs(e.main_effect) for e in effects) or 1.0
    for e in effects:
        e.pct_contribution = abs(e.main_effect) / total_abs * 100

    return sorted(effects, key=lambda e: abs(e.main_effect), reverse=True)


def _compute_interaction_effects(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor] | None = None,
) -> list[InteractionEffect]:
    """Compute two-factor interaction effects for all pairs of 2-level factors."""
    from itertools import combinations

    # Identify which factors have exactly 2 levels
    factor_levels: dict[str, set[str]] = {}
    for run in runs:
        for fname in factor_names:
            factor_levels.setdefault(fname, set()).add(run.factor_values[fname])

    two_level_factors = [f for f in factor_names if len(factor_levels[f]) == 2]
    by_name = _factor_lookup(factors)

    interactions: list[InteractionEffect] = []
    for fa, fb in combinations(two_level_factors, 2):
        levels_a = _level_order(factor_levels[fa], by_name.get(fa))
        levels_b = _level_order(factor_levels[fb], by_name.get(fb))

        # Both high or both low (concordant) vs one high one low (discordant)
        concordant: list[float] = []
        discordant: list[float] = []
        for run in runs:
            val_a = run.factor_values[fa]
            val_b = run.factor_values[fb]
            y = responses[run.run_id]
            # "low" = levels[0], "high" = levels[1]
            a_is_high = (val_a == levels_a[1])
            b_is_high = (val_b == levels_b[1])
            if a_is_high == b_is_high:
                concordant.append(y)
            else:
                discordant.append(y)

        if concordant and discordant:
            effect = (sum(concordant) / len(concordant)) - (sum(discordant) / len(discordant))
        else:
            effect = 0.0

        interactions.append(InteractionEffect(
            factor_a=fa,
            factor_b=fb,
            interaction_effect=effect,
            pct_contribution=0.0,
        ))

    total_abs = sum(abs(ix.interaction_effect) for ix in interactions) or 1.0
    for ix in interactions:
        ix.pct_contribution = abs(ix.interaction_effect) / total_abs * 100

    return sorted(interactions, key=lambda ix: abs(ix.interaction_effect), reverse=True)


def _whole_plot_error(
    anova: AnovaTable, factors: list[Factor],
) -> tuple[str, float, int] | None:
    """``(whole-plot factor, MS, df)`` of a split-plot ANOVA's Whole-Plot
    Error, or ``None`` for any other ANOVA."""
    if anova.error_method != "split_plot":
        return None
    htc = next(f.name for f in factors if f.role == "whole_plot")
    wp = next(r for r in anova.rows if r.source == "Whole-Plot Error")
    return htc, wp.ms, wp.df


def _effect_errors_from_anova(
    effects: list[EffectResult],
    summary_stats: dict[str, dict[str, dict[str, float | int]]],
    anova: AnovaTable,
) -> None:
    """Base each two-level effect's Std Error and 95% CI on the ANOVA's error.

    The effect is a difference of two level means, so its standard error is
    ``sigma * sqrt(1/n_low + 1/n_high)``.  sigma comes from the ANOVA's error
    mean square (pooled residual or pure error) on its df; in a saturated
    design, from Lenth's PSE (which estimates ``2 * sigma / sqrt(n)``) on
    ``m / 3`` df.  With neither, the within-level estimate from
    ``_compute_main_effects`` stays.

    A split-plot ANOVA has two error strata (Montgomery, *Design and
    Analysis of Experiments*, split-plot chapter): the whole-plot factor's
    effect is a contrast between whole plots, so its sigma is the
    Whole-Plot Error's on that row's df; every other factor's effect is a
    contrast within whole plots, so its sigma is the Subplot Error's
    (DOE-034 F0).  A stratum with no error df keeps the within-level
    estimate.
    """
    df: float
    default: tuple[float, float] | None = None
    by_factor: dict[str, tuple[float, float]] = {}
    if anova.error_row and anova.error_row.df > 0 and anova.error_row.ms > 0:
        default = (math.sqrt(anova.error_row.ms), anova.error_row.df)
    elif (anova.error_method != "split_plot" and anova.lenth
          and anova.lenth.pse > 0 and anova.total_row):
        default = (anova.lenth.pse * math.sqrt(anova.total_row.df + 1) / 2.0,
                   anova.lenth.df)
    if anova.error_method == "split_plot":
        suffix = " (whole-plot)"
        htc = next((r.source[:-len(suffix)] for r in anova.rows
                    if r.source.endswith(suffix)), None)
        wp = next((r for r in anova.rows if r.source == "Whole-Plot Error"), None)
        if htc is not None:
            if wp is not None and wp.df > 0 and wp.ms > 0:
                by_factor[htc] = (math.sqrt(wp.ms), wp.df)
            else:
                by_factor[htc] = (0.0, 0.0)  # no whole-plot error: keep as is
    try:
        from scipy.stats import t as t_dist
    except ImportError:
        t_dist = None
    for e in effects:
        levels = summary_stats.get(e.factor_name, {})
        if len(levels) != 2:
            continue
        stratum = by_factor.get(e.factor_name, default)
        if stratum is None or stratum[1] <= 0:
            continue
        sigma, df = stratum
        n_low, n_high = (int(v["n"]) for v in levels.values())
        e.std_error = sigma * math.sqrt(1.0 / n_low + 1.0 / n_high)
        if t_dist is not None:
            t_crit = float(t_dist.ppf(0.975, df))
            e.ci_low = e.main_effect - t_crit * e.std_error
            e.ci_high = e.main_effect + t_crit * e.std_error


def _compute_summary_stats(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor] | None = None,
) -> dict[str, dict[str, dict[str, float | int]]]:
    by_name = _factor_lookup(factors)
    stats: dict[str, dict[str, dict[str, float | int]]] = {}
    for factor_name in factor_names:
        level_responses: dict[str, list[float]] = {}
        for run in runs:
            level = run.factor_values[factor_name]
            level_responses.setdefault(level, []).append(responses[run.run_id])

        stats[factor_name] = {}
        for level in _level_order(level_responses, by_name.get(factor_name)):
            vals = level_responses[level]
            n = len(vals)
            mean = sum(vals) / n
            variance = sum((v - mean) ** 2 for v in vals) / max(n - 1, 1)
            stats[factor_name][level] = {
                "n": n,
                "mean": mean,
                "std": math.sqrt(variance),
                "min": min(vals),
                "max": max(vals),
            }
    return stats


def _compute_split_plot_anova(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
) -> AnovaTable:
    """Two-error-term ANOVA for split-plot designs.

    Whole-plot stratum: tests the hard-to-change (whole_plot) factor
    against between-whole-plot variation. Subplot stratum: tests every
    other factor, every HTC×subplot interaction and every subplot×subplot
    interaction against within-whole-plot residual variation (interactions
    of three or more factors are pooled into that residual).

    The HTC factor F-test uses ``MS_whole_plot_error``, every other
    factor uses ``MS_subplot_error`` — pulling either out of the same
    pooled denominator (as the standard ANOVA path does) would give the
    HTC test more df than it actually has and inflate the false-positive
    rate.
    """
    try:
        from scipy.stats import f as f_dist
        _has_scipy = True
    except ImportError:
        _has_scipy = False

    valid_runs = [r for r in runs if r.run_id in responses]
    n = len(valid_runs)
    y = np.array([responses[r.run_id] for r in valid_runs])
    grand_mean = float(np.mean(y))
    ss_total = float(np.sum((y - grand_mean) ** 2))

    htc_factor = next((f for f in factors if f.role == "whole_plot"), None)
    if htc_factor is None:
        # Shouldn't happen — config validation prevents this — but degrade
        # gracefully to the standard pooled ANOVA.
        return _compute_anova(runs, responses, factor_names, factors)

    subplot_names = [f for f in factor_names if f != htc_factor.name]

    # One sequential (Type I) least-squares fit, stratum by stratum
    # (DOE-031): the blocks, the whole-plot factor, then the whole plots
    # themselves (what is left between whole plots of the same level in the
    # same block: Whole-Plot Error), then the subplot stratum's terms after
    # the whole plots, and the residual is Subplot Error.  Each row is its
    # term's extra sum of squares, so the rows add up to the total even with
    # runs missing, when level means are no longer orthogonal to the whole
    # plots or the blocks.
    #
    # Blocks (block_count > 1 replicates every whole plot in each block)
    # are whole-plot contrasts: their SS comes out of the whole-plot
    # stratum, as the replicates' does in Montgomery's split-plot ANOVA,
    # rather than being left in the whole-plot error.  A whole plot is
    # keyed by (block, id): a design written before ids were made unique
    # across blocks reuses them in every block.
    def _indicators(names: tuple[str, ...]) -> np.ndarray:
        """Indicator columns for *names*' levels after the first, and for a
        pair, their products."""
        cols: list[np.ndarray] = [np.ones(n)]
        for name in names:
            raw = [r.factor_values[name] for r in valid_runs]
            levels = sorted(set(raw), key=_numeric_sort_key)
            ind = [np.array([1.0 if v == lv else 0.0 for v in raw]) for lv in levels[1:]]
            cols = [c * d for c in cols for d in ind]
        return np.array(cols).T.reshape(n, len(cols))

    def _groups(keys: list[tuple[int, ...]]) -> np.ndarray:
        """Indicator columns of the distinct *keys* after the first."""
        index = {k: i for i, k in enumerate(sorted(set(keys)))}
        cols = np.zeros((n, len(index)))
        for i, k in enumerate(keys):
            cols[i, index[k]] = 1.0
        return cols[:, 1:]

    htc_name = f"{htc_factor.name} (whole-plot)"
    n_htc_levels = len({r.factor_values[htc_factor.name] for r in valid_runs})
    pairs: list[tuple[str, str]] = []
    if n_htc_levels > 1:
        pairs.extend((htc_factor.name, fname) for fname in subplot_names)
    pairs.extend(combinations(subplot_names, 2))
    terms = [
        ("Block", _groups([(r.block_id,) for r in valid_runs])),
        (htc_name, _indicators((htc_factor.name,))),
        ("Whole-Plot Error", _groups([(r.block_id, r.whole_plot_id) for r in valid_runs])),
    ]
    terms += [(fname, _indicators((fname,))) for fname in subplot_names]
    terms += [(f"{fa}*{fb}", _indicators((fa, fb))) for fa, fb in pairs]
    # Deviations from the mean: no SS changes (every column is taken
    # orthogonal to the intercept), and a large common offset cannot swamp
    # the contrasts in rounding.
    y_dev = y - grand_mean
    fits, basis = _sequential_fit(terms, y_dev)
    block_fit, htc_fit, wp_fit = fits[:3]

    ss_wp_error, df_wp_error = wp_fit.ss, wp_fit.df
    if is_exact_fit(ss_wp_error, ss_total):
        ss_wp_error = 0.0  # rounding, not whole-plot error (DOE-034 F5)
    ms_wp_error = ss_wp_error / df_wp_error if df_wp_error > 0 else 0.0

    rows: list[AnovaRow] = []
    if block_fit.df > 0:
        rows.append(AnovaRow(
            source="Block", df=block_fit.df, ss=block_fit.ss,
            ms=block_fit.ss / block_fit.df,
        ))
    if htc_fit.df > 0:
        ms_htc = htc_fit.ss / htc_fit.df
        f_htc = ms_htc / ms_wp_error if ms_wp_error > 0 else None
        p_htc = None
        if f_htc is not None and _has_scipy and df_wp_error > 0:
            p_htc = float(f_dist.sf(f_htc, htc_fit.df, df_wp_error))
        rows.append(AnovaRow(
            source=htc_name, df=htc_fit.df, ss=htc_fit.ss, ms=ms_htc,
            f_value=f_htc, p_value=p_htc,
        ))

    # Whole-plot error row, surfaced explicitly.
    rows.append(AnovaRow(
        source="Whole-Plot Error",
        df=df_wp_error, ss=ss_wp_error, ms=ms_wp_error,
    ))

    # Subplot stratum: every other factor, every HTC×subplot interaction and
    # every subplot×subplot interaction, as within-whole-plot contrasts.
    # Leaving an interaction out would pour its SS (and df) into Subplot
    # Error; interactions of three or more factors stay pooled there.
    for fit in fits[3:]:
        rows.append(AnovaRow(
            source=fit.name, df=fit.df, ss=fit.ss,
            ms=fit.ss / fit.df if fit.df > 0 else 0.0,
        ))

    # Subplot error: what the whole plots and the subplot terms leave.
    resid = y_dev - basis @ (basis.T @ y_dev)
    ss_sp_error = float(resid @ resid)
    if is_exact_fit(ss_sp_error, ss_total):
        ss_sp_error = 0.0
    df_sp_error = n - basis.shape[1]
    ms_sp_error = ss_sp_error / df_sp_error if df_sp_error > 0 else 0.0

    # F-tests for subplot terms
    if ms_sp_error > 0:
        for row in rows:
            if row.source in (htc_name, "Whole-Plot Error", "Block"):
                continue
            row.f_value = row.ms / ms_sp_error
            if _has_scipy and df_sp_error > 0:
                row.p_value = float(f_dist.sf(row.f_value, row.df, df_sp_error))

    error_row = AnovaRow(
        source="Subplot Error",
        df=df_sp_error, ss=ss_sp_error, ms=ms_sp_error,
    )
    total_row = AnovaRow(
        source="Total",
        df=n - 1, ss=ss_total, ms=ss_total / (n - 1) if n > 1 else 0.0,
    )

    return AnovaTable(
        rows=rows,
        error_row=error_row,
        total_row=total_row,
        error_method="split_plot",
    )


def _compute_anova(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
) -> AnovaTable:
    """Compute the ANOVA table from a sequential (Type I) least-squares fit.

    The sums of squares are extra sums of squares, so the term rows plus the
    residual add up to the total for any design.  With replicated settings
    the residual splits into lack of fit and pure error.  A saturated design
    (no residual df) gets no F tests: its effects are judged by Lenth's
    pseudo standard error instead (``AnovaTable.lenth``).
    """

    try:
        from scipy.stats import f as f_dist
        _has_scipy = True
    except ImportError:
        _has_scipy = False

    valid_runs = [r for r in runs if r.run_id in responses]
    n = len(valid_runs)
    y = np.array([responses[r.run_id] for r in valid_runs])
    grand_mean = np.mean(y)
    ss_total = float(np.sum((y - grand_mean) ** 2))

    # Detect replicates (runs with identical factor settings).
    # When the design has multiple blocks, a "pure-error replicate" must
    # match on BOTH block_id and factor settings — otherwise block-induced
    # variation contaminates the pure-error estimate.
    from collections import Counter
    from typing import Any
    has_blocks_for_replicates = len({r.block_id for r in valid_runs}) > 1
    setting_counts: Counter[tuple[Any, ...]] = Counter()
    setting_responses: dict[tuple[Any, ...], list[float]] = {}
    for run in valid_runs:
        if has_blocks_for_replicates:
            key = (run.block_id,) + tuple(run.factor_values[f] for f in factor_names)
        else:
            key = tuple(run.factor_values[f] for f in factor_names)
        setting_counts[key] += 1
        setting_responses.setdefault(key, []).append(responses[run.run_id])

    has_replicates = any(c > 1 for c in setting_counts.values())

    # Model terms, in the order their sequential (Type I) sums of squares
    # are taken: Block, main effects, two-factor interactions, then pure
    # quadratic terms.  Each term's SS is the extra sum of squares it adds
    # to a least-squares fit of the terms before it, so the rows plus the
    # residual add up to the total for any design, orthogonal or not.
    terms = _anova_model_terms(valid_runs, factor_names, factors)
    # The fit is of the deviations from the mean: every term's columns are
    # orthogonal to the intercept, so this changes no sum of squares, but it
    # keeps a large common offset in the data (NIST StRD SmLs07: 1e12 + 0.4)
    # from swamping the contrasts in rounding.
    y_dev = y - grand_mean
    fits, basis = _sequential_fit(terms, y_dev)

    anova_rows: list[AnovaRow] = []
    aliased_terms: list[str] = []
    for fit in fits:
        if fit.df == 0:
            aliased_terms.append(fit.name)
            continue
        anova_rows.append(AnovaRow(
            source=fit.name, df=fit.df, ss=fit.ss, ms=fit.ss / fit.df,
        ))

    df_model = sum(row.df for row in anova_rows)
    ss_model = sum(row.ss for row in anova_rows)
    df_error = n - 1 - df_model
    # Residual SS straight from the fit's residuals (not total minus the
    # model terms), so nothing is clamped to hide an over-count.
    resid = y_dev - basis @ (basis.T @ y_dev)
    ss_error = float(resid @ resid)
    if is_exact_fit(ss_error, ss_total):
        # The model fits exactly: what is left is rounding, not error, and
        # F ratios on it would be about 1e30 (DOE-034 F5).
        ss_error = 0.0

    error_method = "pooled"
    lack_of_fit_row = None
    pure_error_row = None
    lenth = None
    ms_error = 0.0

    if has_replicates:
        # Pure error from replicates: the scatter of runs at the same
        # settings (and block) about their own mean.
        ss_pure_error = 0.0
        df_pure_error = 0
        for vals in setting_responses.values():
            if len(vals) > 1:
                group_mean = sum(vals) / len(vals)
                ss_pure_error += sum((v - group_mean) ** 2 for v in vals)
                df_pure_error += len(vals) - 1
        if is_exact_fit(ss_pure_error, ss_total):
            ss_pure_error = 0.0

        # Every model column is a function of the run's settings (and
        # block), so the residual always contains the pure error: lack of
        # fit is what is left over.  It is >= 0 up to rounding only.
        df_lack_of_fit = df_error - df_pure_error
        ms_pure_error = ss_pure_error / df_pure_error
        if df_lack_of_fit > 0:
            ss_lack_of_fit = max(0.0, ss_error - ss_pure_error)
            ms_lack_of_fit = ss_lack_of_fit / df_lack_of_fit
            lof_f = ms_lack_of_fit / ms_pure_error if ms_pure_error > 0 else None
            lof_p = None
            if lof_f is not None and _has_scipy:
                lof_p = float(f_dist.sf(lof_f, df_lack_of_fit, df_pure_error))
            lack_of_fit_row = AnovaRow(
                source="Lack of Fit", df=df_lack_of_fit,
                ss=ss_lack_of_fit, ms=ms_lack_of_fit,
                f_value=lof_f, p_value=lof_p,
            )
        pure_error_row = AnovaRow(
            source="Pure Error", df=df_pure_error,
            ss=ss_pure_error, ms=ms_pure_error,
        )
        # F-tests of model terms use pure error as the denominator: keep
        # the headline Error row coherent with that choice.
        ms_error = ms_pure_error
        df_error = df_pure_error
        ss_error = ss_pure_error
        error_method = "replicates"
    elif df_error > 0:
        ms_error = ss_error / df_error
        error_method = "pooled"
    else:
        # Saturated design: no residual degrees of freedom, so no F tests.
        # Judge the effects themselves with Lenth's pseudo standard error.
        named: list[tuple[str, float]] = []
        others: list[float] = []
        for fit in fits:
            if fit.name == "Block" or fit.df == 0:
                continue
            if fit.df == 1:
                named.append((fit.name, fit.effects[0]))
            else:
                others.extend(fit.effects)
        lenth = lenth_analysis(named, others)
        ss_error = max(0.0, ss_total - ss_model)
        df_error = 0
        error_method = "lenth"

    # Compute F-values and p-values for each term
    if ms_error > 0:
        for row in anova_rows:
            row.f_value = row.ms / ms_error
            if _has_scipy and df_error > 0:
                row.p_value = float(f_dist.sf(row.f_value, row.df, df_error))

    error_row = AnovaRow(
        source="Error" if error_method != "lenth" else "Residual",
        df=df_error,
        ss=ss_error,
        ms=ms_error,
    )
    total_row = AnovaRow(
        source="Total",
        df=n - 1,
        ss=ss_total,
        ms=ss_total / (n - 1) if n > 1 else 0.0,
    )

    return AnovaTable(
        rows=anova_rows,
        error_row=error_row,
        total_row=total_row,
        lack_of_fit_row=lack_of_fit_row,
        pure_error_row=pure_error_row,
        error_method=error_method,
        lenth=lenth,
        aliased_terms=aliased_terms,
    )


class _TermFit:
    """One model term's share of a sequential least-squares fit."""

    def __init__(
        self, name: str, df: int, ss: float, effects: list[float],
    ) -> None:
        self.name = name
        self.df = df
        self.ss = ss
        # Orthogonalised contrasts on the effect scale (2 * q'y / sqrt(n)):
        # for an orthogonal two-level design, the classic high-minus-low
        # effect; independent with equal variance 4*sigma^2/n in any design.
        self.effects = effects


def _anova_model_terms(
    runs: list[ExperimentRun],
    factor_names: list[str],
    factors: list[Factor],
) -> list[tuple[str, np.ndarray]]:
    """Build the ANOVA model's columns, one block of columns per term.

    A factor with numeric levels enters as a coded linear column, plus a quadratic column when it was run at three
    or more levels; any other factor enters as indicator columns for its
    levels after the first.  Two-factor interactions are formed for pairs of
    factors that each have a single main-effect column.
    """
    n = len(runs)
    factor_map = {f.name: f for f in factors}
    terms: list[tuple[str, np.ndarray]] = []

    block_ids = sorted({r.block_id for r in runs})
    if len(block_ids) > 1:
        cols = [[1.0 if r.block_id == b else 0.0 for r in runs] for b in block_ids[1:]]
        terms.append(("Block", np.array(cols).T))

    main_cols: dict[str, np.ndarray] = {}
    quadratic: list[tuple[str, np.ndarray]] = []
    for fname in factor_names:
        raw = [r.factor_values[fname] for r in runs]
        fac = factor_map.get(fname)
        # Text levels in the config's order, as the main effects take them:
        # a two-level factor's contrast is the second level minus the first,
        # so Lenth's table gives the effect the same sign (DOE-042).
        levels = _level_order(raw, fac)
        # Numeric unless declared categorical and run only at its declared
        # levels: a CCD or Box-Behnken run at centre or axial settings that
        # are not among a factor's declared levels has treated it as numeric.
        numeric = (
            fac is None or fac.type != "categorical"
            or not set(levels) <= set(fac.levels)
        )
        values: list[float] = []
        if numeric:
            try:
                values = [float(v) for v in raw]
            except ValueError:
                numeric = False
        if numeric and len(levels) > 1:
            lo, hi = min(values), max(values)
            x = (np.array(values) - (lo + hi) / 2.0) / ((hi - lo) / 2.0)
            terms.append((fname, x.reshape(n, 1)))
            main_cols[fname] = x
            if len(levels) >= 3:
                quadratic.append((f"{fname}^2", (x ** 2).reshape(n, 1)))
        elif len(levels) <= 1:
            # A factor held at one level estimates nothing.
            terms.append((fname, np.zeros((n, 0))))
        else:
            ind = np.array([[1.0 if v == lv else 0.0 for v in raw] for lv in levels[1:]]).T
            terms.append((fname, ind))
            if len(levels) == 2:
                main_cols[fname] = 2.0 * ind[:, 0] - 1.0

    from itertools import combinations
    for fa, fb in combinations([f for f in factor_names if f in main_cols], 2):
        terms.append((f"{fa}*{fb}", (main_cols[fa] * main_cols[fb]).reshape(n, 1)))
    terms.extend(quadratic)
    return terms


def _sequential_fit(
    terms: list[tuple[str, np.ndarray]], y: np.ndarray,
) -> tuple[list[_TermFit], np.ndarray]:
    """Sequential (extra-sum-of-squares) decomposition of *y* over *terms*.

    Each term's columns are orthogonalised against the intercept and every
    term before it; the directions that remain carry that term's degrees of
    freedom and sum of squares.  A term with nothing left (aliased with the
    terms before it) gets df 0.  Also returns the orthonormal basis of the
    whole fit, for the residual.
    """
    n = len(y)
    basis = np.ones((n, 1)) / math.sqrt(n)
    fits: list[_TermFit] = []
    for name, cols in terms:
        if cols.shape[1] == 0:
            fits.append(_TermFit(name, 0, 0.0, []))
            continue
        resid = cols - basis @ (basis.T @ cols)
        resid = resid - basis @ (basis.T @ resid)  # second pass for accuracy
        tol = 1e-8 * math.sqrt(n) * max(1.0, float(np.abs(cols).max()))
        if cols.shape[1] == 1:
            # One column: its own direction, so the contrast keeps the
            # column's sign (high minus low).
            norm = float(np.linalg.norm(resid))
            keep = resid / norm if norm > tol else resid[:, :0]
        else:
            u, s, _ = np.linalg.svd(resid, full_matrices=False)
            keep = u[:, s > tol]
        contrasts = keep.T @ y
        basis = np.hstack([basis, keep])
        fits.append(_TermFit(
            name, int(keep.shape[1]), float(np.sum(contrasts ** 2)),
            [float(2.0 * c / math.sqrt(n)) for c in contrasts],
        ))
    return fits, basis


def lenth_analysis(
    effects: list[tuple[str, float]],
    other_contrasts: list[float] | None = None,
) -> LenthAnalysis | None:
    """Lenth's (1989) method on the effects of an unreplicated design.

    ``s0 = 1.5 * median|c|``; the pseudo standard error is
    ``PSE = 1.5 * median{|c| : |c| < 2.5 * s0}``.  With ``m`` effects and
    ``d = m / 3`` degrees of freedom, the margin of error is
    ``ME = t(0.975, d) * PSE`` and the simultaneous margin of error is
    ``SME = t(gamma, d) * PSE`` with ``gamma = (1 + 0.95 ** (1/m)) / 2``.

    *effects* are the named effects to judge; *other_contrasts* are further
    contrasts (from terms with more than one df) used only for the PSE.
    Returns None when there are no effects at all.
    """
    contrasts = [e for _, e in effects] + list(other_contrasts or [])
    m = len(contrasts)
    if m == 0:
        return None
    abs_c = np.abs(np.array(contrasts))
    s0 = 1.5 * float(np.median(abs_c))
    trimmed = abs_c[abs_c < 2.5 * s0]
    pse = 1.5 * float(np.median(trimmed)) if trimmed.size else s0
    d = m / 3.0

    me = sme = None
    t_sf = None
    try:
        from scipy.stats import t as t_dist
        me = float(t_dist.ppf(0.975, d)) * pse
        gamma = (1.0 + 0.95 ** (1.0 / m)) / 2.0
        sme = float(t_dist.ppf(gamma, d)) * pse
        t_sf = t_dist.sf
    except ImportError:
        pass

    judged: list[LenthEffect] = []
    for term, effect in effects:
        t_ratio = effect / pse if pse > 0 else None
        p_value = None
        if t_ratio is not None and t_sf is not None:
            p_value = float(2.0 * t_sf(abs(t_ratio), d))
        judged.append(LenthEffect(
            term=term, effect=effect, t_ratio=t_ratio, p_value=p_value,
            active=me is not None and abs(effect) > me,
            simultaneously_active=sme is not None and abs(effect) > sme,
        ))
    return LenthAnalysis(
        pse=pse, df=d, n_effects=m,
        margin_of_error=me, simultaneous_margin=sme, effects=judged,
    )


def _compute_ordinal_trends(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factors: list[Factor],
    factor_names: list[str],
    response_name: str,
    ms_error: float = 0.0,
    df_error: int = 0,
    whole_plot: tuple[str, float, int] | None = None,
) -> list[OrdinalTrendResult]:
    """Compute linear and quadratic trend tests for ordinal factors with 3+ levels.

    Each trend is tested against *ms_error* on *df_error*, except the
    whole-plot factor of a split-plot design (*whole_plot*: its name and its
    Whole-Plot Error's MS and df, ``_whole_plot_error``): its contrasts are
    contrasts between whole plots, so they are tested against Whole-Plot
    Error, as the ANOVA tests that factor (DOE-034 F1).
    """
    try:
        from scipy.stats import f as f_dist
        _has_scipy = True
    except ImportError:
        _has_scipy = False

    factor_map = {f.name: f for f in factors}
    results = []

    for fname in factor_names:
        factor = factor_map.get(fname)
        if not factor or factor.type != "ordinal":
            continue

        # Group responses by level
        level_responses: dict[str, list[float]] = {}
        for run in runs:
            level = run.factor_values[fname]
            level_responses.setdefault(level, []).append(responses[run.run_id])

        levels = _level_order(level_responses, factor)
        k = len(levels)
        if k < 3:
            continue

        means = [sum(level_responses[lv]) / len(level_responses[lv]) for lv in levels]
        ns = [len(level_responses[lv]) for lv in levels]
        n_total = sum(ns)

        # Orthogonal polynomial contrasts for the actual levels: their
        # values when they are numbers (so unequal spacing is honoured),
        # their positions otherwise, made orthogonal to each other and to
        # the mean with each level weighted by its number of runs. Then the
        # linear and quadratic sums of squares are separate parts of the
        # between-levels sum of squares, and together never exceed it.
        try:
            x = np.array([float(lv) for lv in levels])
        except ValueError:
            x = np.arange(k, dtype=float)
        w = np.array(ns, dtype=float)
        ybar = np.array(means, dtype=float)

        def _orthogonal(v: np.ndarray, basis: list[np.ndarray]) -> np.ndarray:
            for b in basis:
                v = v - (np.sum(w * v * b) / np.sum(w * b * b)) * b
            return v

        ones = np.ones(k)
        linear_c = _orthogonal(x, [ones])
        quadratic_c = _orthogonal(x ** 2, [ones, linear_c])

        def _contrast(c: np.ndarray) -> tuple[float, float]:
            """(SS, coefficient) of one weighted contrast of the level means."""
            css = float(np.sum(w * c * c))  # > 0: the k >= 3 levels differ
            total = float(np.sum(w * c * ybar))
            return total ** 2 / css, total / css

        linear_ss, linear_coeff = _contrast(linear_c)
        quadratic_ss, quadratic_coeff = _contrast(quadratic_c)

        # R-squared values
        grand_mean = sum(m * n for m, n in zip(means, ns)) / n_total
        ss_total = sum(n * (m - grand_mean) ** 2 for m, n in zip(means, ns))
        r2_lin = linear_ss / ss_total if ss_total > 0 else 0.0
        r2_quad = (linear_ss + quadratic_ss) / ss_total if ss_total > 0 else 0.0

        # F-tests
        linear_f = None
        linear_p = None
        quadratic_f = None
        quadratic_p = None
        f_ms, f_df = ms_error, df_error
        if whole_plot is not None and whole_plot[0] == fname:
            f_ms, f_df = whole_plot[1], whole_plot[2]
        if f_ms > 0 and f_df > 0:
            linear_f = linear_ss / f_ms
            quadratic_f = quadratic_ss / f_ms
            if _has_scipy:
                linear_p = float(f_dist.sf(linear_f, 1, f_df))
                quadratic_p = float(f_dist.sf(quadratic_f, 1, f_df))

        results.append(OrdinalTrendResult(
            factor_name=fname,
            response_name=response_name,
            linear_coefficient=linear_coeff,
            linear_ss=linear_ss,
            linear_f_value=linear_f,
            linear_p_value=linear_p,
            quadratic_coefficient=quadratic_coeff,
            quadratic_ss=quadratic_ss,
            quadratic_f_value=quadratic_f,
            quadratic_p_value=quadratic_p,
            r_squared_linear=r2_lin,
            r_squared_quadratic=r2_quad,
        ))

    return results


def _detect_knee_points(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factors: list[Factor],
    factor_names: list[str],
    response_name: str,
    plot_dir: str | None = None,
    plot_paths: dict[str, str] | None = None,
    response_unit: str = "",
) -> list[KneePointResult]:
    """Detect saturation/knee points for ordinal/continuous factors with 3+ levels.

    With *plot_dir*, each knee found is also drawn to
    ``knee_<response>_<factor>.png`` there and its path recorded in
    *plot_paths* under ``"<factor> -> <response>"``.
    """
    from .knee import detect_knee_point, plot_knee_point

    factor_map = {f.name: f for f in factors}
    results = []

    for fname in factor_names:
        factor = factor_map.get(fname)
        if not factor or factor.type not in ("ordinal", "continuous"):
            continue

        # Group responses by level
        level_responses: dict[str, list[float]] = {}
        for run in runs:
            level = run.factor_values[fname]
            level_responses.setdefault(level, []).append(responses[run.run_id])

        # Need 3+ distinct levels
        if len(level_responses) < 3:
            continue

        # Try to convert levels to numeric
        try:
            numeric_levels = [(float(lv), sum(vals) / len(vals))
                              for lv, vals in level_responses.items()]
        except ValueError:
            continue

        numeric_levels.sort(key=lambda x: x[0])
        factor_values = [x[0] for x in numeric_levels]
        response_values = [x[1] for x in numeric_levels]

        knee = detect_knee_point(factor_values, response_values)
        if knee is not None:
            results.append(KneePointResult(
                factor_name=fname,
                response_name=response_name,
                knee_value=knee.knee_value,
                knee_response=knee.knee_response,
                ci_low=knee.ci_low,
                ci_high=knee.ci_high,
                r_squared=knee.r_squared,
                segment1_slope=knee.segment1_slope,
                segment2_slope=knee.segment2_slope,
            ))
            if plot_dir is not None and plot_paths is not None:
                os.makedirs(plot_dir, exist_ok=True)
                safe = "_".join(
                    n.replace("/", "_").replace(" ", "_") for n in (response_name, fname)
                )
                path = os.path.join(plot_dir, f"knee_{safe}.png")
                plot_knee_point(
                    factor_values, response_values, knee, path,
                    factor_name=fname, response_name=response_name,
                    factor_unit=factor.unit, response_unit=response_unit,
                )
                plot_paths[f"{fname} -> {response_name}"] = path

    return results


def plot_pareto(
    effects: list[EffectResult],
    output_path: str,
    title: str = "Pareto Chart of Main Effects",
    threshold: float = 80,
) -> None:
    import matplotlib.pyplot as plt

    sorted_effects = sorted(effects, key=lambda e: abs(e.main_effect), reverse=True)
    names = [e.factor_name for e in sorted_effects]
    values = [abs(e.main_effect) for e in sorted_effects]
    total = sum(values) or 1.0
    cumulative = [sum(values[:i + 1]) / total * 100 for i in range(len(values))]

    fig, ax1 = plt.subplots(figsize=(max(6, len(names) * 1.2), 5))
    ax1.barh(names[::-1], values[::-1], color="steelblue")
    ax1.set_xlabel("Absolute Main Effect")
    ax1.set_title(title)

    ax2 = ax1.twiny()
    ax2.plot(cumulative[::-1], range(len(names)), "o-", color="red", markersize=4)
    ax2.axvline(threshold, color="red", linestyle="--", linewidth=0.8, alpha=0.7)
    ax2.set_xlabel("Cumulative % Contribution")
    ax2.set_xlim(0, 105)

    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()


def plot_main_effects(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    output_path: str,
    ylabel: str = "Mean Response",
    factors: list[Factor] | None = None,
) -> None:
    import matplotlib.pyplot as plt

    by_name = _factor_lookup(factors)
    n = len(factor_names)
    cols = min(3, n)
    rows = math.ceil(n / cols)

    fig, axes = plt.subplots(rows, cols, figsize=(cols * 4, rows * 3), squeeze=False)
    fig.suptitle("Main Effects Plot", fontsize=13)

    for idx, factor_name in enumerate(factor_names):
        ax = axes[idx // cols][idx % cols]
        level_responses: dict[str, list[float]] = {}
        for run in runs:
            level = run.factor_values[factor_name]
            level_responses.setdefault(level, []).append(responses[run.run_id])

        levels = _level_order(level_responses, by_name.get(factor_name))
        means = [sum(level_responses[lv]) / len(level_responses[lv]) for lv in levels]

        ax.plot(levels, means, "o-", color="steelblue", linewidth=2, markersize=6)
        ax.set_title(factor_name)
        ax.set_xlabel("Level")
        ax.set_ylabel(ylabel)
        ax.grid(True, alpha=0.3)

    for idx in range(n, rows * cols):
        axes[idx // cols][idx % cols].set_visible(False)

    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()


def plot_rsm_surface(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factors: list[Factor],
    factor_names: list[str],
    response_name: str,
    output_dir: str,
    response_unit: str = "",
) -> list[str]:
    """Generate 3D response surface plots for each pair of continuous factors.

    Fits a quadratic RSM model and plots the predicted surface while holding
    other factors at their center values.  Returns list of created file paths.
    """
    from .rsm import fit_rsm

    # Identify continuous factors (need numeric levels)
    continuous = []
    for fname in factor_names:
        fac = next((f for f in factors if f.name == fname), None)
        if fac and fac.type in ("continuous", "ordinal"):
            try:
                vals = [float(lv) for lv in fac.levels]
                if len(set(vals)) >= 2:
                    continuous.append(fname)
            except ValueError:
                pass

    if len(continuous) < 2:
        return []

    # Fit quadratic model
    valid_runs = [r for r in runs if r.run_id in responses]
    try:
        model = fit_rsm(valid_runs, responses, factor_names, factors, model_type="quadratic")
    except Exception:
        # Fall back to linear if quadratic fails (e.g. singular matrix)
        try:
            model = fit_rsm(valid_runs, responses, factor_names, factors, model_type="linear")
        except Exception:
            return []

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d import Axes3D  # noqa: F401
    import numpy as np
    from itertools import combinations

    os.makedirs(output_dir, exist_ok=True)
    created = []

    factor_map = {f.name: f for f in factors}

    for fa, fb in combinations(continuous, 2):
        fac_a = factor_map[fa]
        fac_b = factor_map[fb]

        try:
            a_vals = [float(lv) for lv in fac_a.levels]
            b_vals = [float(lv) for lv in fac_b.levels]
        except ValueError:
            continue

        a_min, a_max = min(a_vals), max(a_vals)
        b_min, b_max = min(b_vals), max(b_vals)
        # Extend range slightly for CCD star points
        a_range = a_max - a_min
        b_range = b_max - b_min
        a_lo = a_min - 0.1 * a_range
        a_hi = a_max + 0.1 * a_range
        b_lo = b_min - 0.1 * b_range
        b_hi = b_max + 0.1 * b_range

        grid_n = 40
        a_grid = np.linspace(a_lo, a_hi, grid_n)
        b_grid = np.linspace(b_lo, b_hi, grid_n)
        A, B = np.meshgrid(a_grid, b_grid)

        # Predict at each grid point using model coefficients
        Z = np.full_like(A, model.coefficients.get("intercept", 0.0))
        coefs = model.coefficients

        # Center and half-range for encoding
        centers = {}
        half_ranges = {}
        for fname in factor_names:
            fac = factor_map[fname]
            try:
                num = [float(lv) for lv in fac.levels]
                centers[fname] = (max(num) + min(num)) / 2.0
                half_ranges[fname] = (max(num) - min(num)) / 2.0
            except ValueError:
                centers[fname] = 0.0
                half_ranges[fname] = 1.0

        def encode(fname: str, raw_val: np.ndarray) -> np.ndarray | float:
            hr = half_ranges.get(fname, 1.0)
            if hr == 0:
                return 0.0
            return (raw_val - centers.get(fname, 0.0)) / hr

        # Encoded grids for the two plotted factors
        A_enc = encode(fa, A)
        B_enc = encode(fb, B)

        # Other factors held at center (encoded = 0)
        # Add linear terms
        for fname in factor_names:
            if fname == fa:
                Z += coefs.get(fname, 0.0) * A_enc
            elif fname == fb:
                Z += coefs.get(fname, 0.0) * B_enc
            # else: encoded = 0, so contribution = 0

        # Add interaction and squared terms
        for key, val in coefs.items():
            if key == "intercept" or key in factor_names:
                continue
            if "*" in key:
                f1, f2 = key.split("*")
                if f1 == fa and f2 == fb:
                    Z += val * A_enc * B_enc
                elif f1 == fb and f2 == fa:
                    Z += val * A_enc * B_enc
                # Other interactions with held-at-center factors contribute 0
            elif "^2" in key:
                base = key.replace("^2", "")
                if base == fa:
                    Z += val * A_enc ** 2
                elif base == fb:
                    Z += val * B_enc ** 2

        # Create the 3D plot
        fig = plt.figure(figsize=(8, 6))
        ax = fig.add_subplot(111, projection="3d")

        surf = ax.plot_surface(A, B, Z, cmap="viridis", alpha=0.85,
                               edgecolor="none", antialiased=True)

        # Scatter the actual data points on top
        for run in valid_runs:
            try:
                xa = float(run.factor_values[fa])
                xb = float(run.factor_values[fb])
                y = responses[run.run_id]
                ax.scatter([xa], [xb], [y], c="red", s=30, zorder=5, edgecolors="darkred", linewidths=0.5)
            except (ValueError, KeyError):
                pass

        unit_label = f" ({response_unit})" if response_unit else ""
        unit_a = f" ({fac_a.unit})" if fac_a.unit else ""
        unit_b = f" ({fac_b.unit})" if fac_b.unit else ""
        ax.set_xlabel(f"{fa}{unit_a}", fontsize=9, labelpad=8)
        ax.set_ylabel(f"{fb}{unit_b}", fontsize=9, labelpad=8)
        ax.set_zlabel(f"{response_name}{unit_label}", fontsize=9, labelpad=8)
        ax.set_title(f"Response Surface: {response_name}\n{fa} vs {fb}", fontsize=11)

        fig.colorbar(surf, ax=ax, shrink=0.5, aspect=10, pad=0.12)

        safe_resp = response_name.replace("/", "_").replace(" ", "_")
        safe_fa = fa.replace("/", "_")
        safe_fb = fb.replace("/", "_")
        path = os.path.join(output_dir, f"rsm_{safe_resp}_{safe_fa}_vs_{safe_fb}.png")
        plt.savefig(path, dpi=150, bbox_inches="tight")
        plt.close()
        created.append(path)

    return created


def plot_diagnostics(
    diagnostics: ModelDiagnostics,
    output_path: str,
    title: str = "Model Diagnostics",
) -> None:
    """Generate a 2x2 diagnostic plot panel: residuals vs fitted, normal probability,
    residuals vs run order, and predicted vs actual."""
    import matplotlib.pyplot as plt
    from scipy.stats import probplot

    resid = diagnostics.residuals
    fitted = diagnostics.fitted_values
    n = len(resid)
    if n < 3:
        return

    actual = [f + r for f, r in zip(fitted, resid)]

    fig, axes = plt.subplots(2, 2, figsize=(10, 8))
    fig.suptitle(title, fontsize=13)

    # 1. Residuals vs Fitted
    ax = axes[0][0]
    ax.scatter(fitted, resid, c="steelblue", s=30, edgecolors="white", linewidths=0.5)
    ax.axhline(0, color="red", linestyle="--", linewidth=0.8, alpha=0.7)
    ax.set_xlabel("Fitted Values")
    ax.set_ylabel("Residuals")
    ax.set_title("Residuals vs Fitted")
    ax.grid(True, alpha=0.3)

    # 2. Normal Probability Plot of Residuals
    ax = axes[0][1]
    probplot(resid, plot=ax)
    ax.set_title("Normal Probability Plot")
    ax.grid(True, alpha=0.3)

    # 3. Residuals vs Run Order
    ax = axes[1][0]
    ax.scatter(range(1, n + 1), resid, c="steelblue", s=30, edgecolors="white", linewidths=0.5)
    ax.axhline(0, color="red", linestyle="--", linewidth=0.8, alpha=0.7)
    ax.set_xlabel("Run Order")
    ax.set_ylabel("Residuals")
    ax.set_title("Residuals vs Run Order")
    ax.grid(True, alpha=0.3)

    # 4. Predicted vs Actual
    ax = axes[1][1]
    ax.scatter(actual, fitted, c="steelblue", s=30, edgecolors="white", linewidths=0.5)
    lims = [min(min(actual), min(fitted)), max(max(actual), max(fitted))]
    margin = (lims[1] - lims[0]) * 0.05
    ax.plot([lims[0] - margin, lims[1] + margin], [lims[0] - margin, lims[1] + margin],
            "r--", linewidth=0.8, alpha=0.7)
    ax.set_xlabel("Actual")
    ax.set_ylabel("Predicted")
    ax.set_title("Predicted vs Actual")
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()


def plot_normal_effects(
    effects: list[EffectResult],
    output_path: str,
    title: str = "Normal Probability Plot of Effects",
) -> None:
    """Plot effects against normal quantiles. Significant effects deviate from the line."""
    import matplotlib.pyplot as plt
    from scipy.stats import norm

    sorted_effects = sorted(effects, key=lambda e: e.main_effect)
    n = len(sorted_effects)
    if n < 2:
        return

    values = [e.main_effect for e in sorted_effects]
    names = [e.factor_name for e in sorted_effects]
    # Filliben approximation for expected normal order statistics
    quantiles = [norm.ppf((i + 1 - 0.375) / (n + 0.25)) for i in range(n)]

    fig, ax = plt.subplots(figsize=(7, 5))
    ax.scatter(quantiles, values, c="steelblue", s=50, zorder=5, edgecolors="white", linewidths=0.5)

    # Reference line through Q1/Q3
    q1_idx, q3_idx = n // 4, 3 * n // 4
    if q3_idx > q1_idx and quantiles[q3_idx] != quantiles[q1_idx]:
        slope = (values[q3_idx] - values[q1_idx]) / (quantiles[q3_idx] - quantiles[q1_idx])
        intercept = values[q1_idx] - slope * quantiles[q1_idx]
        x_line = [quantiles[0] - 0.5, quantiles[-1] + 0.5]
        ax.plot(x_line, [slope * x + intercept for x in x_line], "r--", alpha=0.6, linewidth=1)

        # Label points that deviate significantly from the line
        residuals = [abs(v - (slope * q + intercept)) for v, q in zip(values, quantiles)]
        threshold = 1.5 * (sum(residuals) / len(residuals)) if residuals else 0
        for i, (q, v, name) in enumerate(zip(quantiles, values, names)):
            if residuals[i] > threshold:
                ax.annotate(name, (q, v), textcoords="offset points",
                           xytext=(5, 5), fontsize=8, color="red", fontweight="bold")

    ax.set_xlabel("Theoretical Quantiles")
    ax.set_ylabel("Effects")
    ax.set_title(title)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()


def plot_half_normal_effects(
    effects: list[EffectResult],
    output_path: str,
    title: str = "Half-Normal Probability Plot of Effects",
) -> None:
    """Plot absolute effects against half-normal quantiles. Significant effects are labeled."""
    import matplotlib.pyplot as plt
    from scipy.stats import halfnorm

    abs_effects = sorted([(abs(e.main_effect), e.factor_name) for e in effects])
    n = len(abs_effects)
    if n < 2:
        return

    values = [v for v, _ in abs_effects]
    names = [name for _, name in abs_effects]
    quantiles = [halfnorm.ppf((i + 1 - 0.375) / (n + 0.25)) for i in range(n)]

    fig, ax = plt.subplots(figsize=(7, 5))
    ax.scatter(quantiles, values, c="steelblue", s=50, zorder=5, edgecolors="white", linewidths=0.5)

    # Reference line through origin and median point
    mid = n // 2
    if quantiles[mid] > 0:
        slope = values[mid] / quantiles[mid]
        x_line = [0, quantiles[-1] + 0.3]
        ax.plot(x_line, [slope * x for x in x_line], "r--", alpha=0.6, linewidth=1)

        # Label points deviating from line
        residuals = [abs(v - slope * q) for v, q in zip(values, quantiles)]
        threshold = 1.5 * (sum(residuals) / len(residuals)) if residuals else 0
        for i, (q, v, name) in enumerate(zip(quantiles, values, names)):
            if residuals[i] > threshold:
                ax.annotate(name, (q, v), textcoords="offset points",
                           xytext=(5, 5), fontsize=8, color="red", fontweight="bold")

    ax.set_xlabel("Half-Normal Quantiles")
    ax.set_ylabel("|Effect|")
    ax.set_title(title)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()


def export_csv(report: AnalysisReport, output_dir: str) -> list[str]:
    """Export analysis results to CSV files. Returns list of created file paths."""
    os.makedirs(output_dir, exist_ok=True)
    created = []

    if report.alias_structure is not None:
        alias_path = os.path.join(output_dir, "alias_structure.csv")
        with open(alias_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["effect_kind", "effect", "aliased_with", "abs_correlation"])
            for entry in report.alias_structure.main_effects:
                if not entry.aliased_with:
                    writer.writerow(["main", entry.effect, "", ""])
                    continue
                for partner, corr in entry.aliased_with:
                    writer.writerow(["main", entry.effect, partner, f"{corr:.6f}"])
            for entry in report.alias_structure.two_factor_interactions:
                if not entry.aliased_with:
                    continue
                for partner, corr in entry.aliased_with:
                    writer.writerow(["two_factor", entry.effect, partner, f"{corr:.6f}"])
        created.append(alias_path)

    for resp_name, analysis in report.results_by_response.items():
        safe = resp_name.replace("/", "_").replace(" ", "_")

        # Main effects CSV
        effects_path = os.path.join(output_dir, f"main_effects_{safe}.csv")
        with open(effects_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["factor_name", "main_effect", "std_error", "pct_contribution", "ci_low", "ci_high"])
            for e in analysis.effects:
                # No standard error (a 3+ level range of means), no interval:
                # blank, as std_error is, not a false 0.0 to 0.0 (DOE-029).
                ci = ([e.ci_low, e.ci_high] if e.std_error is not None else ["", ""])
                writer.writerow([e.factor_name, e.main_effect, e.std_error, e.pct_contribution, *ci])
        created.append(effects_path)

        # Summary stats CSV
        stats_path = os.path.join(output_dir, f"summary_stats_{safe}.csv")
        with open(stats_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["factor", "level", "n", "mean", "std", "min", "max"])
            for factor, levels in analysis.summary_stats.items():
                for level, s in levels.items():  # already lowest first (_level_order)
                    writer.writerow([factor, level, s["n"], s["mean"], s["std"], s["min"], s["max"]])
        created.append(stats_path)

        def _blank(v: object) -> object:
            return "" if v is None else v

        # ANOVA table CSV: the rows as `doe analyze` prints them, in order
        # (terms, lack of fit, pure error, error, total), and the aliased
        # terms with blank figures (DOE-034 F7/F59).
        anova = analysis.anova_table
        if anova is not None:
            anova_path = os.path.join(output_dir, f"anova_{safe}.csv")
            with open(anova_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["source", "df", "ss", "ms", "f_value", "p_value"])
                rows = list(anova.rows)
                rows += [r for r in (anova.lack_of_fit_row, anova.pure_error_row) if r]
                if anova.error_row and anova.error_method != "replicates":
                    rows.append(anova.error_row)
                if anova.total_row:
                    rows.append(anova.total_row)
                for row in rows:
                    writer.writerow([row.source, row.df, row.ss, row.ms,
                                     _blank(row.f_value), _blank(row.p_value)])
                for term in anova.aliased_terms:
                    writer.writerow([f"{term} (aliased)", "", "", "", "", ""])
            created.append(anova_path)

            if anova.lenth is not None:
                lenth = anova.lenth
                lenth_path = os.path.join(output_dir, f"lenth_{safe}.csv")
                with open(lenth_path, "w", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(["term", "effect", "t_ratio", "p_value",
                                     "active", "simultaneously_active"])
                    writer.writerow(["__summary__", "", "", "", "", ""])
                    for key, value in (("pse", lenth.pse), ("df", lenth.df),
                                       ("n_effects", lenth.n_effects),
                                       ("margin_of_error", lenth.margin_of_error),
                                       ("simultaneous_margin", lenth.simultaneous_margin)):
                        writer.writerow([key, _blank(value), "", "", "", ""])
                    for le in lenth.effects:
                        writer.writerow([le.term, le.effect, _blank(le.t_ratio),
                                         _blank(le.p_value), le.active,
                                         le.simultaneously_active])
                created.append(lenth_path)

        # Interaction effects CSV
        if analysis.interactions:
            ix_path = os.path.join(output_dir, f"interactions_{safe}.csv")
            with open(ix_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["factor_a", "factor_b", "interaction_effect", "pct_contribution"])
                for ix in analysis.interactions:
                    writer.writerow([ix.factor_a, ix.factor_b, ix.interaction_effect,
                                     ix.pct_contribution])
            created.append(ix_path)

        # Ordinal trends CSV
        if analysis.ordinal_trends:
            ot_path = os.path.join(output_dir, f"ordinal_trends_{safe}.csv")
            with open(ot_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "factor", "linear_coefficient", "linear_ss", "linear_f", "linear_p",
                    "quadratic_coefficient", "quadratic_ss", "quadratic_f", "quadratic_p",
                    "r_squared_linear", "r_squared_quadratic",
                ])
                for t in analysis.ordinal_trends:
                    writer.writerow([
                        t.factor_name, t.linear_coefficient, t.linear_ss,
                        _blank(t.linear_f_value), _blank(t.linear_p_value),
                        t.quadratic_coefficient, t.quadratic_ss,
                        _blank(t.quadratic_f_value), _blank(t.quadratic_p_value),
                        t.r_squared_linear, t.r_squared_quadratic,
                    ])
            created.append(ot_path)

        # Model adequacy CSV (one row per response that has it)
        if analysis.model_adequacy:
            ma = analysis.model_adequacy
            adequacy_path = os.path.join(output_dir, f"model_adequacy_{safe}.csv")
            with open(adequacy_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["metric", "value"])
                writer.writerow(["model_type", ma.model_type])
                writer.writerow(["n_observations", ma.n_observations])
                writer.writerow(["n_parameters", ma.n_parameters])
                writer.writerow(["r_squared", ma.r_squared])
                writer.writerow(["adj_r_squared", ma.adj_r_squared])
                writer.writerow(["predicted_r_squared", ma.predicted_r_squared])
                writer.writerow(["press", ma.press])
                writer.writerow(["shapiro_w", ma.shapiro_w if ma.shapiro_w is not None else ""])
                writer.writerow(["shapiro_p", ma.shapiro_p if ma.shapiro_p is not None else ""])
                writer.writerow(["durbin_watson", ma.durbin_watson if ma.durbin_watson is not None else ""])
                writer.writerow(["runorder_drift_slope", ma.runorder_drift_slope if ma.runorder_drift_slope is not None else ""])
                writer.writerow(["runorder_drift_p", ma.runorder_drift_p if ma.runorder_drift_p is not None else ""])
                writer.writerow(["max_leverage", ma.max_leverage])
                writer.writerow(["leverage_threshold", ma.leverage_threshold])
                writer.writerow(["high_leverage_run_ids", ";".join(str(r) for r in ma.high_leverage_run_ids)])
                writer.writerow(["max_cooks_distance", ma.max_cooks_distance])
                writer.writerow(["cooks_threshold", ma.cooks_threshold])
                writer.writerow(["high_influence_run_ids", ";".join(str(r) for r in ma.high_influence_run_ids)])
            created.append(adequacy_path)

        # Achieved-power CSV
        if analysis.achieved_power:
            from .models import AchievedPower
            ap: AchievedPower = analysis.achieved_power
            ap_path = os.path.join(output_dir, f"achieved_power_{safe}.csv")
            with open(ap_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["scope", "factor", "n_levels", "power_at_delta", "mde_at_target",
                                 "error_term"])
                # Every row has the header's six fields (DOE-029).
                writer.writerow(["__summary__", "", "", "", "", ""])
                for key, value in (("n_runs", ap.n_runs), ("df_error", ap.df_error),
                                   ("sigma", ap.sigma), ("residual_ms", ap.residual_ms),
                                   ("alpha", ap.alpha), ("delta", ap.delta),
                                   ("target_power", ap.target_power)):
                    writer.writerow([key, "", "", value, "", ""])
                for power_entry in ap.per_factor:
                    mde = power_entry.mde_at_target if power_entry.mde_at_target != float("inf") else ""
                    writer.writerow(["per_factor", power_entry.factor_name, power_entry.n_levels,
                                     power_entry.power_at_delta, mde, power_entry.error_term])
            created.append(ap_path)

        # Cross-validation CSV: summary header + per-fold predicted-vs-actual
        if analysis.cross_validation:
            cv = analysis.cross_validation
            cv_path = os.path.join(output_dir, f"cross_validation_{safe}.csv")
            with open(cv_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["scope", "fold", "run_id", "predicted", "actual", "absolute_error"])
                writer.writerow(["__summary__", "", "", "", "", ""])
                writer.writerow(["model_type", "", "", cv.model_type, "", ""])
                writer.writerow(["k", "", "", cv.k, "", ""])
                writer.writerow(["seed", "", "", cv.seed, "", ""])
                writer.writerow(["n_observations", "", "", cv.n_observations, "", ""])
                writer.writerow(["rmse_cv", "", "", cv.rmse, "", ""])
                writer.writerow(["mae_cv", "", "", cv.mae, "", ""])
                writer.writerow(["r_squared_cv", "", "", cv.r_squared_cv, "", ""])
                for fold in cv.folds:
                    for run_id, pred, actual in zip(
                        fold.held_out_run_ids, fold.predictions, fold.actuals,
                    ):
                        writer.writerow([
                            "fold", fold.fold_index, run_id, pred, actual,
                            abs(pred - actual),
                        ])
            created.append(cv_path)

        # Taguchi S/N CSVs: one row per setting, then the response table.
        sn = analysis.signal_to_noise
        if sn is not None and sn.refusal is None:
            sn_path = os.path.join(output_dir, f"sn_ratios_{safe}.csv")
            names = list(sn.settings[0].settings)
            with open(sn_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["run_ids", *names, "n", "mean", "std", "sn_ratio_db"])
                for st in sn.settings:
                    writer.writerow([";".join(str(i) for i in st.run_ids),
                                     *(st.settings[k] for k in names),
                                     st.n, st.mean, _blank(st.std), st.sn])
            created.append(sn_path)
            sn_eff_path = os.path.join(output_dir, f"sn_effects_{safe}.csv")
            with open(sn_eff_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["sn_type", "factor", "level", "mean_sn_db",
                                 "delta", "rank", "best_level"])
                for se in sn.effects:
                    for level, value in se.level_means.items():
                        writer.writerow([sn.sn_type, se.factor_name, level, value,
                                         se.delta, se.rank, se.best_level])
            created.append(sn_eff_path)

        # Stationary point CSV
        if analysis.stationary_point:
            sp = analysis.stationary_point
            sp_path = os.path.join(output_dir, f"stationary_point_{safe}.csv")
            with open(sp_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["metric", "value"])
                writer.writerow(["nature", sp.nature])
                writer.writerow(["predicted_value", sp.predicted_value])
                writer.writerow(["inside_design_region", sp.inside_design_region])
                writer.writerow(["eigenvalues", ";".join(f"{v:.6g}" for v in sp.eigenvalues)])
                for fname in sp.factor_order:
                    writer.writerow([f"coded[{fname}]", sp.coded_location.get(fname, 0.0)])
                    writer.writerow([f"natural[{fname}]", sp.natural_location.get(fname, "")])
                if sp.ridge_direction:
                    for fname, v in sp.ridge_direction.items():
                        writer.writerow([f"ridge_axis[{fname}]", v])
            created.append(sp_path)

    return created
