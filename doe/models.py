# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Forward reference for the Scheffé mixture-model dataclass; lives in
    # doe/mixture.py to avoid pulling numpy at import time.
    from .mixture import ScheffeModel  # noqa: F401


@dataclass
class Factor:
    name: str
    levels: list[str]
    type: str = "categorical"   # categorical | continuous | ordinal
    description: str = ""
    unit: str = ""
    dtype: str = ""             # "" (auto) | "int" | "float"
    role: str = "subplot"       # subplot (easy-to-change, default) | whole_plot (hard-to-change)


@dataclass
class ResponseVar:
    name: str
    optimize: str = "maximize"  # maximize | minimize
    unit: str = ""
    description: str = ""
    weight: float = 1.0
    bounds: list[float] | None = None  # [low, high] for desirability
    # Taguchi signal-to-noise ratio: smaller_the_better | larger_the_better |
    # nominal_the_best | none; None = from optimize on a taguchi design.
    sn_ratio: str | None = None


@dataclass
class RunnerConfig:
    arg_style: str = "double-dash"  # double-dash | env | positional


@dataclass
class DOEConfig:
    factors: list[Factor]
    fixed_factors: dict[str, str]
    responses: list[ResponseVar]
    block_count: int
    test_script: str
    operation: str
    processed_directory: str
    out_directory: str
    lhs_samples: int = 0                    # 0 = auto: max(10, 2 * n_factors)
    sweep_points: int = 0                    # 0 = auto: use lhs_samples or default 8
    min_resolution: int = 0                  # 0 = auto (max within smallest run budget); 3, 4, 5, 6, ... = pin
    replicate_center: int = 0                # N center-point replicates per block (numeric factors only)
    whole_plot_replicates: int = 1           # split-plot: replicates of each whole-plot (HTC) level
    constraints: list[str] = field(default_factory=list)  # python-syntax filter expressions
    metadata: dict[str, object] = field(default_factory=dict)
    runner: RunnerConfig = field(default_factory=RunnerConfig)
    adaptive: object = None                  # AdaptiveConfig | None
    _alias_structure: list[object] | None = None  # Internal: computed alias structure during design generation


@dataclass
class ExperimentRun:
    run_id: int
    block_id: int
    factor_values: dict[str, str]
    whole_plot_id: int = 0      # split-plot: which whole plot this run belongs to (0 = N/A)


@dataclass
class DesignMatrix:
    runs: list[ExperimentRun]
    factor_names: list[str]
    operation: str
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class EffectResult:
    factor_name: str
    main_effect: float
    # Standard error of the effect (high mean - low mean) for a two-level
    # factor; None where the effect is a range of level means and has none.
    std_error: float | None
    pct_contribution: float
    ci_low: float = 0.0
    ci_high: float = 0.0


@dataclass
class InteractionEffect:
    factor_a: str
    factor_b: str
    interaction_effect: float
    pct_contribution: float


@dataclass
class AnovaRow:
    source: str
    df: int
    ss: float
    ms: float
    f_value: float | None = None
    p_value: float | None = None


@dataclass
class LenthEffect:
    """One effect judged by Lenth's method in a saturated design."""
    term: str
    effect: float
    t_ratio: float | None = None      # effect / PSE
    p_value: float | None = None      # two-sided, t with m/3 df
    active: bool = False              # |effect| > margin of error
    simultaneously_active: bool = False  # |effect| > simultaneous margin


@dataclass
class LenthAnalysis:
    """Lenth's (1989) pseudo standard error on the effects of a saturated
    design, with the margin of error (ME) and simultaneous margin (SME)."""
    pse: float
    df: float                         # m / 3 for m effects
    n_effects: int
    margin_of_error: float | None = None
    simultaneous_margin: float | None = None
    effects: list[LenthEffect] = field(default_factory=list)


@dataclass
class AnovaTable:
    rows: list[AnovaRow]
    error_row: AnovaRow | None = None
    total_row: AnovaRow | None = None
    lack_of_fit_row: AnovaRow | None = None
    pure_error_row: AnovaRow | None = None
    error_method: str = "pooled"  # "pooled", "lenth", "replicates", "split_plot"
    # Saturated designs (no residual df): effects judged by Lenth's method.
    lenth: LenthAnalysis | None = None
    # Model terms that add no degrees of freedom because they are aliased
    # with (or wholly determined by) the terms listed before them.
    aliased_terms: list[str] = field(default_factory=list)


@dataclass
class OrdinalTrendResult:
    factor_name: str
    response_name: str
    linear_coefficient: float
    linear_ss: float
    linear_f_value: float | None = None
    linear_p_value: float | None = None
    quadratic_coefficient: float = 0.0
    quadratic_ss: float = 0.0
    quadratic_f_value: float | None = None
    quadratic_p_value: float | None = None
    r_squared_linear: float = 0.0
    r_squared_quadratic: float = 0.0


