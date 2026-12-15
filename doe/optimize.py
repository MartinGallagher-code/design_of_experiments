# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Optimization recommendations from DOE results."""

from __future__ import annotations

from typing import Any, cast

from .levels import format_level, is_whole_number
from .models import DesignMatrix, DOEConfig, ExperimentRun, Factor
from .analysis import _load_all_results, _compute_main_effects
from .constraints import feasibility_check
from .mixture import (
    ScheffeModel, SimplexOptimum, component_span, fit_scheffe,
    is_mixture_operation, optimize_on_simplex, scheffe_form, scheffe_row,
)
from .rsm import RSMModel, _build_design_matrix, _factor_range, fit_blocks, fit_rsm


def quadratic_term_count(n_factors: int) -> int:
    """The full quadratic model's terms: the intercept, one per factor, one per
    pair of factors and one squared term per factor."""
    return 1 + n_factors + n_factors * (n_factors - 1) // 2 + n_factors


def quadratic_column_count(
    runs: list[ExperimentRun], factor_names: list[str], factors: list[Factor],
) -> int:
    """The columns the quadratic fit of *runs* really has.

    Counted from the model matrix ``fit_rsm`` builds, so any column it adds
    beyond ``quadratic_term_count`` (a block or indicator column) counts too:
    the runs' block term (``fit_blocks``) is built here as the fit builds it.
    """
    X, _ = _build_design_matrix(runs, factor_names, factors, model_type="quadratic",
                                blocks=fit_blocks(runs))
    return int(X.shape[1])


def better_model(
    linear: RSMModel, quadratic: RSMModel | None,
) -> tuple[RSMModel, str]:
    """The model ``doe optimize`` reports from, and its name.

    The quadratic one when it was fitted and its adjusted R² is higher than
    the linear one's; otherwise the linear one.
    """
    if quadratic is not None and quadratic.adj_r_squared > linear.adj_r_squared:
        return quadratic, "quadratic"
    return linear, "linear"


def choose_model(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
) -> tuple[RSMModel, str]:
    """Fit the model ``doe optimize`` would use for one response.

    The linear model always; the quadratic one too when there is at least
    one run more than it has columns (``quadratic_column_count``) and its fit
    does not fail; then ``better_model`` picks between them. ``recommend``
    makes the same choice, so ``doe predict`` predicts from the surface
    ``doe optimize`` reports.
    """
    linear = fit_rsm(valid_runs, responses, factor_names, factors, model_type="linear")
    quadratic = None
    if len(valid_runs) >= quadratic_column_count(valid_runs, factor_names, factors) + 1:
        try:
            quadratic = fit_rsm(valid_runs, responses, factor_names, factors,
                                model_type="quadratic")
        except Exception:
            quadratic = None  # quadratic fit failed (e.g. singular matrix)
    return better_model(linear, quadratic)


# A lack-of-fit p-value below this is significant: the model misses
# structure that the replicated runs show is real.
LACK_OF_FIT_ALPHA = 0.05


def lack_of_fit_p(
    model: RSMModel,
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
) -> float | None:
    """The p-value of *model*'s lack-of-fit F test, or None if it has none.

    The residual sum of squares splits into pure error (the scatter of
    replicated runs about their own mean) and lack of fit (the rest), and
    F = (SS_lof / df_lof) / (SS_pe / df_pe), with df_pe = n - m and
    df_lof = m - p for n runs at m distinct settings and p the rank of the
    model matrix: its coefficients when they can all be estimated, fewer
    when some columns are combinations of others (a rank-deficient fit,
    whose redundant coefficients take no degree of freedom from the
    residual). The rank is the trace of the fit's hat matrix (the sum of
    the leverages), which is a projection onto the model's columns.
    There is no test without replicates (df_pe = 0), without a setting more
    than the model has terms (df_lof = 0), or when the replicates agree
    exactly (SS_pe = 0). When the model has a block term (``RSMModel.blocks``)
    a replicate must match on block as well as settings, as in the ANOVA's
    pure error: the block shift is in the model, not in the scatter.
    """
    if model.diagnostics is None:
        return None
    ss_res = sum(r ** 2 for r in model.diagnostics.residuals)
    rank = round(sum(model.diagnostics.hat_matrix_diag))
    return _lack_of_fit_p(ss_res, rank, valid_runs,
                          responses, factor_names, by_block=bool(model.blocks))


def scheffe_lack_of_fit_p(
    model: ScheffeModel,
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
) -> float | None:
    """``lack_of_fit_p`` for a Scheffé mixture model (``mixture_optimum``)."""
    import numpy as np

    coefs = np.array([t.coefficient for t in model.terms])
    ss_res = 0.0
    for run in valid_runs:
        x = [float(run.factor_values[name]) for name in factor_names]
        resid = responses[run.run_id] - float(scheffe_row(x, model.model_form) @ coefs)
        ss_res += resid ** 2
    return _lack_of_fit_p(ss_res, model.n_parameters, valid_runs, responses,
                          factor_names)


