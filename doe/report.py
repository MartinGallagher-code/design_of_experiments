# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Generate self-contained interactive HTML report from DOE results."""

from __future__ import annotations

import base64
import html
import os
from datetime import datetime
from typing import TypedDict

from .models import (
    DesignMatrix,
    DOEConfig,
    AnalysisReport,
    AliasStructure,
    ModelAdequacy,
    StationaryPoint,
    AchievedPower,
    CrossValidation,
    AliasEntry,
    LenthAnalysis,
    SignalToNoise,
    OrdinalTrendResult,
    KneePointResult,
)
from .analysis import analyze, _load_all_results, _compute_main_effects, _response_values
from .mixture import is_mixture_operation
from .models import ExperimentRun
from .optimize import (
    lack_of_fit_p, mixture_optimum, model_quality, quadratic_column_count,
    scheffe_lack_of_fit_p,
)
from .constraints import feasibility_check
from .rsm import fit_rsm


class _MixtureRecord(TypedDict):
    """A mixture response's Scheffé model and its optimum on the simplex
    (``optimize.mixture_optimum``). ``fitted`` is False when no model could
    be fitted, and the other fields are then empty."""
    fitted: bool
    model_form: str
    saturated: bool
    r2: float
    adj_r2: float
    coefficients: list[tuple[str, float]]
    settings: dict[str, float]
    proportions: dict[str, float]
    predicted_value: float
    quality: str
    not_estimable: list[str]   # terms the runs cannot estimate: no optimum then


class _OptimizationBase(TypedDict):
    """What every response's optimization record has."""
    response_name: str
    direction: str
    unit: str
    best_run_id: int
    best_settings: dict[str, str]
    best_value: float
    mixture: _MixtureRecord | None   # set for a mixture design, None otherwise


class _OptimizationRecord(_OptimizationBase, total=False):
    """Structured optimization result for a single response. The response
    surface fields are absent for a mixture, which has ``mixture`` instead."""
    linear_r2: float
    linear_adj_r2: float
    linear_coeffs: dict[str, float]
    quad_r2: float | None
    quad_adj_r2: float | None
    quad_coeffs: dict[str, float] | None
    best_model_label: str
    predicted_optimum: dict[str, str]
    predicted_value: float
    quality: str
    importance: list[tuple[str, float, float]]