@dataclass
class KneePointResult:
    factor_name: str
    response_name: str
    knee_value: float
    knee_response: float
    ci_low: float
    ci_high: float
    r_squared: float
    segment1_slope: float
    segment2_slope: float
    method: str = "piecewise_linear"


@dataclass
class ModelAdequacy:
    """Post-fit diagnostics for the response surface model fitted in analyze."""
    model_type: str                  # "linear" | "quadratic"
    n_observations: int
    n_parameters: int
    r_squared: float
    adj_r_squared: float
    predicted_r_squared: float       # 1 - PRESS/SS_total
    press: float
    shapiro_w: float | None = None
    shapiro_p: float | None = None
    durbin_watson: float | None = None
    runorder_drift_slope: float | None = None
    runorder_drift_p: float | None = None
    max_leverage: float = 0.0
    leverage_threshold: float = 0.0  # 2 * p / n
    high_leverage_run_ids: list[int] = field(default_factory=list)
    max_cooks_distance: float = 0.0
    cooks_threshold: float = 0.0     # F(0.5, p, n - p); 4 / n when that cannot be computed
    high_influence_run_ids: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class CrossValidationFold:
    """One fold of a k-fold cross-validation pass."""
    fold_index: int
    held_out_run_ids: list[int] = field(default_factory=list)
    predictions: list[float] = field(default_factory=list)
    actuals: list[float] = field(default_factory=list)


@dataclass
class CrossValidation:
    """k-fold cross-validation summary for the analyze() RSM fit."""
    model_type: str            # "linear" | "quadratic"
    k: int                     # number of folds (n for leave-one-out)
    n_observations: int
    rmse: float
    mae: float
    r_squared_cv: float        # 1 - SS_pred_err / SS_total
    folds: list[CrossValidationFold] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    seed: int | None = None    # the seed the folds were drawn with


@dataclass
class StationaryPoint:
    """Characterization of the stationary point of a quadratic RSM."""
    nature: str                                    # "maximum" | "minimum" | "saddle" | "stationary_ridge" | "rising_ridge" | "falling_ridge" | "flat"
    coded_location: dict[str, float]               # in [-1, 1] coded space
    natural_location: dict[str, str]               # decoded into factor units
    predicted_value: float
    eigenvalues: list[float]
    eigenvectors: list[list[float]]                # rows align with eigenvalues; cols align with factor_names order
    factor_order: list[str]                        # order of factors in eigenvectors
    inside_design_region: bool                     # True iff |x*| <= 1 in every coded coord
    ridge_direction: dict[str, float] | None = None  # unit vector along the indeterminate axis when nature involves a ridge
    notes: list[str] = field(default_factory=list)  # what the point leaves out, or why it is "not determined"


@dataclass
class AchievedPowerEntry:
    factor_name: str
    n_levels: int
    power_at_delta: float       # power at the chosen delta
    mde_at_target: float        # minimum detectable effect at target_power
    # Set when this factor is judged against another error term than the
    # summary's residual: a split-plot design's whole-plot factor is tested
    # against Whole-Plot Error, as in its ANOVA.
    error_term: str = ""
    error_ms: float = 0.0
    error_df: int = 0


@dataclass
class AchievedPower:
    """Post-hoc statistical power, computed from the actual residual MS."""
    n_runs: int
    df_error: int
    residual_ms: float
    sigma: float                # sqrt(residual_ms)
    alpha: float
    delta: float                # the effect size used to report power_at_delta
    target_power: float         # the power level used to back out MDE
    per_factor: list[AchievedPowerEntry] = field(default_factory=list)


@dataclass
class SNSetting:
    """One distinct factor setting and the S/N ratio of its replicates."""
    run_ids: list[int]
    settings: dict[str, str]
    n: int
    mean: float
    std: float | None   # sample standard deviation; None with one run
    sn: float


@dataclass
class SNEffect:
    """A factor's row of the S/N response table (Phadke 1989)."""
    factor_name: str
    level_means: dict[str, float]   # mean S/N at each level, lowest level first
    delta: float                    # largest level mean minus smallest
    rank: int                       # 1 = the largest delta
    best_level: str                 # the level with the highest mean S/N