def _lack_of_fit_p(
    ss_res: float,
    n_terms: int,
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    by_block: bool = False,
) -> float | None:
    """The lack-of-fit F test's p-value for a fit with residual sum of
    squares *ss_res* and *n_terms* terms (see ``lack_of_fit_p``). With
    *by_block*, replicates are grouped by block as well as settings."""
    from scipy.stats import f as f_dist

    groups: dict[tuple[str, ...], list[float]] = {}
    for run in valid_runs:
        key = tuple(run.factor_values[name] for name in factor_names)
        if by_block:
            key = (str(run.block_id),) + key
        groups.setdefault(key, []).append(responses[run.run_id])
    df_pe = len(valid_runs) - len(groups)
    df_lof = len(groups) - n_terms
    ss_pe = sum(sum((v - sum(vals) / len(vals)) ** 2 for v in vals)
                for vals in groups.values())
    if df_pe <= 0 or df_lof <= 0 or ss_pe <= 0:
        return None
    ss_lof = max(0.0, ss_res - ss_pe)
    f_value = (ss_lof / df_lof) / (ss_pe / df_pe)
    return float(f_dist.sf(f_value, df_lof, df_pe))


# A squared or interaction term that moves the response by less than this
# share of its observed range across the design region is negligible in
# ``doe optimize``'s curvature and interaction notes.
NOTABLE_SHARE = 0.025


def model_quality(r_squared: float, lof_p: float | None = None) -> str:
    """The one-line verdict ``doe optimize`` and the report give on a model.

    Significant lack of fit (*lof_p* below ``LACK_OF_FIT_ALPHA``) overrides
    R²: a model can explain nearly all the variation and still miss
    structure the replicates show is real, so its surface is not reliable.
    """
    if lof_p is not None and lof_p < LACK_OF_FIT_ALPHA:
        return (f"Significant lack of fit (p={lof_p:.3g}, R² {r_squared:.4f}) — "
                "the model misses structure the replicated runs show is real; "
                "do not rely on its surface predictions. Try a higher-order "
                "model or more levels.")
    if r_squared > 0.9:
        return "Excellent fit — surface predictions are reliable."
    if r_squared > 0.7:
        return "Good fit — general trends are captured, some noise remains."
    if r_squared > 0.5:
        return "Moderate fit — use predictions directionally, not precisely."
    return "Weak fit — consider adding center points or using a different design."