def generate_report(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    results_dir: str | None = None,
    output_path: str = "report.html",
    partial: bool = False,
    filter_factors: list[str] | None = None,
    include_paths: list[str] | None = None,
    no_plots: bool = False,
    exclude_run_ids: list[int] | None = None,
    fit_rsm: bool = True,
    cv_folds: int | None = None,
    detect_knee: bool = False,
) -> str:
    """Run analysis and generate a self-contained HTML report.

    Parameters
    ----------
    matrix : DesignMatrix
        The experiment design matrix.
    cfg : DOEConfig
        The experiment configuration.
    results_dir : str | None
        Directory containing run result JSON files.  Falls back to
        ``cfg.out_directory`` or ``"results"`` when *None*.
    output_path : str
        Path for the generated HTML file.
    partial : bool
        When True, skip missing result files and analyze only completed runs.
    filter_factors : list[str] | None
        When provided, restrict analysis to only the named factor(s).
    no_plots : bool
        When True, draw no plots and embed none (``doe analyze --no-plots``).
    exclude_run_ids, fit_rsm, cv_folds
        Passed to :func:`doe.analysis.analyze`, as ``doe analyze``'s
        ``--filter-runs``, ``--no-rsm`` and ``--cv-folds`` set them; the
        excluded runs are left out of the optimisation section too.
    detect_knee : bool
        When True, look for knee points too and show those found
        (``doe analyze --knee``).

    Returns
    -------
    str
        The *output_path* that was written.
    """
    results_dir_resolved = results_dir or cfg.out_directory or "results"
    report = analyze(matrix, cfg, results_dir=results_dir, no_plots=no_plots, partial=partial,
                     filter_factors=filter_factors, exclude_run_ids=exclude_run_ids,
                     fit_rsm=fit_rsm, cv_folds=cv_folds, detect_knee=detect_knee)

    # --- Encode plot images as base64 data URIs ---
    pareto_images: dict[str, str] = {}
    for resp_name, path in report.pareto_chart_paths.items():
        pareto_images[resp_name] = _encode_image(path)

    effects_images: dict[str, str] = {}
    for resp_name, path in report.effects_plot_paths.items():
        effects_images[resp_name] = _encode_image(path)

    # --- Collect RSM surface plot images ---
    rsm_images: dict[str, list[tuple[str, str]]] = {}  # resp_name -> [(label, data_uri)]
    processed_dir = cfg.processed_directory or results_dir_resolved
    # None for a mixture (analyze draws none), so an older run's files left
    # in the directory are not shown either.
    if (not no_plots and os.path.isdir(processed_dir)
            and not is_mixture_operation(cfg.operation)):
        import glob as _glob
        for resp in cfg.responses:
            safe = resp.name.replace("/", "_").replace(" ", "_")
            rsm_files = sorted(_glob.glob(os.path.join(processed_dir, f"rsm_{safe}_*.png")))
            if rsm_files:
                rsm_images[resp.name] = []
                for rsm_path in rsm_files:
                    fname = os.path.basename(rsm_path).replace(".png", "")
                    # Extract label from filename like rsm_yield_temperature_vs_pressure
                    parts = fname.split("_", 2)
                    label = parts[2].replace("_vs_", " vs ").replace("_", " ") if len(parts) >= 3 else fname
                    rsm_images[resp.name].append((label, _encode_image(rsm_path)))

    # --- Run optimization analysis ---
    excluded = set(exclude_run_ids or [])
    opt_matrix = matrix
    if excluded:
        opt_matrix = DesignMatrix(
            runs=[r for r in matrix.runs if r.run_id not in excluded],
            factor_names=matrix.factor_names,
            operation=matrix.operation,
            metadata=matrix.metadata,
        )
    optimization_data = _run_optimization(opt_matrix, cfg, results_dir_resolved, partial=partial)

    # --- Build HTML sections ---
    plan_name = html.escape(str(cfg.metadata.get("name", "Unnamed Experiment")))
    plan_desc = html.escape(str(cfg.metadata.get("description", "")))
    timestamp = html.escape(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    header_html = _build_header(plan_name, plan_desc, timestamp, partial=partial,
                                excluded_run_ids=sorted(excluded))
    design_summary_html = _build_design_summary(matrix, cfg)
    normal_images: dict[str, str] = {}
    for resp_name, path in report.normal_plot_paths.items():
        if os.path.exists(path):
            normal_images[resp_name] = _encode_image(path)

    half_normal_images: dict[str, str] = {}
    for resp_name, path in report.half_normal_plot_paths.items():
        if os.path.exists(path):
            half_normal_images[resp_name] = _encode_image(path)

    diagnostics_images: dict[str, str] = {}
    for resp_name, path in report.diagnostics_plot_paths.items():
        if os.path.exists(path):
            diagnostics_images[resp_name] = _encode_image(path)

    knee_images = {key: _encode_image(path)
                   for key, path in report.knee_point_plot_paths.items()}

    results_html = _build_results(report, pareto_images, effects_images, rsm_images,
                                  normal_images, half_normal_images, diagnostics_images,
                                  knee_images)
    optimization_html = _build_optimization(optimization_data, cfg)
    design_matrix_html = _build_design_matrix(matrix)
    alias_structure_html = _build_alias_structure(report.alias_structure)
    toc_html = _build_table_of_contents(report, cfg)
    footer_html = _build_footer()

    extras_html = _build_extras_section(include_paths)

    page = _HTML_TEMPLATE.format(
        title=plan_name,
        css=_CSS,
        header=header_html,
        toc=toc_html,
        design_summary=design_summary_html,
        alias_structure=alias_structure_html,
        results=results_html,
        optimization=optimization_html,
        extras=extras_html,
        design_matrix=design_matrix_html,
        footer=footer_html,
    )

    # The report's directory may not exist yet: 'analyze --no-plots' writes
    # no plots there first (DOE-033).
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        fh.write(page)

    print(f"HTML report written to: {output_path}")
    return output_path


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _encode_image(path: str) -> str:
    """Read a PNG file and return a base64 data URI string."""
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")
    return f"data:image/png;base64,{data}"


def _build_header(name: str, description: str, timestamp: str, partial: bool = False,
                  excluded_run_ids: list[int] | None = None) -> str:
    desc_block = f'<p class="description">{description}</p>' if description else ""
    partial_block = (
        '  <p style="color: #b8860b; font-weight: bold; margin-top: 8px;">'
        'Note: This is a partial analysis based on incomplete experiment data.</p>\n'
    ) if partial else ""
    if excluded_run_ids:
        partial_block += (
            '  <p style="color: #b8860b; font-weight: bold; margin-top: 8px;">'
            'Note: run IDs excluded from the analysis: '
            f'{html.escape(", ".join(str(i) for i in excluded_run_ids))}.</p>\n'
        )
    return (
        f'<header>\n'
        f'  <h1>{name}</h1>\n'
        f'  {desc_block}\n'
        f'  <p class="timestamp">Generated: {timestamp}</p>\n'
        f'{partial_block}'
        f'</header>\n'
    )


def _build_design_summary(matrix: DesignMatrix, cfg: DOEConfig) -> str:
    op = html.escape(matrix.operation)
    n_factors = matrix.metadata.get("n_factors", len(matrix.factor_names))
    n_runs = matrix.metadata.get("n_total_runs", len(matrix.runs))
    n_blocks = matrix.metadata.get("n_blocks", 1)

    factor_rows = ""
    for f in cfg.factors:
        fname = html.escape(f.name)
        ftype = html.escape(f.type)
        flevels = html.escape(", ".join(f.levels))
        funit = html.escape(f.unit) if f.unit else "&mdash;"
        fdesc = html.escape(f.description) if f.description else "&mdash;"
        factor_rows += (
            f"      <tr>"
            f"<td>{fname}</td>"
            f"<td>{ftype}</td>"
            f"<td class=\"mono\">{flevels}</td>"
            f"<td>{funit}</td>"
            f"<td>{fdesc}</td>"
            f"</tr>\n"
        )

    response_rows = ""
    for r in cfg.responses:
        rname = html.escape(r.name)
        rgoal = html.escape(r.optimize)
        runit = html.escape(r.unit) if r.unit else "&mdash;"
        rdesc = html.escape(r.description) if r.description else "&mdash;"
        response_rows += (
            f"      <tr>"
            f"<td>{rname}</td>"
            f"<td>{rgoal}</td>"
            f"<td>{runit}</td>"
            f"<td>{rdesc}</td>"
            f"</tr>\n"
        )

    return (
        '<details open id="design-summary">\n'
        '  <summary><h2>Design Summary</h2></summary>\n'
        '  <div class="section-body">\n'
        '  <table class="info-table">\n'
        f'    <tr><th>Operation</th><td>{op}</td></tr>\n'
        f'    <tr><th>Factors</th><td>{n_factors}</td></tr>\n'
        f'    <tr><th>Total Runs</th><td class="mono">{n_runs}</td></tr>\n'
        f'    <tr><th>Blocks</th><td class="mono">{n_blocks}</td></tr>\n'
        '  </table>\n'
        '  <h3>Factor Details</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Name</th><th>Type</th><th>Levels</th><th>Unit</th>'
        '<th>Description</th></tr></thead>\n'
        '    <tbody>\n'
        f'{factor_rows}'
        '    </tbody>\n'
        '  </table>\n'
        '  <h3>Responses</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Name</th><th>Goal</th><th>Unit</th>'
        '<th>Description</th></tr></thead>\n'
        '    <tbody>\n'
        f'{response_rows}'
        '    </tbody>\n'
        '  </table>\n'
        '  </div>\n'
        '</details>\n'
    )


def _run_optimization(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    results_dir: str,
    partial: bool = False,
) -> list[_OptimizationRecord]:
    """Run optimization analysis and return structured data."""
    all_data = _load_all_results(matrix.runs, results_dir, partial=partial)
    results: list[_OptimizationRecord] = []

    for resp in cfg.responses:
        responses = _response_values(matrix.runs, all_data, resp.name, results_dir)
        if not responses:
            continue

        valid_runs = [r for r in matrix.runs if r.run_id in responses]
        direction = resp.optimize or "maximize"

        # Best observed run
        if direction == "minimize":
            best_run = min(valid_runs, key=lambda r: responses[r.run_id])
        else:
            best_run = max(valid_runs, key=lambda r: responses[r.run_id])

        best_settings = {fname: best_run.factor_values[fname] for fname in matrix.factor_names}
        best_value = responses[best_run.run_id]

        if is_mixture_operation(cfg.operation):
            results.append({
                "response_name": resp.name,
                "direction": direction,
                "unit": resp.unit or "",
                "best_run_id": best_run.run_id,
                "best_settings": best_settings,
                "best_value": best_value,
                "mixture": _mixture_record(valid_runs, responses, matrix, cfg,
                                           resp.name, direction),
            })
            continue

        # RSM models
        feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)
        rsm_linear = fit_rsm(valid_runs, responses, matrix.factor_names, cfg.factors,
                             model_type="linear", direction=direction, feasible=feasible)
        rsm_quad = None
        n_quad_terms = quadratic_column_count(valid_runs, matrix.factor_names, cfg.factors)
        if len(valid_runs) >= n_quad_terms + 1:
            try:
                rsm_quad = fit_rsm(valid_runs, responses, matrix.factor_names, cfg.factors,
                                   model_type="quadratic", direction=direction,
                                   feasible=feasible)
            except Exception:
                pass

        best_model = rsm_quad if (rsm_quad and rsm_quad.adj_r_squared > rsm_linear.adj_r_squared) else rsm_linear
        model_label = "quadratic" if best_model is rsm_quad else "linear"

        # Factor importance
        effects = _compute_main_effects(valid_runs, responses, matrix.factor_names, cfg.factors)
        total_abs = sum(abs(e.main_effect) for e in effects) or 1.0
        importance = [(e.factor_name, e.main_effect, abs(e.main_effect) / total_abs * 100) for e in effects]

        # Model quality: R², overridden by significant lack of fit
        lof_p = lack_of_fit_p(best_model, valid_runs, responses, matrix.factor_names)
        quality = model_quality(best_model.r_squared, lof_p)

        results.append({
            "response_name": resp.name,
            "direction": direction,
            "unit": resp.unit or "",
            "best_run_id": best_run.run_id,
            "best_settings": best_settings,
            "best_value": best_value,
            "mixture": None,
            "linear_r2": rsm_linear.r_squared,
            "linear_adj_r2": rsm_linear.adj_r_squared,
            "linear_coeffs": rsm_linear.coefficients,
            "quad_r2": rsm_quad.r_squared if rsm_quad else None,
            "quad_adj_r2": rsm_quad.adj_r_squared if rsm_quad else None,
            "quad_coeffs": rsm_quad.reported_coefficients() if rsm_quad else None,
            "best_model_label": model_label,
            "predicted_optimum": best_model.predicted_optimum,
            "predicted_value": best_model.predicted_value,
            "quality": quality,
            "importance": importance,
        })

    return results