@dataclass
class SignalToNoise:
    """Taguchi signal-to-noise ratios of a response and their main effects.

    ``refusal`` says why none were computed (a value at or below 0 for
    larger-the-better, no replicates for nominal-the-best, ...); then
    ``settings`` and ``effects`` are empty.
    """
    sn_type: str                    # smaller_the_better | larger_the_better | nominal_the_best
    formula: str
    settings: list[SNSetting] = field(default_factory=list)
    effects: list[SNEffect] = field(default_factory=list)
    refusal: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class ResponseAnalysis:
    response_name: str
    effects: list[EffectResult]
    summary_stats: dict[str, dict[str, dict[str, float | int]]]
    interactions: list[InteractionEffect] = field(default_factory=list)
    anova_table: AnovaTable | None = None
    ordinal_trends: list[OrdinalTrendResult] = field(default_factory=list)
    model_adequacy: ModelAdequacy | None = None
    stationary_point: StationaryPoint | None = None
    achieved_power: AchievedPower | None = None
    cross_validation: CrossValidation | None = None
    scheffe_model: ScheffeModel | None = None
    signal_to_noise: SignalToNoise | None = None


@dataclass
class AnalysisReport:
    results_by_response: dict[str, ResponseAnalysis]
    pareto_chart_paths: dict[str, str] = field(default_factory=dict)
    effects_plot_paths: dict[str, str] = field(default_factory=dict)
    normal_plot_paths: dict[str, str] = field(default_factory=dict)
    half_normal_plot_paths: dict[str, str] = field(default_factory=dict)
    diagnostics_plot_paths: dict[str, str] = field(default_factory=dict)
    knee_point_results: dict[str, list[KneePointResult]] = field(default_factory=dict)
    knee_point_plot_paths: dict[str, str] = field(default_factory=dict)
    ordinal_trend_plot_paths: dict[str, str] = field(default_factory=dict)
    alias_structure: AliasStructure | None = None


@dataclass
class AliasEntry:
    """One row of the alias / confounding report.

    `effect` is a single main effect or two-factor interaction. `aliased_with`
    lists every other effect this one is correlated with above the reporting
    threshold, paired with the absolute correlation magnitude in coded space
    (1.0 means perfect aliasing; values in (0, 1) are partial aliasing as
    seen in Plackett-Burman designs).
    """
    effect: str
    aliased_with: list[tuple[str, float]] = field(default_factory=list)


@dataclass
class AliasStructure:
    design_type: str                    # "fractional_factorial" | "plackett_burman"
    resolution: int | None = None       # III, IV, V, ... (None for PB or when undetermined)
    notes: list[str] = field(default_factory=list)
    main_effects: list[AliasEntry] = field(default_factory=list)
    two_factor_interactions: list[AliasEntry] = field(default_factory=list)


@dataclass
class PerRunDelta:
    """One matched-run row in a session comparison."""
    run_key: str                          # canonical "factor=value, factor=value" key
    baseline_run_id: int
    candidate_run_id: int
    baseline_value: float
    candidate_value: float
    delta: float                          # candidate - baseline


@dataclass
class EffectDelta:
    """Change in a main effect between baseline and candidate sessions."""
    factor_name: str
    baseline_effect: float
    candidate_effect: float
    delta: float                          # candidate - baseline
    flipped_sign: bool                    # True iff sign changed and both magnitudes are non-trivial


@dataclass
class DeltaDecomposition:
    """Results of regressing y ~ session + Σ x_i + Σ session*x_i.

    Splits the candidate-vs-baseline delta into a uniform intercept shift
    and per-factor slope (effect-size) changes, with p-values from the
    pooled regression. Approximates the existing mean_delta and per-factor
    EffectDelta numbers, but with proper standard errors.
    """
    n_observations: int
    df_error: int
    intercept_shift: float
    intercept_shift_p: float | None
    slope_shifts: list[tuple[str, float, float | None]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class ResponseComparison:
    response_name: str
    n_baseline: int
    n_candidate: int
    n_matched: int
    baseline_mean: float
    candidate_mean: float
    mean_delta: float
    paired_t_stat: float | None = None
    paired_p_value: float | None = None
    cohens_d: float | None = None
    per_run: list[PerRunDelta] = field(default_factory=list)
    effect_deltas: list[EffectDelta] = field(default_factory=list)
    decomposition: DeltaDecomposition | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class ComparisonReport:
    baseline_dir: str
    candidate_dir: str
    factor_names: list[str]
    n_baseline_runs: int
    n_candidate_runs: int
    n_matched_runs: int
    responses: list[ResponseComparison] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class SessionTrendEntry:
    """Per-factor slope-drift summary in a multi-session regression."""
    factor_name: str
    slope_drift_per_session: float       # change in main-effect size per session step
    p_value: float | None


@dataclass
class TrendResponse:
    response_name: str
    n_sessions: int
    n_matched_runs: int                  # runs shared across every session
    per_session_means: list[float]       # one entry per session, in input order
    intercept_drift_per_session: float   # uniform shift between consecutive sessions
    intercept_drift_p: float | None
    slope_drift: list[SessionTrendEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class TrendReport:
    session_dirs: list[str]
    factor_names: list[str]
    n_runs_per_session: list[int]
    n_matched_runs: int
    responses: list[TrendResponse] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