def recommend(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    results_dir: str | None = None,
    response_name: str | None = None,
    partial: bool = False,
) -> None:
    """Print optimization recommendations based on DOE results.

    For each response (or the specified one):
    1. Best observed run
    2. RSM linear model fit with coefficients and R-squared
    3. Factor importance ranking
    """
    results_dir = results_dir or cfg.out_directory or "results"
    all_data = _load_all_results(matrix.runs, results_dir, partial=partial)

    target_responses = cfg.responses
    if response_name:
        target_responses = [r for r in cfg.responses if r.name == response_name]
        if not target_responses:
            raise ValueError(f"response '{response_name}' not found in config.")

    for resp in target_responses:
        # Collect response values
        responses: dict[int, float] = {}
        for run in matrix.runs:
            data = all_data.get(run.run_id, {})
            if resp.name in data:
                responses[run.run_id] = float(cast("str | float", data[resp.name]))

        if not responses:
            print(f"Warning: no data found for response '{resp.name}', skipping.")
            continue

        direction = resp.optimize  # "maximize" or "minimize"
        print(f"=== Optimization: {resp.name} ===")
        print(f"Direction: {direction}")
        print()

        # 1. Best observed run
        valid_runs = [r for r in matrix.runs if r.run_id in responses]
        if direction == "minimize":
            best_run = min(valid_runs, key=lambda r: responses[r.run_id])
        else:
            best_run = max(valid_runs, key=lambda r: responses[r.run_id])

        print(f"Best observed run: #{best_run.run_id}")
        for fname in matrix.factor_names:
            print(f"  {fname} = {best_run.factor_values[fname]}")
        print(f"  Value: {responses[best_run.run_id]}")
        print()

        if is_mixture_operation(cfg.operation):
            _recommend_mixture(valid_runs, responses, matrix.factor_names, cfg, resp.name, direction)
            continue

        # 2. RSM prediction — linear
        feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)
        rsm_linear = fit_rsm(
            valid_runs, responses, matrix.factor_names, cfg.factors,
            model_type="linear", direction=direction, feasible=feasible,
        )
        rsm_linear.response_name = resp.name

        print(f"RSM Model (linear, R² = {rsm_linear.r_squared:.4f}, Adj R² = {rsm_linear.adj_r_squared:.4f}):")
        print("  Coefficients:")
        for name, coef in rsm_linear.coefficients.items():
            sign = "+" if coef >= 0 else ""
            print(f"    {name:30s} {sign}{coef:.4f}")
        print()

        # 3. RSM prediction — quadratic (if enough data points)
        n_quad_terms = quadratic_column_count(valid_runs, matrix.factor_names, cfg.factors)
        rsm_quad = None
        if len(valid_runs) >= n_quad_terms + 1:
            try:
                rsm_quad = fit_rsm(
                    valid_runs, responses, matrix.factor_names, cfg.factors,
                    model_type="quadratic", direction=direction, feasible=feasible,
                )
            except Exception as exc:  # e.g. a singular matrix
                # Said, not swallowed: only the fit is guarded, so a fault in
                # the analysis below is not hidden as a failed fit.
                print(f"Note: the quadratic model could not be fitted ({exc}); "
                      "the linear model is used.")
                print()
        if rsm_quad is not None:
            rsm_quad.response_name = resp.name

            print(f"RSM Model (quadratic, R² = {rsm_quad.r_squared:.4f}, Adj R² = {rsm_quad.adj_r_squared:.4f}):")
            print("  Coefficients:")
            shown = rsm_quad.reported_coefficients()
            for name, coef in shown.items():
                sign = "+" if coef >= 0 else ""
                print(f"    {name:30s} {sign}{coef:.4f}")
            print()

            # Curvature analysis. A term is judged by how far it moves
            # the response across the design region (a coded squared or
            # interaction coefficient is that change) against the
            # response's observed range, so the verdict does not depend
            # on the response's units (DOE-034 F23).
            observed = [responses[r.run_id] for r in valid_runs]
            spread = max(observed) - min(observed)
            # A response that never changes has no term worth noting.
            notable = NOTABLE_SHARE * spread if spread > 0 else float("inf")
            quad_terms = {k: v for k, v in shown.items() if "^2" in k}
            if quad_terms:
                print("  Curvature analysis:")
                for term, coef in sorted(quad_terms.items(), key=lambda x: abs(x[1]), reverse=True):
                    if "+" in term:
                        # One curvature for all of them: its sign says
                        # whether the centre is above the corners, not
                        # where a maximum or minimum is.
                        factor = "total curvature"
                        shape = ("centre above the corners" if coef < 0
                                 else "centre below the corners")
                    else:
                        factor = term.replace("^2", "")
                        if abs(coef) < notable:
                            shape = "negligible curvature"
                        elif coef < 0:
                            shape = "concave (has a maximum)"
                        else:
                            shape = "convex (has a minimum)"
                    print(f"    {factor:30s} coef={coef:+.4f}  {shape}")
                if rsm_quad.curvature_note():
                    print(f"    Note: {rsm_quad.curvature_note()}.")
                print()
            elif rsm_quad.curvature_note():
                print(f"  Note: {rsm_quad.curvature_note()}.")
                print()

            # Interaction analysis
            ix_terms = {k: v for k, v in rsm_quad.coefficients.items() if "*" in k}
            if ix_terms:
                sig_ix = {k: v for k, v in ix_terms.items()
                          if abs(v) >= notable}
                if sig_ix:
                    print("  Notable interactions:")
                    for term, coef in sorted(sig_ix.items(), key=lambda x: abs(x[1]), reverse=True):
                        synergy = "synergistic" if coef > 0 else "antagonistic"
                        print(f"    {term:30s} coef={coef:+.4f}  ({synergy})")
                    print()

        # Pick best model for optimum prediction (the rule choose_model uses)
        best_model, model_label = better_model(rsm_linear, rsm_quad)

        where = "at observed points within the constraints" if feasible else "at observed points"
        print(f"  Predicted optimum (from {model_label} model, {where}):")
        if best_model.predicted_optimum:
            for fname, val in best_model.predicted_optimum.items():
                print(f"    {fname} = {val}")
            print(f"    Predicted value: {best_model.predicted_value:.4f}")
        else:
            print("    No observed run satisfies every constraint.")
        print()

        # True surface optimization using scipy.optimize
        try:
            from .rsm import optimize_surface
            opt_result = optimize_surface(
                best_model, matrix.factor_names, cfg.factors,
                direction=direction,
                constraints=list(cfg.constraints or []),
                fixed_factors=cfg.fixed_factors,
            )
            if opt_result["accepted"] and opt_result["optimal_settings"]:
                if "broken_constraint" in opt_result:
                    print(f"  Surface optimum within the constraints ({model_label} model):")
                else:
                    print(f"  Surface optimum (via L-BFGS-B, {model_label} model):")
                optimal_settings = opt_result["optimal_settings"]
                assert isinstance(optimal_settings, dict)
                for fname, val in optimal_settings.items():
                    print(f"    {fname} = {val}")
                print(f"    Predicted value: {opt_result['predicted_value']:.4f}")
                if not opt_result["converged"]:
                    # A line of its own, after the value and with no " = " in
                    # it: other tools (quarterdeck) read the lines above it.
                    print(f"    Note: {opt_result['reason']}.")
                print()
            else:
                # Worded so that it cannot be read as an optimum.
                print(f"  Surface optimum not found (L-BFGS-B, {model_label} model):")
                print(f"    {opt_result['reason']}.")
                print()
        except ImportError:
            pass  # scipy not available

        # Model quality assessment
        lof_p = lack_of_fit_p(best_model, valid_runs, responses, matrix.factor_names)
        quality = model_quality(best_model.r_squared, lof_p)
        print(f"  Model quality: {quality}")
        print()

        # 3. Factor importance ranking
        effects = _compute_main_effects(valid_runs, responses, matrix.factor_names, cfg.factors)
        total_abs = sum(abs(e.main_effect) for e in effects) or 1.0

        print("Factor importance:")
        for i, e in enumerate(effects, 1):
            contribution = abs(e.main_effect) / total_abs * 100
            print(
                f"  {i}. {e.factor_name}  "
                f"(effect: {e.main_effect:.1f}, contribution: {contribution:.1f}%)"
            )
        print()


def mixture_optimum(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
    response_name: str,
    direction: str,
) -> tuple[ScheffeModel, SimplexOptimum | None] | None:
    """The Scheffé model of a mixture response and its best point on the
    simplex (``optimize_on_simplex``), or None when no model can be fitted.
    The point is None when a term is not estimable
    (``ScheffeModel.not_estimable``): the model says nothing about blends
    that depend on it, so it has no optimum to recommend (DOE-034 F25).

    The form is ``scheffe_form``'s, as ``doe analyze`` and ``doe predict``
    fit it. ``doe optimize`` and the HTML report both report from this.
    """
    form = scheffe_form(len(factor_names), len(valid_runs))
    model = fit_scheffe(valid_runs, responses, factor_names,
                        response_name=response_name, model_form=form)
    if model is None or not model.terms:
        return None
    if model.not_estimable:
        return model, None
    factor_map = {f.name: f for f in factors}
    return model, optimize_on_simplex(model, [factor_map[n] for n in factor_names], direction)