def _mixture_record(
    valid_runs: list[ExperimentRun],
    responses: dict[int, float],
    matrix: DesignMatrix,
    cfg: DOEConfig,
    response_name: str,
    direction: str,
) -> _MixtureRecord:
    """The Scheffé model and simplex optimum ``doe optimize`` reports."""
    found = mixture_optimum(valid_runs, responses, matrix.factor_names, cfg.factors,
                            response_name, direction)
    if found is None:
        return {"fitted": False, "model_form": "", "saturated": False,
                "r2": float("nan"), "adj_r2": float("nan"), "coefficients": [],
                "settings": {}, "proportions": {}, "predicted_value": float("nan"),
                "quality": "", "not_estimable": []}
    model, opt = found
    saturated = model.n_observations <= model.n_parameters
    if opt is None:
        # A term the runs cannot estimate leaves no optimum (DOE-034 F25).
        return {"fitted": False, "model_form": model.model_form, "saturated": saturated,
                "r2": model.r_squared, "adj_r2": model.adj_r_squared,
                "coefficients": [], "settings": {}, "proportions": {},
                "predicted_value": float("nan"), "quality": "",
                "not_estimable": list(model.not_estimable)}
    return {
        "fitted": True,
        "model_form": model.model_form,
        "saturated": saturated,
        "r2": model.r_squared,
        "adj_r2": model.adj_r_squared,
        "coefficients": [(t.label, t.coefficient) for t in model.terms],
        "settings": opt.settings,
        "proportions": dict(zip(model.component_names, opt.proportions)),
        "predicted_value": opt.predicted_value,
        "not_estimable": [],
        "quality": "" if saturated else model_quality(
            model.r_squared,
            scheffe_lack_of_fit_p(model, valid_runs, responses, matrix.factor_names)),
    }


def _mixture_optimization_html(mix: _MixtureRecord) -> str:
    """The Scheffé model and its simplex optimum, for a mixture response."""
    if mix["not_estimable"]:
        return (f'  <p class="muted">{html.escape(", ".join(mix["not_estimable"]))} '
                'cannot be estimated from these runs (no run varies it on its own), '
                'so there is no predicted optimum.</p>\n')
    if not mix["fitted"]:
        return ('  <p class="muted">No Scheff&eacute; model could be fitted to these '
                'runs, so there is no predicted optimum.</p>\n')
    if mix["saturated"]:
        fit = "saturated: no run is left to judge the fit"
    else:
        fit = f'R&sup2; = {mix["r2"]:.4f}, Adj R&sup2; = {mix["adj_r2"]:.4f}'
    coeff_rows = "".join(
        f'      <tr><td>{html.escape(label)}</td><td class="mono">'
        f'{"+" if coef >= 0 else ""}{coef:.4f}</td></tr>\n'
        for label, coef in mix["coefficients"]
    )
    opt_rows = "".join(
        f'      <tr><td>{html.escape(name)}</td><td class="mono">{value:.6g} '
        f'(proportion {mix["proportions"][name]:.4f})</td></tr>\n'
        for name, value in mix["settings"].items()
    )
    quality = (f'  <p class="muted">{html.escape(mix["quality"])}</p>\n'
               if mix["quality"] else "")
    return (
        f'  <h3>Scheff&eacute; Model ({html.escape(mix["model_form"])}, {fit})</h3>\n'
        f'  <table class="data-table">\n'
        f'    <thead><tr><th>Term</th><th>Coefficient</th></tr></thead>\n'
        f'    <tbody>\n'
        f'{coeff_rows}'
        f'    </tbody>\n'
        f'  </table>\n'
        f'  <h3>Mixture Optimum</h3>\n'
        f'  <p class="muted">Searched over the simplex: every component &ge; 0, '
        f'proportions adding to 1.</p>\n'
        f'  <table class="info-table">\n'
        f'{opt_rows}'
        f'      <tr><td><strong>Predicted Value</strong></td><td class="mono"><strong>'
        f'{mix["predicted_value"]:.4f}</strong></td></tr>\n'
        f'  </table>\n'
        f'{quality}'
    )


def _build_optimization(opt_data: list[_OptimizationRecord], cfg: DOEConfig) -> str:
    if not opt_data:
        return ""

    sections = []
    for opt in opt_data:
        safe_name = html.escape(opt["response_name"])
        direction = html.escape(opt["direction"])
        unit = f' ({html.escape(opt["unit"])})' if opt["unit"] else ""

        # Best observed run
        settings_rows = "".join(
            f'      <tr><td>{html.escape(k)}</td><td class="mono">{html.escape(str(v))}</td></tr>\n'
            for k, v in opt["best_settings"].items()
        )
        best_html = (
            f'  <h3>Best Observed Run (#{opt["best_run_id"]})</h3>\n'
            f'  <table class="info-table">\n'
            f'{settings_rows}'
            f'      <tr><td><strong>Value</strong></td><td class="mono"><strong>{opt["best_value"]:.4f}</strong></td></tr>\n'
            f'  </table>\n'
        )

        mixture = opt["mixture"]
        if mixture is not None:
            sections.append(
                f'<details open id="optimization-{_anchor_id(opt["response_name"])}">\n'
                f'  <summary><h2>Optimization: {safe_name}{unit} ({direction})</h2></summary>\n'
                f'  <div class="section-body">\n'
                f'{best_html}'
                f'{_mixture_optimization_html(mixture)}'
                f'  </div>\n'
                f'</details>\n'
            )
            continue

        # RSM model coefficients (best model)
        coeffs = opt["quad_coeffs"] if opt["best_model_label"] == "quadratic" and opt["quad_coeffs"] is not None else opt["linear_coeffs"]
        r2 = opt["quad_r2"] if opt["best_model_label"] == "quadratic" else opt["linear_r2"]
        adj_r2 = opt["quad_adj_r2"] if opt["best_model_label"] == "quadratic" else opt["linear_adj_r2"]

        coeff_rows = ""
        for name, coef in coeffs.items():
            sign = "+" if coef >= 0 else ""
            coeff_rows += f'      <tr><td>{html.escape(name)}</td><td class="mono">{sign}{coef:.4f}</td></tr>\n'

        model_html = (
            f'  <h3>RSM Model ({html.escape(opt["best_model_label"])}, R&sup2; = {r2:.4f}, Adj R&sup2; = {adj_r2:.4f})</h3>\n'
            f'  <table class="data-table">\n'
            f'    <thead><tr><th>Term</th><th>Coefficient</th></tr></thead>\n'
            f'    <tbody>\n'
            f'{coeff_rows}'
            f'    </tbody>\n'
            f'  </table>\n'
        )

        # Predicted optimum
        pred_rows = "".join(
            f'      <tr><td>{html.escape(k)}</td><td class="mono">{html.escape(str(v))}</td></tr>\n'
            for k, v in opt["predicted_optimum"].items()
        )
        if opt["predicted_optimum"]:
            pred_table = (
                f'  <table class="info-table">\n'
                f'{pred_rows}'
                f'      <tr><td><strong>Predicted Value</strong></td><td class="mono"><strong>{opt["predicted_value"]:.4f}</strong></td></tr>\n'
                f'  </table>\n'
            )
        else:
            pred_table = '  <p>No observed run satisfies every constraint.</p>\n'
        pred_html = (
            f'  <h3>Predicted Optimum</h3>\n'
            f'{pred_table}'
            f'  <p class="muted">{html.escape(opt["quality"])}</p>\n'
        )

        # Factor importance
        imp_rows = ""
        for i, (fname, effect, pct) in enumerate(opt["importance"], 1):
            imp_rows += (
                f'      <tr><td class="mono">{i}</td><td>{html.escape(fname)}</td>'
                f'<td class="mono">{effect:.2f}</td><td class="mono">{pct:.1f}%</td></tr>\n'
            )
        imp_html = (
            '  <h3>Factor Importance Ranking</h3>\n'
            '  <table class="data-table">\n'
            '    <thead><tr><th>#</th><th>Factor</th><th>Effect</th><th>Contribution</th></tr></thead>\n'
            '    <tbody>\n'
            f'{imp_rows}'
            '    </tbody>\n'
            '  </table>\n'
        )

        sections.append(
            f'<details open id="optimization-{_anchor_id(opt["response_name"])}">\n'
            f'  <summary><h2>Optimization: {safe_name}{unit} ({direction})</h2></summary>\n'
            f'  <div class="section-body">\n'
            f'{best_html}'
            f'{model_html}'
            f'{pred_html}'
            f'{imp_html}'
            f'  </div>\n'
            f'</details>\n'
        )

    return "\n".join(sections)