def _recommend_mixture(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    cfg: DOEConfig,
    response_name: str,
    direction: str,
) -> None:
    """The optimum of a mixture design: the Scheffé model's best point on the
    simplex, where every component is >= 0 and the proportions add to 1.

    An ordinary response surface has an intercept the components' sum makes
    redundant, and its optimiser searches the box of the components' ranges,
    where almost no point is a mixture; so neither is used here.
    """
    found = mixture_optimum(valid_runs, responses, factor_names, cfg.factors,
                            response_name, direction)
    if found is None:
        print("  No Scheffé model could be fitted to these runs, so there is no "
              "predicted optimum.")
        print()
        return
    model, opt = found
    form = model.model_form
    if model.n_observations > model.n_parameters:
        print(f"Scheffé model ({form}, R² = {model.r_squared:.4f}, "
              f"Adj R² = {model.adj_r_squared:.4f}):")
    else:
        print(f"Scheffé model ({form}, saturated: no run is left to judge the fit):")
    print("  Coefficients:")
    for term in model.terms:
        if term.label in model.not_estimable:
            print(f"    {term.label:30s} not estimable")
            continue
        sign = "+" if term.coefficient >= 0 else ""
        print(f"    {term.label:30s} {sign}{term.coefficient:.4f}")
    print()

    if opt is None:
        print(f"  Mixture optimum not found (Scheffé {form} model):")
        print(f"    {', '.join(model.not_estimable)} cannot be estimated from these "
              "runs (no run varies it on its own), so the model cannot say which "
              "blend is best; add runs that contain it.")
        print()
        return
    feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)
    if feasible is None or feasible(_as_levels(opt.settings)):
        print(f"  Mixture optimum (Scheffé {form} model, searched over the simplex: "
              f"every component >= 0, proportions adding to 1):")
        for fname, share in zip(factor_names, opt.proportions):
            print(f"    {fname} = {opt.settings[fname]:.6g}   (proportion {share:.4f})")
        print(f"    Predicted value: {opt.predicted_value:.4f}")
        print()
    else:
        _print_constrained_mixture_optimum(model, factor_names, cfg, direction, opt)
    if model.n_observations > model.n_parameters:
        lof_p = scheffe_lack_of_fit_p(model, valid_runs, responses, factor_names)
        print(f"  Model quality: {model_quality(model.r_squared, lof_p)}")
        print()


def _as_levels(settings: dict[str, float]) -> dict[str, str]:
    """Settings as the strings the constraint checker reads."""
    return {name: repr(float(value)) for name, value in settings.items()}


def _mixture_lattice(
    names: list[str], cfg: DOEConfig,
) -> tuple[int, list[tuple[Any, dict[str, float]]]]:
    """The finest simplex lattice ``_lattice_steps`` allows for *names*: its
    step count m and each point as (proportions, settings in the
    components' units)."""
    import numpy as np
    factor_map = {f.name: f for f in cfg.factors}
    lows, spans = component_span([factor_map[n] for n in names])
    m = _lattice_steps(len(names))
    points = []
    for steps in _simplex_lattice(len(names), m):
        shares = np.array(steps, dtype=float) / m
        x = lows + spans * shares
        points.append((shares, {n: float(v) for n, v in zip(names, x)}))
    return m, points


def _print_constrained_mixture_optimum(
    model: ScheffeModel,
    names: list[str],
    cfg: DOEConfig,
    direction: str,
    opt: SimplexOptimum,
) -> None:
    """The mixture optimum when the simplex's best point breaks a constraint.

    The exact optimiser (``optimize_on_simplex``) knows only the simplex,
    so the best point that satisfies every constraint is the best point of
    the finest simplex lattice ``_lattice_steps`` allows (the one ``--multi``
    searches) that does, as ``doe optimize`` reports for an ordinary design.
    """
    import numpy as np
    from .constraints import broken_constraint, parse_constraints
    parsed = parse_constraints(list(cfg.constraints or []))
    fixed = dict(cfg.fixed_factors or {})
    broken = broken_constraint(_as_levels(opt.settings), parsed, fixed)
    unconstrained = ", ".join(f"{k}={v:.6g}" for k, v in opt.settings.items())
    coefficients = np.array([t.coefficient for t in model.terms])
    sign = -1.0 if direction == "minimize" else 1.0
    m, points = _mixture_lattice(names, cfg)
    best: tuple[float, Any, dict[str, float]] | None = None
    for shares, settings in points:
        if broken_constraint(_as_levels(settings), parsed, fixed) is not None:
            continue
        value = float(scheffe_row([settings[n] for n in names], model.model_form)
                      @ coefficients)
        if best is None or sign * value > sign * best[0]:
            best = (value, shares, settings)
    form = model.model_form
    if best is None:
        print(f"  Mixture optimum not found within the constraints (Scheffé {form} model):")
        print(f"    The unconstrained optimum ({unconstrained}) breaks the constraint "
              f"{broken!r}, and no point of the simplex lattice of step 1/{m} "
              "satisfies every constraint.")
        print()
        return
    value, shares, settings = best
    print(f"  Mixture optimum within the constraints (Scheffé {form} model, best point "
          f"of a simplex lattice of step 1/{m} that satisfies every constraint):")
    for j, fname in enumerate(names):
        print(f"    {fname} = {settings[fname]:.6g}   (proportion {shares[j]:.4f})")
    print(f"    Predicted value: {value:.4f}")
    print(f"    Note: The unconstrained optimum ({unconstrained}) breaks the "
          f"constraint {broken!r}; this is the best lattice point that satisfies "
          "every constraint.")
    print()