def _build_results(
    report: AnalysisReport,
    pareto_images: dict[str, str],
    effects_images: dict[str, str],
    rsm_images: dict[str, list[tuple[str, str]]] | None = None,
    normal_images: dict[str, str] | None = None,
    half_normal_images: dict[str, str] | None = None,
    diagnostics_images: dict[str, str] | None = None,
    knee_images: dict[str, str] | None = None,
) -> str:
    if not report.results_by_response:
        return '<p class="muted">No analysis results available.</p>\n'

    sections = []
    for resp_name, analysis in report.results_by_response.items():
        safe_name = html.escape(resp_name)

        # --- Main effects table ---
        effect_rows = ""
        for e in analysis.effects:
            ci_str = f"{e.ci_low:.4f} &ndash; {e.ci_high:.4f}" if (e.ci_low or e.ci_high) else "&mdash;"
            se_str = f"{e.std_error:.4f}" if e.std_error is not None else "&mdash;"
            effect_rows += (
                f"      <tr>"
                f"<td>{html.escape(e.factor_name)}</td>"
                f"<td class=\"mono\">{e.main_effect:.4f}</td>"
                f"<td class=\"mono\">{se_str}</td>"
                f"<td class=\"mono\">{ci_str}</td>"
                f"<td class=\"mono\">{e.pct_contribution:.1f}%</td>"
                f"</tr>\n"
            )

        main_effects_html = (
            '  <h3>Main Effects</h3>\n'
            '  <table class="data-table">\n'
            '    <thead><tr><th>Factor</th><th>Effect</th><th>Std Error</th>'
            '<th>95% CI</th><th>% Contribution</th></tr></thead>\n'
            '    <tbody>\n'
            f'{effect_rows}'
            '    </tbody>\n'
            '  </table>\n'
        )

        # --- ANOVA table ---
        anova_html = ""
        if analysis.anova_table:
            anova = analysis.anova_table
            anova_rows_html = ""
            for row in anova.rows:
                f_str = f"{row.f_value:.3f}" if row.f_value is not None else "&mdash;"
                p_str = f"{row.p_value:.4f}" if row.p_value is not None else "&mdash;"
                # Highlight significant terms
                sig_class = ""
                if row.p_value is not None and row.p_value < 0.05:
                    sig_class = ' style="font-weight:bold;"'
                anova_rows_html += (
                    f'      <tr{sig_class}>'
                    f'<td>{html.escape(row.source)}</td>'
                    f'<td class="mono">{row.df}</td>'
                    f'<td class="mono">{row.ss:.4f}</td>'
                    f'<td class="mono">{row.ms:.4f}</td>'
                    f'<td class="mono">{f_str}</td>'
                    f'<td class="mono">{p_str}</td>'
                    f'</tr>\n'
                )
            # Error rows
            if anova.lack_of_fit_row:
                lof = anova.lack_of_fit_row
                f_str = f"{lof.f_value:.3f}" if lof.f_value is not None else "&mdash;"
                p_str = f"{lof.p_value:.4f}" if lof.p_value is not None else "&mdash;"
                anova_rows_html += (
                    f'      <tr><td>{html.escape(lof.source)}</td>'
                    f'<td class="mono">{lof.df}</td><td class="mono">{lof.ss:.4f}</td>'
                    f'<td class="mono">{lof.ms:.4f}</td><td class="mono">{f_str}</td>'
                    f'<td class="mono">{p_str}</td></tr>\n'
                )
            if anova.pure_error_row:
                pe = anova.pure_error_row
                anova_rows_html += (
                    f'      <tr><td>{html.escape(pe.source)}</td>'
                    f'<td class="mono">{pe.df}</td><td class="mono">{pe.ss:.4f}</td>'
                    f'<td class="mono">{pe.ms:.4f}</td><td class="mono">&mdash;</td>'
                    f'<td class="mono">&mdash;</td></tr>\n'
                )
            # With replicates the Error row is the Pure Error row: show it
            # once, so the SS column adds up to the Total.
            if anova.error_row and anova.error_method != "replicates":
                err = anova.error_row
                anova_rows_html += (
                    f'      <tr><td>{html.escape(err.source)}</td>'
                    f'<td class="mono">{err.df}</td><td class="mono">{err.ss:.4f}</td>'
                    f'<td class="mono">{err.ms:.4f}</td><td class="mono">&mdash;</td>'
                    f'<td class="mono">&mdash;</td></tr>\n'
                )
            if anova.total_row:
                tot = anova.total_row
                anova_rows_html += (
                    f'      <tr style="border-top:2px solid var(--border);"><td><strong>{html.escape(tot.source)}</strong></td>'
                    f'<td class="mono"><strong>{tot.df}</strong></td><td class="mono"><strong>{tot.ss:.4f}</strong></td>'
                    f'<td class="mono"><strong>{tot.ms:.4f}</strong></td><td class="mono">&mdash;</td>'
                    f'<td class="mono">&mdash;</td></tr>\n'
                )
            note = ""
            if anova.aliased_terms:
                note += (
                    '  <p class="muted">Not separately estimable (aliased with '
                    'terms above): '
                    + html.escape(", ".join(anova.aliased_terms)) + '</p>\n'
                )
            if anova.error_method == "lenth":
                note += (
                    '  <p class="muted">Saturated design: no residual degrees '
                    'of freedom, so no F tests.</p>\n'
                )
                if anova.lenth:
                    note += _lenth_html(anova.lenth)
            anova_html = (
                '  <h3>ANOVA</h3>\n'
                '  <table class="data-table">\n'
                '    <thead><tr><th>Source</th><th>DF</th><th>SS</th>'
                '<th>MS</th><th>F</th><th>p-value</th></tr></thead>\n'
                '    <tbody>\n'
                f'{anova_rows_html}'
                '    </tbody>\n'
                '  </table>\n'
                f'{note}'
            )

        # --- Interaction effects table ---
        interaction_html = ""
        if analysis.interactions:
            ix_rows = ""
            for ix in analysis.interactions:
                ix_rows += (
                    f"      <tr>"
                    f"<td>{html.escape(ix.factor_a)}</td>"
                    f"<td>{html.escape(ix.factor_b)}</td>"
                    f"<td class=\"mono\">{ix.interaction_effect:.4f}</td>"
                    f"<td class=\"mono\">{ix.pct_contribution:.1f}%</td>"
                    f"</tr>\n"
                )
            interaction_html = (
                '  <h3>Interaction Effects</h3>\n'
                '  <table class="data-table">\n'
                '    <thead><tr><th>Factor A</th><th>Factor B</th>'
                '<th>Interaction</th><th>% Contribution</th></tr></thead>\n'
                '    <tbody>\n'
                f'{ix_rows}'
                '    </tbody>\n'
                '  </table>\n'
            )

        # --- Summary statistics ---
        summary_html = '  <h3>Summary Statistics</h3>\n'
        for factor, levels in analysis.summary_stats.items():
            safe_factor = html.escape(factor)
            stat_rows = ""
            for level, s in levels.items():  # lowest first, as analyze orders them
                stat_rows += (
                    f"      <tr>"
                    f"<td class=\"mono\">{html.escape(str(level))}</td>"
                    f"<td class=\"mono\">{s['n']}</td>"
                    f"<td class=\"mono\">{s['mean']:.4f}</td>"
                    f"<td class=\"mono\">{s['std']:.4f}</td>"
                    f"<td class=\"mono\">{s['min']:.4f}</td>"
                    f"<td class=\"mono\">{s['max']:.4f}</td>"
                    f"</tr>\n"
                )
            summary_html += (
                f'  <h4>{safe_factor}</h4>\n'
                '  <table class="data-table">\n'
                '    <thead><tr><th>Level</th><th>N</th><th>Mean</th>'
                '<th>Std</th><th>Min</th><th>Max</th></tr></thead>\n'
                '    <tbody>\n'
                f'{stat_rows}'
                '    </tbody>\n'
                '  </table>\n'
            )

        # --- Plots ---
        plots_html = ""
        if resp_name in pareto_images:
            plots_html += (
                f'  <div class="plot"><img src="{pareto_images[resp_name]}" '
                f'alt="Pareto chart for {safe_name}"></div>\n'
            )
        if resp_name in effects_images:
            plots_html += (
                f'  <div class="plot"><img src="{effects_images[resp_name]}" '
                f'alt="Main effects plot for {safe_name}"></div>\n'
            )

        # --- Normal/half-normal plots ---
        if normal_images and resp_name in normal_images:
            plots_html += (
                f'  <div class="plot"><img src="{normal_images[resp_name]}" '
                f'alt="Normal probability plot for {safe_name}"></div>\n'
            )
        if half_normal_images and resp_name in half_normal_images:
            plots_html += (
                f'  <div class="plot"><img src="{half_normal_images[resp_name]}" '
                f'alt="Half-normal plot for {safe_name}"></div>\n'
            )

        # --- Diagnostics plots ---
        if diagnostics_images and resp_name in diagnostics_images:
            plots_html += (
                f'  <div class="plot"><img src="{diagnostics_images[resp_name]}" '
                f'alt="Model diagnostics for {safe_name}"></div>\n'
            )

        # --- RSM surface plots ---
        rsm_html = ""
        if rsm_images and resp_name in rsm_images:
            rsm_html = '  <h3>Response Surface Plots</h3>\n'
            for label, data_uri in rsm_images[resp_name]:
                safe_label = html.escape(label)
                rsm_html += (
                    f'  <div class="plot">\n'
                    f'    <p class="plot-label">{safe_label}</p>\n'
                    f'    <img src="{data_uri}" alt="RSM: {safe_label}">\n'
                    f'  </div>\n'
                )

        # --- Model adequacy ---
        adequacy_html = _model_adequacy_html(analysis.model_adequacy)

        # --- Stationary point ---
        stationary_html = _stationary_point_html(analysis.stationary_point)

        # --- Achieved power ---
        achieved_html = _achieved_power_html(analysis.achieved_power)

        # --- Cross-validation ---
        cv_html = _cross_validation_html(analysis.cross_validation)

        # --- Taguchi signal-to-noise ---
        sn_html = _signal_to_noise_html(analysis.signal_to_noise)

        # --- Ordinal trends ---
        ordinal_html = _ordinal_trends_html(analysis.ordinal_trends)

        # --- Knee points (with --knee) ---
        knee_html = _knee_points_html(
            resp_name, report.knee_point_results.get(resp_name, []), knee_images or {})

        sections.append(
            f'<details open id="results-{_anchor_id(resp_name)}">\n'
            f'  <summary><h2>Results: {safe_name}</h2></summary>\n'
            f'  <div class="section-body">\n'
            f'{main_effects_html}'
            f'{anova_html}'
            f'{interaction_html}'
            f'{summary_html}'
            f'{sn_html}'
            f'{ordinal_html}'
            f'{adequacy_html}'
            f'{stationary_html}'
            f'{achieved_html}'
            f'{cv_html}'
            f'{knee_html}'
            f'{plots_html}'
            f'{rsm_html}'
            f'  </div>\n'
            f'</details>\n'
        )

    return "\n".join(sections)


def _lenth_html(lenth: LenthAnalysis) -> str:
    """Lenth's-method effects table for a saturated design."""
    margins = ""
    if lenth.margin_of_error is not None and lenth.simultaneous_margin is not None:
        margins = (
            f", ME = {lenth.margin_of_error:.4f}, "
            f"SME = {lenth.simultaneous_margin:.4f}"
        )
    rows = ""
    for le in lenth.effects:
        t_str = f"{le.t_ratio:.3f}" if le.t_ratio is not None else "&mdash;"
        p_str = f"{le.p_value:.4f}" if le.p_value is not None else "&mdash;"
        verdict = (
            "active (&gt; SME)" if le.simultaneously_active
            else "active (&gt; ME)" if le.active
            else "&mdash;"
        )
        bold = ' style="font-weight:bold;"' if le.active else ""
        rows += (
            f'      <tr{bold}><td>{html.escape(le.term)}</td>'
            f'<td class="mono">{le.effect:.4f}</td>'
            f'<td class="mono">{t_str}</td><td class="mono">{p_str}</td>'
            f'<td>{verdict}</td></tr>\n'
        )
    return (
        "  <h4>Lenth's method</h4>\n"
        f'  <p class="muted">PSE = {lenth.pse:.4f} on {lenth.n_effects} '
        f"effects, df = m/3 = {lenth.df:.2f}{margins}</p>\n"
        '  <table class="data-table">\n'
        "    <thead><tr><th>Term</th><th>Effect</th><th>t (PSE)</th>"
        "<th>p-value</th><th>Verdict</th></tr></thead>\n"
        "    <tbody>\n"
        f"{rows}"
        "    </tbody>\n"
        "  </table>\n"
    )