def _grid_ends(factor: Factor) -> tuple[float, float]:
    """The two ends of the ``--multi`` grid for a numeric factor.

    Its lowest and highest level (``rsm._factor_range``, the range the fit
    codes it over), taken in the direction its levels are written: from
    highest to lowest when the first level is above the last. So a factor
    whose levels rise or fall steadily gets the grid it always had, and one
    written out of order, such as ``["8", "1", "4"]``, is searched over all
    of 1..8 rather than 8..4. Raises ``ValueError`` for levels that are not
    numbers.
    """
    low, high = _factor_range(factor)
    if float(factor.levels[0]) > float(factor.levels[-1]):
        return high, low
    return low, high


def multi_objective(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    results_dir: str | None = None,
    partial: bool = False,
) -> None:
    """Multi-objective optimization using Derringer-Suich desirability functions.

    For each response, computes an individual desirability d_i in [0, 1].
    Combines them into an overall desirability D via weighted geometric mean.
    Finds the factor settings that maximize D.
    """
    import numpy as np
    from .rsm import predict_runs

    results_dir = results_dir or cfg.out_directory or "results"
    all_data = _load_all_results(matrix.runs, results_dir, partial=partial)

    if len(cfg.responses) < 2:
        print("Multi-objective optimization requires at least 2 responses.")
        print("Use 'doe optimize' without --multi for single-response optimization.")
        return

    if is_mixture_operation(cfg.operation):
        _multi_objective_mixture(matrix, cfg, all_data)
        return

    # Collect all response data and fit RSM models
    response_data = {}  # resp_name -> {run_id: value}
    rsm_models = {}     # resp_name -> RSMModel
    rsm_types: dict[str, str] = {}  # resp_name -> "linear" | "quadratic"
    valid_runs_all = None

    for resp in cfg.responses:
        responses = {}
        for run in matrix.runs:
            data = all_data.get(run.run_id, {})
            if resp.name in data:
                responses[run.run_id] = float(cast("str | float", data[resp.name]))

        if not responses:
            print(f"Warning: no data for response '{resp.name}', skipping.")
            continue

        response_data[resp.name] = responses
        valid_runs = [r for r in matrix.runs if r.run_id in responses]

        if valid_runs_all is None:
            valid_runs_all = set(r.run_id for r in valid_runs)
        else:
            valid_runs_all &= set(r.run_id for r in valid_runs)

        # Fit best RSM model
        n_quad_terms = quadratic_column_count(valid_runs, matrix.factor_names, cfg.factors)

        rsm = linear_model = fit_rsm(valid_runs, responses, matrix.factor_names, cfg.factors,
                                     model_type="linear")

        if len(valid_runs) >= n_quad_terms + 1:
            try:
                rsm_quad = fit_rsm(valid_runs, responses, matrix.factor_names, cfg.factors, model_type="quadratic")
                if rsm_quad.adj_r_squared > rsm.adj_r_squared:
                    rsm = rsm_quad
            except Exception:
                pass

        rsm.response_name = resp.name
        rsm_models[resp.name] = rsm
        rsm_types[resp.name] = "linear" if rsm is linear_model else "quadratic"

    if len(response_data) < 2:
        print("Not enough responses with data for multi-objective optimization.")
        return

    # Only use runs that have data for ALL responses
    if valid_runs_all is None:  # pragma: no cover - defensive; >=2 responses in
        return  # response_data guarantees valid_runs_all was assigned already
    common_runs = [r for r in matrix.runs if r.run_id in valid_runs_all]

    # Compute desirability bounds for each response
    resp_bounds = {}
    for resp in cfg.responses:
        if resp.name not in response_data:
            continue
        values = list(response_data[resp.name].values())
        if resp.bounds:
            low, high = resp.bounds[0], resp.bounds[1]
        else:
            # Auto-compute from observed data with 5% margin
            low = min(values)
            high = max(values)
            margin = (high - low) * 0.05
            low -= margin
            high += margin
        resp_bounds[resp.name] = (low, high)

    # Individual desirability function
    def _desirability(value: float, low: float, high: float, direction: str) -> float:
        """Compute individual desirability d in [0, 1]."""
        if high == low:
            return 1.0
        if direction == "maximize":
            if value <= low:
                return 0.0
            elif value >= high:
                return 1.0
            else:
                return (value - low) / (high - low)
        else:  # minimize
            if value >= high:
                return 0.0
            elif value <= low:
                return 1.0
            else:
                return (high - value) / (high - low)

    # Evaluate overall desirability for each observed run
    run_desirabilities = []
    for run in common_runs:
        individual_d = {}
        for resp in cfg.responses:
            if resp.name not in response_data:
                continue
            val = response_data[resp.name].get(run.run_id)
            if val is None:  # pragma: no cover - defensive; common_runs is the
                continue     # intersection, so every kept response has this run
            low, high = resp_bounds[resp.name]
            d = _desirability(val, low, high, resp.optimize)
            individual_d[resp.name] = d

        # Weighted geometric mean
        if individual_d:
            total_weight = sum(resp.weight for resp in cfg.responses if resp.name in individual_d)
            if total_weight > 0 and all(d > 0 for d in individual_d.values()):
                log_d = sum(
                    resp.weight * np.log(individual_d[resp.name])
                    for resp in cfg.responses
                    if resp.name in individual_d
                )
                overall_d = np.exp(log_d / total_weight)
            elif any(d == 0 for d in individual_d.values()):
                overall_d = 0.0
            else:
                overall_d = 0.0

            run_desirabilities.append((run, overall_d, individual_d))

    if not run_desirabilities:
        print("No runs with complete data for all responses.")
        return

    # Find best run by overall desirability
    run_desirabilities.sort(key=lambda x: x[1], reverse=True)
    best_run, best_D, best_individual = run_desirabilities[0]

    # Only settings that satisfy the constraints can be recommended: the
    # best observed run that does, and below, the best grid point that does.
    # The best desirability among settings that break one is kept, to say
    # so when it is higher than the one recommended.
    feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)
    best_infeasible_D = 0.0
    no_feasible_run = False
    if feasible is not None and not feasible(best_run.factor_values):
        best_infeasible_D = best_D
        feasible_runs = [t for t in run_desirabilities if feasible(t[0].factor_values)]
        if feasible_runs:
            best_run, best_D, best_individual = feasible_runs[0]
        else:
            best_D, no_feasible_run = 0.0, True

    # Also try to find a better point using RSM models on a grid
    # Generate a grid of candidate points in coded space
    factor_map = {f.name: f for f in cfg.factors}

    def _whole(values: Any, factor: Any) -> Any:
        """A whole-number factor's grid values, rounded into its range."""
        if not is_whole_number(factor):
            return values
        return np.array([float(format_level(factor, float(v))) for v in values])

    # Build grid: for each factor, sample 11 points over its whole range,
    # lowest level to highest, in the direction its levels are written
    # (a whole-number factor's rounded, with repeats dropped).
    grid_points_per_factor = []
    for fname in matrix.factor_names:
        factor = factor_map[fname]
        if factor.type == "continuous":
            try:
                lo, hi = _grid_ends(factor)
                pts = np.linspace(lo, hi, 11)
                if is_whole_number(factor):
                    pts = np.unique(_whole(pts, factor))
                grid_points_per_factor.append(pts)
            except ValueError:
                grid_points_per_factor.append(np.array([float(l) for l in factor.levels]))
        else:
            grid_points_per_factor.append(np.array(factor.levels))

    # For manageable grid size, use meshgrid for <=3 factors, random sampling for more
    n_factors = len(matrix.factor_names)
    if n_factors <= 3:
        mesh = np.meshgrid(*grid_points_per_factor, indexing='ij')
        grid = np.column_stack([m.ravel() for m in mesh])
    else:
        # Latin hypercube-style random sampling
        n_samples = 5000
        rng = np.random.default_rng(0)  # same data, same recommendation
        grid = np.column_stack([
            rng.choice(pts, size=n_samples) if pts.dtype.kind in ('U', 'S', 'O')
            else _whole(rng.uniform(pts.min(), pts.max(), size=n_samples),
                        factor_map[fname])
            for fname, pts in zip(matrix.factor_names, grid_points_per_factor)
        ])

    # Evaluate RSM predictions at each grid point, coded and expanded as
    # each model's fit was (a factor with more than two levels coded by its
    # levels has indicator columns)
    grid_runs = [
        ExperimentRun(run_id=0, block_id=0, factor_values={
            fname: str(point[j]) for j, fname in enumerate(matrix.factor_names)
        })
        for point in grid
    ]
    grid_predictions = {
        name: predict_runs(model.coefficients, grid_runs, matrix.factor_names,
                           cfg.factors, rsm_types[name])
        for name, model in rsm_models.items()
    }

    best_grid_D = best_D
    best_grid_point: Any = None
    best_grid_individual: dict[str, float] | None = None
    best_grid_predictions: dict[str, float] | None = None

    # A surface whose squared terms are known only in total has no located
    # optimum (``optimize_surface`` refuses one): an interior grid point
    # would be where the arbitrary split of the curvature put it, so the
    # observed runs are all that can be recommended (DOE-034 F19).
    unlocated = [name for name, model in rsm_models.items() if model.curvature_df > 0]
    for i in range(0 if unlocated else len(grid)):
        point = grid[i]
        predictions = {}
        individual_d = {}

        # A response with no data was skipped above (it has no model), as
        # it is for the observed runs; it must not rule the grid out.
        for resp in cfg.responses:
            if resp.name not in rsm_models:
                continue

            pred = float(grid_predictions[resp.name][i])
            predictions[resp.name] = pred
            low, high = resp_bounds[resp.name]
            d = _desirability(pred, low, high, resp.optimize)
            individual_d[resp.name] = d

        # Overall desirability
        total_weight = sum(resp.weight for resp in cfg.responses if resp.name in individual_d)
        if total_weight > 0 and all(d > 0 for d in individual_d.values()):
            log_d = sum(
                resp.weight * np.log(individual_d[resp.name])
                for resp in cfg.responses
                if resp.name in individual_d
            )
            overall_d = np.exp(log_d / total_weight)
        else:
            overall_d = 0.0

        if overall_d > best_grid_D and feasible is not None and not feasible({
            fname: format_level(factor_map[fname], float(point[j]))
            if factor_map[fname].type == "continuous" else str(point[j])
            for j, fname in enumerate(matrix.factor_names)
        }):
            best_infeasible_D = max(best_infeasible_D, overall_d)
            continue
        if overall_d > best_grid_D:
            best_grid_D = overall_d
            best_grid_point = point
            best_grid_individual = individual_d
            best_grid_predictions = predictions

    # Print results
    print("=" * 60)
    print("MULTI-OBJECTIVE OPTIMIZATION")
    print("Method: Derringer-Suich Desirability Function")
    print("=" * 60)
    print()

    # Use grid result if better, otherwise use best observed
    if best_grid_point is not None and best_grid_individual is not None and best_grid_predictions is not None and best_grid_D > best_D:
        use_grid = True
        final_D = best_grid_D
        final_individual = best_grid_individual
        final_predictions = best_grid_predictions
    elif no_feasible_run:
        print("No observed run and no grid point satisfies the constraints: "
              "there are no settings to recommend.")
        return
    else:
        use_grid = False
        final_D = best_D
        final_individual = best_individual
        final_predictions = {
            resp.name: response_data[resp.name][best_run.run_id]
            for resp in cfg.responses
            if resp.name in response_data and best_run.run_id in response_data[resp.name]
        }

    print(f"Overall desirability: D = {final_D:.4f}")
    if best_infeasible_D > final_D:
        print(f"Note: the unconstrained optimum (D = {best_infeasible_D:.4f}) breaks "
              "a constraint; these settings are the best that satisfy every one.")
    for name in unlocated:
        print(f"Note: {name}: {rsm_models[name].curvature_note()}. The model grid "
              "is not searched; the settings are the best observed run's.")
    print()

    # Response table
    header = f"{'Response':<25} {'Weight':>6} {'Desirability':>12} {'Predicted':>12} {'Direction':>10}"
    print(header)
    print("-" * len(header))
    for resp in cfg.responses:
        if resp.name not in final_individual:
            continue
        d = final_individual[resp.name]
        pred = final_predictions.get(resp.name, 0.0)
        unit_str = f" {resp.unit}" if resp.unit else ""
        print(f"{resp.name:<25} {resp.weight:>6.1f} {d:>12.4f} {pred:>11.2f}{unit_str} {'↑' if resp.optimize == 'maximize' else '↓':>3}")
    print()

    # Recommended settings
    print("Recommended settings:")
    if use_grid and best_grid_point is not None:
        for j, fname in enumerate(matrix.factor_names):
            factor = factor_map[fname]
            val = best_grid_point[j]
            unit_str = f" {factor.unit}" if factor.unit else ""
            if factor.type == "continuous" and is_whole_number(factor):
                print(f"  {fname} = {format_level(factor, float(val))}{unit_str}")
            elif factor.type == "continuous":
                print(f"  {fname} = {float(val):.4g}{unit_str}")
            else:
                print(f"  {fname} = {val}{unit_str}")
        print(f"  (from RSM model prediction)")
    else:
        for fname in matrix.factor_names:
            factor = factor_map[fname]
            unit_str = f" {factor.unit}" if factor.unit else ""
            print(f"  {fname} = {best_run.factor_values[fname]}{unit_str}")
        print(f"  (from observed run #{best_run.run_id})")
    print()

    # Trade-off summary
    print("Trade-off summary:")
    for resp in cfg.responses:
        if resp.name not in response_data:
            continue
        values = list(response_data[resp.name].values())
        pred = final_predictions.get(resp.name, 0.0) if final_predictions is not None else 0.0
        if resp.optimize == "maximize":
            best_obs = max(values)
            sacrifice = best_obs - pred
            print(f"  {resp.name}: {pred:.2f} (best observed: {best_obs:.2f}, sacrifice: {sacrifice:+.2f})")
        else:
            best_obs = min(values)
            sacrifice = pred - best_obs
            print(f"  {resp.name}: {pred:.2f} (best observed: {best_obs:.2f}, sacrifice: {sacrifice:+.2f})")
    print()

    # RSM model quality
    print("Model quality:")
    for resp in cfg.responses:
        if resp.name in rsm_models:
            m = rsm_models[resp.name]
            model_type = "quadratic" if any("^2" in k for k in m.coefficients) else "linear"
            print(f"  {resp.name}: R² = {m.r_squared:.4f} ({model_type})")
    print()

    # Top 3 runs by desirability
    print("Top 3 observed runs by overall desirability:")
    for rank, (run, d_val, ind_d) in enumerate(run_desirabilities[:3], 1):
        factors_str = ", ".join(f"{fn}={run.factor_values[fn]}" for fn in matrix.factor_names)
        print(f"  {rank}. Run #{run.run_id} (D={d_val:.4f}): {factors_str}")