def _model_adequacy_html(ma: ModelAdequacy | None) -> str:
    if ma is None:
        return ""

    def _flag(condition: bool) -> str:
        return ' style="color:#c00;font-weight:bold;"' if condition else ""

    rows = ""
    rows += f'      <tr><td>Model type</td><td class="mono">{html.escape(ma.model_type)}</td></tr>\n'
    rows += f'      <tr><td>Observations / parameters</td><td class="mono">{ma.n_observations} / {ma.n_parameters}</td></tr>\n'
    rows += f'      <tr><td>R²</td><td class="mono">{ma.r_squared:.4f}</td></tr>\n'
    rows += f'      <tr><td>Adjusted R²</td><td class="mono">{ma.adj_r_squared:.4f}</td></tr>\n'
    pred_flag = _flag(ma.predicted_r_squared < ma.r_squared - 0.2)
    rows += f'      <tr{pred_flag}><td>Predicted R² (PRESS)</td><td class="mono">{ma.predicted_r_squared:.4f} (PRESS = {ma.press:.4f})</td></tr>\n'
    if ma.shapiro_p is not None:
        flag = _flag(ma.shapiro_p < 0.05)
        rows += f'      <tr{flag}><td>Shapiro-Wilk normality</td><td class="mono">W = {ma.shapiro_w:.3f}, p = {ma.shapiro_p:.3f}</td></tr>\n'
    if ma.durbin_watson is not None:
        flag = _flag(ma.durbin_watson < 1.0 or ma.durbin_watson > 3.0)
        rows += f'      <tr{flag}><td>Durbin-Watson</td><td class="mono">{ma.durbin_watson:.3f}</td></tr>\n'
    if ma.runorder_drift_p is not None:
        flag = _flag(ma.runorder_drift_p < 0.05)
        rows += f'      <tr{flag}><td>Run-order drift</td><td class="mono">slope = {ma.runorder_drift_slope:.4g}, p = {ma.runorder_drift_p:.3f}</td></tr>\n'
    high_lev = ", ".join(str(r) for r in ma.high_leverage_run_ids) or "&mdash;"
    rows += (
        f'      <tr><td>Max leverage (threshold {ma.leverage_threshold:.3f})</td>'
        f'<td class="mono">{ma.max_leverage:.3f} &mdash; high-leverage runs: {high_lev}</td></tr>\n'
    )
    high_inf = ", ".join(str(r) for r in ma.high_influence_run_ids) or "&mdash;"
    rows += (
        f'      <tr><td>Max Cook\'s D (threshold {ma.cooks_threshold:.3f})</td>'
        f'<td class="mono">{ma.max_cooks_distance:.3f} &mdash; high-influence runs: {high_inf}</td></tr>\n'
    )

    notes_html = ""
    if ma.notes:
        items = "".join(f"<li>{html.escape(n)}</li>" for n in ma.notes)
        notes_html = f'  <ul class="muted">{items}</ul>\n'

    return (
        '  <h3>Model Adequacy</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Metric</th><th>Value</th></tr></thead>\n'
        '    <tbody>\n'
        f'{rows}'
        '    </tbody>\n'
        '  </table>\n'
        f'{notes_html}'
    )


def _stationary_point_html(sp: StationaryPoint | None) -> str:
    if sp is None:
        return ""
    rows = ""
    notes_html = "".join(f'  <p class="muted">{html.escape(n)}</p>\n' for n in sp.notes)
    if not sp.factor_order:
        return (
            '  <h3>Stationary Point</h3>\n'
            f'  <p>Nature: {html.escape(sp.nature)}</p>\n'
            f'{notes_html}'
        )
    region = "" if sp.inside_design_region else ' &mdash; <em>outside the design region</em>'
    rows += f'      <tr><td>Nature</td><td class="mono">{html.escape(sp.nature)}{region}</td></tr>\n'
    rows += f'      <tr><td>Predicted value</td><td class="mono">{sp.predicted_value:.4f}</td></tr>\n'
    eig = ", ".join(f"{v:+.4f}" for v in sp.eigenvalues)
    rows += f'      <tr><td>Hessian eigenvalues</td><td class="mono">{html.escape(eig)}</td></tr>\n'
    if sp.ridge_direction:
        ridge = ", ".join(f"{html.escape(n)}={v:+.3f}" for n, v in sp.ridge_direction.items())
        rows += f'      <tr><td>Ridge axis</td><td class="mono">{ridge}</td></tr>\n'

    location_rows = ""
    for fname in sp.factor_order:
        coded = sp.coded_location.get(fname, 0.0)
        natural = sp.natural_location.get(fname, "")
        location_rows += (
            f'      <tr><td>{html.escape(fname)}</td>'
            f'<td class="mono">{html.escape(str(natural))}</td>'
            f'<td class="mono">{coded:+.3f}</td></tr>\n'
        )

    return (
        '  <h3>Stationary Point</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Property</th><th>Value</th></tr></thead>\n'
        '    <tbody>\n'
        f'{rows}'
        '    </tbody>\n'
        '  </table>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Factor</th><th>Natural</th><th>Coded</th></tr></thead>\n'
        '    <tbody>\n'
        f'{location_rows}'
        '    </tbody>\n'
        '  </table>\n'
        f'{notes_html}'
    )


def _signal_to_noise_html(sn: SignalToNoise | None) -> str:
    """Taguchi S/N ratios: each setting's, then the response table."""
    if sn is None:
        return ""
    from .taguchi import label
    head = (f'  <h3>Signal-to-Noise Ratios ({html.escape(label(sn.sn_type))}, dB)</h3>\n'
            f'  <p class="muted">{html.escape(sn.formula)}; higher is better.</p>\n')
    if sn.refusal:
        return head + f'  <p>{html.escape(sn.refusal)}</p>\n'
    setting_rows = "".join(
        "      <tr>"
        f'<td class="mono">{html.escape(", ".join(str(i) for i in st.run_ids))}</td>'
        f'<td class="mono">{st.n}</td>'
        f'<td class="mono">{st.mean:.4f}</td>'
        f'<td class="mono">{"—" if st.std is None else f"{st.std:.4f}"}</td>'
        f'<td class="mono">{st.sn:.3f}</td>'
        "</tr>\n"
        for st in sn.settings)
    effect_rows = "".join(
        "      <tr>"
        f"<td>{html.escape(se.factor_name)}</td>"
        f'<td class="mono">{se.delta:.3f}</td>'
        f'<td class="mono">{se.rank}</td>'
        f"<td>{html.escape(se.best_level)}</td>"
        f'<td class="mono">{html.escape(", ".join(f"{lv} = {v:.3f}" for lv, v in se.level_means.items()))}</td>'
        "</tr>\n"
        for se in sn.effects)
    notes = "".join(f'  <p class="muted">{html.escape(n)}</p>\n' for n in sn.notes)
    return (
        head
        + '  <table class="data-table">\n'
        '    <thead><tr><th>Runs</th><th>N</th><th>Mean</th><th>Std</th>'
        '<th>S/N (dB)</th></tr></thead>\n'
        f'    <tbody>\n{setting_rows}    </tbody>\n'
        '  </table>\n'
        '  <h4>Response table (mean S/N at each level)</h4>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Factor</th><th>Delta</th><th>Rank</th>'
        '<th>Best level</th><th>Level means</th></tr></thead>\n'
        f'    <tbody>\n{effect_rows}    </tbody>\n'
        '  </table>\n'
        + notes
    )


def _ordinal_trends_html(trends: list[OrdinalTrendResult]) -> str:
    """The linear and quadratic trends of the ordinal factors, with the
    columns ``doe analyze`` prints."""
    if not trends:
        return ""
    rows = ""
    for t in trends:
        f_str = f"{t.linear_f_value:.3f}" if t.linear_f_value is not None else "&mdash;"
        p_str = f"{t.linear_p_value:.4f}" if t.linear_p_value is not None else "&mdash;"
        rows += (
            f'      <tr><td>{html.escape(t.factor_name)}</td>'
            f'<td class="mono">{t.linear_coefficient:.4f}</td>'
            f'<td class="mono">{t.linear_ss:.4f}</td>'
            f'<td class="mono">{f_str}</td>'
            f'<td class="mono">{p_str}</td>'
            f'<td class="mono">{t.quadratic_coefficient:.4f}</td>'
            f'<td class="mono">{t.r_squared_quadratic:.4f}</td></tr>\n'
        )
    return (
        '  <h3>Ordinal Trends</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Factor</th><th>Linear Coeff</th><th>Linear SS</th>'
        '<th>Linear F</th><th>Linear p-value</th><th>Quadratic Coeff</th>'
        '<th>R² (L+Q)</th></tr></thead>\n'
        '    <tbody>\n'
        f'{rows}'
        '    </tbody>\n'
        '  </table>\n'
    )


def _knee_points_html(resp_name: str, knees: list[KneePointResult],
                      images: dict[str, str]) -> str:
    """The knee points found for one response, each with its plot; *images*
    is keyed as ``AnalysisReport.knee_point_plot_paths`` is."""
    if not knees:
        return ""
    rows = ""
    plots = ""
    for k in knees:
        rows += (
            f'      <tr><td>{html.escape(k.factor_name)}</td>'
            f'<td class="mono">{k.knee_value:.4g}</td>'
            f'<td class="mono">{k.ci_low:.4g} &ndash; {k.ci_high:.4g}</td>'
            f'<td class="mono">{k.r_squared:.3f}</td>'
            f'<td class="mono">{k.segment1_slope:.4g}</td>'
            f'<td class="mono">{k.segment2_slope:.4g}</td></tr>\n'
        )
        key = f"{k.factor_name} -> {resp_name}"
        if key in images:
            plots += (
                f'  <div class="plot"><img src="{images[key]}" '
                f'alt="Knee-point plot: {html.escape(key)}"></div>\n'
            )
    return (
        '  <h3>Knee Points</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Factor</th><th>Knee at</th><th>95% CI</th><th>R²</th>'
        '<th>Slope before</th><th>Slope after</th></tr></thead>\n'
        '    <tbody>\n'
        f'{rows}'
        '    </tbody>\n'
        '  </table>\n'
        f'{plots}'
    )


def _cross_validation_html(cv: CrossValidation | None) -> str:
    if cv is None:
        return ""
    notes_html = ""
    if cv.notes:
        items = "".join(f"<li>{html.escape(n)}</li>" for n in cv.notes)
        notes_html = f'  <ul class="muted">{items}</ul>\n'
    if cv.r_squared_cv != cv.r_squared_cv:  # NaN -> only notes
        return (
            '  <h3>Cross-Validation</h3>\n'
            f'{notes_html}'
        )
    return (
        '  <h3>Cross-Validation</h3>\n'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Metric</th><th>Value</th></tr></thead>\n'
        '    <tbody>\n'
        f'      <tr><td>Model</td><td class="mono">{html.escape(cv.model_type)}, k={cv.k}, n={cv.n_observations}, seed {cv.seed}</td></tr>\n'
        f'      <tr><td>RMSE<sub>cv</sub></td><td class="mono">{cv.rmse:.4f}</td></tr>\n'
        f'      <tr><td>MAE<sub>cv</sub></td><td class="mono">{cv.mae:.4f}</td></tr>\n'
        f'      <tr><td>R²<sub>cv</sub></td><td class="mono">{cv.r_squared_cv:.4f}</td></tr>\n'
        '    </tbody>\n'
        '  </table>\n'
        f'{notes_html}'
    )


def _achieved_power_html(ap: AchievedPower | None) -> str:
    if ap is None:
        return ""
    summary = (
        f'  <p class="muted">'
        f'n = {ap.n_runs}, df<sub>error</sub> = {ap.df_error}, '
        f'σ = {ap.sigma:.4f} (residual MS = {ap.residual_ms:.4f}), '
        f'α = {ap.alpha}, δ = {ap.delta:.4f}, target power = {ap.target_power}'
        f'</p>\n'
    )
    rows = ""
    for entry in ap.per_factor:
        flag = ' style="color:#c00;font-weight:bold;"' if entry.power_at_delta < 0.8 else ""
        mde_str = "&infin;" if entry.mde_at_target == float("inf") else f"{entry.mde_at_target:.4f}"
        rows += (
            f'      <tr{flag}>'
            f'<td>{html.escape(entry.factor_name)}</td>'
            f'<td class="mono">{entry.n_levels}</td>'
            f'<td class="mono">{entry.power_at_delta:.3f}</td>'
            f'<td class="mono">{mde_str}</td>'
            f'</tr>\n'
        )
    for entry in ap.per_factor:
        if entry.error_term:
            summary += (
                f'  <p class="muted">{html.escape(entry.factor_name)} is judged '
                f'against {html.escape(entry.error_term)} (MS = {entry.error_ms:.4f}, '
                f'df = {entry.error_df}), as in the ANOVA.</p>\n'
            )
    return (
        '  <h3>Achieved Power</h3>\n'
        f'{summary}'
        '  <table class="data-table">\n'
        '    <thead><tr><th>Factor</th><th>Levels</th>'
        f'<th>Power @ δ={ap.delta:.4g}</th>'
        f'<th>MDE @ {int(ap.target_power*100)}% power</th></tr></thead>\n'
        '    <tbody>\n'
        f'{rows}'
        '    </tbody>\n'
        '  </table>\n'
    )


def _build_alias_structure(alias: AliasStructure | None) -> str:
    if alias is None:
        return ""

    label = alias.design_type.replace("_", " ").title()
    if alias.resolution is not None:
        from .aliasing import roman_numeral
        label += f" (Resolution {roman_numeral(alias.resolution)})"

    notes_html = ""
    if alias.notes:
        items = "".join(f"<li>{html.escape(n)}</li>" for n in alias.notes)
        notes_html = f'  <ul class="muted">{items}</ul>\n'

    def _section(title: str, entries: list[AliasEntry]) -> str:
        if not entries or not any(e.aliased_with for e in entries):
            return ""
        body = ""
        for e in entries:
            if not e.aliased_with:
                continue
            partner_html = ", ".join(
                html.escape(p) + ("" if (1.0 - r) < 1e-6 else f" <span class='muted'>({r:.2f})</span>")
                for p, r in e.aliased_with
            )
            body += (
                f'      <tr><td class="mono">{html.escape(e.effect)}</td>'
                f'<td>{partner_html}</td></tr>\n'
            )
        return (
            f'  <h3>{html.escape(title)}</h3>\n'
            '  <table class="data-table">\n'
            '    <thead><tr><th>Effect</th><th>Aliased with</th></tr></thead>\n'
            '    <tbody>\n'
            f'{body}'
            '    </tbody>\n'
            '  </table>\n'
        )

    body = ""
    body += _section("Main Effects", alias.main_effects)
    body += _section("Two-Factor Interactions", alias.two_factor_interactions)
    return (
        '<details id="alias-structure">\n'
        f'  <summary><h2>Alias Structure: {html.escape(label)}</h2></summary>\n'
        '  <div class="section-body">\n'
        f'{notes_html}'
        f'{body}'
        '  </div>\n'
        '</details>\n'
    )


def _build_design_matrix(matrix: DesignMatrix) -> str:
    header_cells = "<th>Run</th><th>Block</th>" + "".join(
        f"<th>{html.escape(f)}</th>" for f in matrix.factor_names
    )

    rows = ""
    for run in sorted(matrix.runs, key=lambda r: r.run_id):
        cells = (
            f"<td class=\"mono\">{run.run_id}</td>"
            f"<td class=\"mono\">{run.block_id}</td>"
        )
        for fname in matrix.factor_names:
            cells += f"<td class=\"mono\">{html.escape(str(run.factor_values[fname]))}</td>"
        rows += f"      <tr>{cells}</tr>\n"

    return (
        '<details id="design-matrix">\n'
        '  <summary><h2>Design Matrix</h2></summary>\n'
        '  <div class="section-body">\n'
        '  <table class="data-table">\n'
        f'    <thead><tr>{header_cells}</tr></thead>\n'
        '    <tbody>\n'
        f'{rows}'
        '    </tbody>\n'
        '  </table>\n'
        '  </div>\n'
        '</details>\n'
    )