def _simplex_lattice(q: int, m: int) -> list[tuple[int, ...]]:
    """Every way to share *m* steps among *q* components: the {q, m} simplex
    lattice, as step counts (divide by *m* for the proportions)."""
    if q == 1:
        return [(m,)]
    return [(k,) + rest for k in range(m, -1, -1) for rest in _simplex_lattice(q - 1, m - k)]


def _lattice_steps(q: int, limit: int = 20000) -> int:
    """The finest lattice step 1/m (m at most 100) with no more than *limit*
    points, C(m + q - 1, q - 1)."""
    from math import comb
    m = 100
    while m > 1 and comb(m + q - 1, q - 1) > limit:
        m -= 1
    return m


def _multi_objective_mixture(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    all_data: dict[int, dict[str, Any]],
) -> None:
    """``doe optimize --multi`` for a mixture design.

    The same Derringer-Suich desirability as ``multi_objective``, but each
    response is predicted by its Scheffé model and the candidates are the
    points of a fine simplex lattice (every component >= 0, proportions
    adding to 1), not a grid over the box of the components' ranges.
    """
    import numpy as np

    names = matrix.factor_names
    factor_map = {f.name: f for f in cfg.factors}
    lows, spans = component_span([factor_map[n] for n in names])

    response_data: dict[str, dict[int, float]] = {}
    models = {}
    for resp in cfg.responses:
        values = {run.run_id: float(cast("str | float", all_data[run.run_id][resp.name]))
                  for run in matrix.runs if resp.name in all_data.get(run.run_id, {})}
        valid = [r for r in matrix.runs if r.run_id in values]
        model = fit_scheffe(valid, values, names, response_name=resp.name,
                            model_form=scheffe_form(len(names), len(valid)))
        if model is None or not model.terms:
            print(f"Warning: no Scheffé model for response '{resp.name}', skipping.")
            continue
        if model.not_estimable:
            print(f"Warning: response '{resp.name}': "
                  f"{', '.join(model.not_estimable)} cannot be estimated from these "
                  "runs, so its model cannot rank the blends; skipping.")
            continue
        response_data[resp.name] = values
        models[resp.name] = model
    used = [r for r in cfg.responses if r.name in models]
    if len(used) < 2:
        print("Not enough responses with data for multi-objective optimization.")
        return

    bounds: dict[str, tuple[float, float]] = {}
    for resp in used:
        if resp.bounds:
            bounds[resp.name] = (resp.bounds[0], resp.bounds[1])
        else:
            observed = list(response_data[resp.name].values())
            margin = (max(observed) - min(observed)) * 0.05
            bounds[resp.name] = (min(observed) - margin, max(observed) + margin)

    def overall(predicted: dict[str, float]) -> tuple[float, dict[str, float]]:
        """The overall desirability D and each response's d."""
        individual = {}
        for resp in used:
            low, high = bounds[resp.name]
            if high == low:
                d = 1.0
            elif resp.optimize == "maximize":
                d = (predicted[resp.name] - low) / (high - low)
            else:
                d = (high - predicted[resp.name]) / (high - low)
            individual[resp.name] = min(1.0, max(0.0, d))
        if min(individual.values()) <= 0.0:
            return 0.0, individual
        weight = sum(r.weight for r in used)
        log_d = sum(r.weight * np.log(individual[r.name]) for r in used)
        return float(np.exp(log_d / weight)), individual

    coefficients = {r.name: np.array([t.coefficient for t in models[r.name].terms])
                    for r in used}
    # Only lattice points that satisfy the constraints can be recommended;
    # the best desirability among those that break one is kept, to say so
    # when it is higher than the one recommended (as multi_objective does).
    feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)
    best_infeasible_d = 0.0
    m, points = _mixture_lattice(names, cfg)
    best: tuple[float, dict[str, float], dict[str, float], Any] | None = None
    for shares, settings in points:
        x = [settings[n] for n in names]
        predicted = {r.name: float(scheffe_row(x, models[r.name].model_form)
                                   @ coefficients[r.name]) for r in used}
        d_value, individual = overall(predicted)
        if feasible is not None and not feasible(_as_levels(settings)):
            best_infeasible_d = max(best_infeasible_d, d_value)
            continue
        if best is None or d_value > best[0]:
            best = (d_value, individual, predicted, shares)
    if best is None:
        print("No point of the simplex lattice satisfies the constraints: "
              "there are no settings to recommend.")
        return
    final_d, final_individual, final_predicted, final_shares = best

    print("=" * 60)
    print("MULTI-OBJECTIVE OPTIMIZATION (mixture)")
    print("Method: Derringer-Suich Desirability Function, Scheffé models,")
    print(f"        searched over a simplex lattice of step 1/{m}")
    print("=" * 60)
    print()
    print(f"Overall desirability: D = {final_d:.4f}")
    if best_infeasible_d > final_d:
        print(f"Note: the unconstrained optimum (D = {best_infeasible_d:.4f}) breaks "
              "a constraint; these settings are the best that satisfy every one.")
    print()
    header = f"{'Response':<25} {'Weight':>6} {'Desirability':>12} {'Predicted':>12} {'Direction':>10}"
    print(header)
    print("-" * len(header))
    for resp in used:
        unit_str = f" {resp.unit}" if resp.unit else ""
        print(f"{resp.name:<25} {resp.weight:>6.1f} {final_individual[resp.name]:>12.4f} "
              f"{final_predicted[resp.name]:>11.2f}{unit_str} "
              f"{'↑' if resp.optimize == 'maximize' else '↓':>3}")
    print()
    print("Recommended settings (every component >= 0, proportions adding to 1):")
    for j, fname in enumerate(names):
        unit = factor_map[fname].unit
        unit_str = f" {unit}" if unit else ""
        value = float(lows[j] + spans[j] * final_shares[j])
        print(f"  {fname} = {value:.6g}{unit_str}   (proportion {final_shares[j]:.4f})")
    print("  (from the Scheffé models' predictions)")
    print()
    print("Model quality:")
    for resp in used:
        model = models[resp.name]
        fit = (f"R² = {model.r_squared:.4f}" if model.n_observations > model.n_parameters
               else "saturated")
        print(f"  {resp.name}: {fit} (Scheffé {model.model_form})")
    print()