def _anchor_id(name: str) -> str:
    """Convert a response/factor name into a URL-safe anchor id."""
    out = []
    for ch in name.strip().lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in (" ", "-", "_", "."):
            out.append("-")
    cleaned = "".join(out).strip("-")
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned or "section"


def _build_table_of_contents(report: AnalysisReport, cfg: DOEConfig) -> str:
    """Build a sticky navigation block linking to each top-level section."""
    items: list[tuple[str, str]] = [("design-summary", "Design Summary")]

    if report.alias_structure is not None:
        items.append(("alias-structure", "Alias Structure"))

    for resp_name in report.results_by_response:
        items.append((f"results-{_anchor_id(resp_name)}", f"Results: {resp_name}"))

    for resp in cfg.responses:
        if resp.optimize in ("maximize", "minimize"):
            items.append(
                (f"optimization-{_anchor_id(resp.name)}", f"Optimization: {resp.name}")
            )

    items.append(("design-matrix", "Design Matrix"))

    links = "\n".join(
        f'    <a href="#{html.escape(anchor)}">{html.escape(label)}</a>'
        for anchor, label in items
    )
    return (
        '<nav class="toc" aria-label="Section navigation">\n'
        '  <strong>Jump to:</strong>\n'
        f'{links}\n'
        '</nav>\n'
    )


def _build_extras_section(include_paths: list[str] | None) -> str:
    """Inline the body of one or more pre-rendered HTML files as new
    sections of the master report.

    Each path is read, its ``<body>`` content is extracted (or the whole
    file if no `<body>` tags are found), and the result is wrapped in a
    `<details>` block titled with the file's basename. ``<style>`` blocks
    inside the embedded HTML are stripped — the master report's CSS
    already covers them.
    """
    if not include_paths:
        return ""

    import re
    out: list[str] = []
    for path in include_paths:
        if not os.path.isfile(path):
            out.append(
                f'<details>\n  <summary><h2>Included: {html.escape(path)}</h2></summary>\n'
                f'  <div class="section-body">\n'
                f'  <p class="muted">File not found: {html.escape(path)}.</p>\n'
                f'  </div>\n</details>\n'
            )
            continue
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        m = re.search(r"<body[^>]*>(.*?)</body>", body, flags=re.DOTALL | re.IGNORECASE)
        if m:
            body = m.group(1)
        # Strip <style>...</style>, <header>...</header>, and <footer>...</footer>:
        # the master report already has CSS / header / footer, and the embedded
        # ones would duplicate or conflict.
        body = re.sub(r"<style[^>]*>.*?</style>", "", body, flags=re.DOTALL | re.IGNORECASE)
        body = re.sub(r"<header[^>]*>.*?</header>", "", body, flags=re.DOTALL | re.IGNORECASE)
        body = re.sub(r"<footer[^>]*>.*?</footer>", "", body, flags=re.DOTALL | re.IGNORECASE)
        title = html.escape(os.path.basename(path))
        anchor = _anchor_id("extra-" + os.path.basename(path))
        out.append(
            f'<details open id="{anchor}">\n'
            f'  <summary><h2>Included: {title}</h2></summary>\n'
            f'  <div class="section-body">\n'
            f'{body}\n'
            f'  </div>\n</details>\n'
        )
    return "\n".join(out)


def _build_footer() -> str:
    return (
        '<footer>\n'
        '  <p>Generated by DOE Helper Tool</p>\n'
        '</footer>\n'
    )


# ---------------------------------------------------------------------------
# HTML / CSS templates  (plain Python strings, no Jinja)
# ---------------------------------------------------------------------------

_CSS = """\
:root {
  --accent: steelblue;
  --bg: #ffffff;
  --bg-alt: #f4f7fa;
  --text: #2c3e50;
  --border: #dce1e8;
  --mono: "SFMono-Regular", "Consolas", "Liberation Mono", "Menlo", monospace;
}
*, *::before, *::after { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  color: var(--text);
  background: var(--bg);
  margin: 0;
  padding: 20px 40px;
  line-height: 1.6;
}
header {
  border-bottom: 3px solid var(--accent);
  padding-bottom: 12px;
  margin-bottom: 24px;
}
header h1 {
  margin: 0;
  color: var(--accent);
}
header .description {
  margin: 4px 0 0 0;
  color: #666;
}
header .timestamp {
  margin: 4px 0 0 0;
  font-size: 0.9em;
  color: #888;
}
nav.toc {
  position: sticky;
  top: 0;
  z-index: 10;
  background: var(--bg);
  border-bottom: 1px solid var(--border);
  padding: 10px 0;
  margin: 0 0 16px 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  font-size: 0.92em;
}
nav.toc strong {
  color: #666;
  margin-right: 4px;
}
nav.toc a {
  color: var(--accent);
  text-decoration: none;
  padding: 2px 6px;
  border-radius: 4px;
}
nav.toc a:hover {
  background: var(--bg-alt);
  text-decoration: underline;
}
details {
  margin-bottom: 20px;
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
}
summary {
  cursor: pointer;
  background: var(--bg-alt);
  padding: 8px 16px;
  list-style: none;
}
summary::-webkit-details-marker { display: none; }
summary::before {
  content: "\\25B6";
  display: inline-block;
  margin-right: 8px;
  transition: transform 0.2s;
  font-size: 0.8em;
}
details[open] > summary::before {
  transform: rotate(90deg);
}
summary h2 {
  display: inline;
  font-size: 1.15em;
  margin: 0;
  color: var(--accent);
}
.section-body {
  padding: 12px 16px;
}
h3 { color: var(--accent); margin: 18px 0 8px 0; font-size: 1.05em; }
h4 { margin: 12px 0 4px 0; font-size: 0.95em; }
table { border-collapse: collapse; width: 100%; margin-bottom: 12px; }
.info-table th {
  text-align: left;
  padding: 6px 14px 6px 0;
  white-space: nowrap;
  color: #555;
  width: 140px;
}
.info-table td { padding: 6px 0; }
.data-table {
  font-size: 0.92em;
}
.data-table th {
  background: var(--accent);
  color: #fff;
  padding: 8px 12px;
  text-align: left;
}
.data-table td {
  padding: 6px 12px;
  border-bottom: 1px solid var(--border);
}
.data-table tbody tr:nth-child(even) { background: var(--bg-alt); }
.data-table tbody tr:hover { background: #e8eef5; }
.mono { font-family: var(--mono); }
.muted { color: #888; font-style: italic; }
.plot {
  margin: 16px 0;
  text-align: center;
}
.plot img {
  max-width: 100%;
  height: auto;
  border: 1px solid var(--border);
  border-radius: 4px;
}
.plot-label {
  font-size: 0.85em;
  color: #666;
  margin: 4px 0;
}
footer {
  margin-top: 30px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  text-align: center;
  font-size: 0.85em;
  color: #999;
}
@media (max-width: 700px) {
  body { padding: 10px 12px; }
  .data-table { font-size: 0.82em; }
  .data-table th, .data-table td { padding: 4px 6px; }
}
"""

_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} &mdash; DOE Report</title>
  <style>
{css}
  </style>
</head>
<body>
{header}
{toc}
{design_summary}
{alias_structure}
{results}
{optimization}
{extras}
{design_matrix}
{footer}
</body>
</html>
"""
