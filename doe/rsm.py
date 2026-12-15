# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Response Surface Modeling for DOE results."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations, product
from typing import Callable, cast
from collections.abc import Mapping

import numpy as np

from .levels import format_level, is_whole_number
from .models import (
    CrossValidation, CrossValidationFold,
    ExperimentRun, Factor, ModelAdequacy, StationaryPoint,
)


@dataclass
class ModelDiagnostics:
    residuals: list[float]
    fitted_values: list[float]
    hat_matrix_diag: list[float]  # leverage values
    press: float  # PRESS statistic
    predicted_r_squared: float
    run_ids: list[int] = field(default_factory=list)


@dataclass
class RSMModel:
    response_name: str
    coefficients: dict[str, float]  # {"intercept": ..., "A": ..., "B": ..., "A*B": ..., "A^2": ...}
    r_squared: float
    adj_r_squared: float
    predicted_optimum: dict[str, str]  # factor_name -> level_value
    predicted_value: float
    diagnostics: ModelDiagnostics | None = None
    # The block ids the fit has a term for (``_build_design_matrix``'s
    # *blocks*); empty when the runs it was fitted to are all in one block.
    blocks: list[int] = field(default_factory=list)
    # The squared terms the runs cannot estimate one by one (``_fit_columns``),
    # and how many independent combinations of them they do estimate: one
    # for a two-level design with centre points (the corners against the
    # centre), none for one without. Empty and 0 when every squared term
    # is estimable, or the model has none.
    pooled_squares: list[str] = field(default_factory=list)
    curvature_df: int = 0

    def curvature_note(self) -> str:
        """Why the model has no stationary point to report, or "" when it
        can have one: some squared terms are not separately estimable."""
        if not self.pooled_squares:
            return ""
        names = ", ".join(self.pooled_squares)
        if self.curvature_df == 0:
            return (f"The runs estimate none of the squared terms {names} (each "
                    "factor is run at two levels only), so the surface's curvature "
                    "is unknown; add centre and axial runs (doe augment) to "
                    "estimate it")
        return (f"The squared terms {names} are not separately estimable (the "
                f"runs give them {self.curvature_df} degree"
                f"{'s' if self.curvature_df != 1 else ''} of freedom between them, "
                "as centre points do), so the surface's curvature is known only in "
                "total and it has no located optimum; add axial runs (doe augment) "
                "to estimate each one")

    def reported_coefficients(self) -> dict[str, float]:
        """The coefficients as they should be shown: squared terms that are
        not separately estimable become one term, ``A^2+B^2+C^2``, the sum
        of their coefficients (the estimable curvature: with centre points,
        the corners' mean minus the centre's), or nothing when the runs
        estimate no curvature at all."""
        if not self.pooled_squares:
            return dict(self.coefficients)
        out: dict[str, float] = {}
        pooled = set(self.pooled_squares)
        for name, coef in self.coefficients.items():
            if name not in pooled:
                out[name] = coef
            elif name == self.pooled_squares[0] and self.curvature_df > 0:
                out["+".join(self.pooled_squares)] = float(
                    sum(self.coefficients[n] for n in self.pooled_squares))
        return out


# A residual sum of squares this small a fraction of the total is rounding,
# not error: an exact fit (a deterministic simulator's additive response)
# leaves residuals of about 1e-15 of the data, whose squares are about 1e-30
# of the total. Treated as data they gave F ratios of 1e30 and drift,
# influence and normality "findings" about nothing (DOE-034 F5). 1e-20 is
# a residual SD of about 1e-10 of the response's spread.
EXACT_FIT_RTOL = 1e-20


def is_exact_fit(sse: float, sst: float) -> bool:
    """Whether a residual sum of squares *sse* is only rounding of an exact
    fit, relative to the total sum of squares *sst* (``EXACT_FIT_RTOL``)."""
    return sse <= EXACT_FIT_RTOL * sst


def _format_factor_value(factor: Factor, decoded_value: float) -> str:
    """Format a decoded numeric value for the factor.

    A whole-number factor (``levels.is_whole_number``: ``dtype: "int"``, or
    no ``dtype`` and whole-number levels) is rounded to the nearest whole
    number and clamped to its level range. Any other factor gets ``%.6g``.
    Used for every recommended setting: ``optimize_surface`` and the
    ``next-batch`` strategies.
    """
    return format_level(factor, decoded_value)


def _factor_range(factor: Factor) -> tuple[float, float]:
    """The lowest and the highest of *factor*'s levels, as numbers.

    This is the range the fit codes a numeric factor over: coded -1 at the
    lowest level and +1 at the highest, however many levels there are and
    in whatever order they are written. So ``["1", "4", "16", "32"]`` is
    1..32, and ``["8", "1", "4"]`` is 1..8. Raises ``ValueError`` when a
    level is not a number, or there are no levels.
    """
    values = [float(lv) for lv in factor.levels]
    if not values:
        raise ValueError(f"factor '{factor.name}' has no levels")
    return min(values), max(values)


def _coded_levels(factor: Factor) -> list[str]:
    """*factor*'s levels in the order the fit codes them: the order the
    config lists them, each once.

    The same order ``analysis`` takes a text factor's levels in
    (``analysis._level_order``), so a two-level factor written ``low, high``
    is coded -1 at ``low`` and +1 at ``high``, and its coefficient has the
    sign of its main effect (DOE-034 follow-up). Before, the levels were
    sorted alphabetically here, and ``high`` came first.
    """
    return list(dict.fromkeys(factor.levels))


def _encode_factor_value(value: str, factor: Factor) -> float:
    """Encode a factor value as a numeric value for regression.

    - For continuous/ordinal factors: normalize as (value - center) / half_range,
      over the factor's whole range (``_factor_range``)
    - For categorical factors with 2 levels: encode as -1/+1, the first
      of the config's levels (``_coded_levels``) -1
    - For categorical factors with >2 levels: encode as index, a single
      coordinate for code that samples a point in coded space (the fit does
      not use it: it gives such a factor indicator columns, ``_encode_columns``)

    ``_decode_factor_value`` and ``_decode_categorical`` are its inverses.
    """
    if factor.type in ("continuous", "ordinal"):
        try:
            low, high = _factor_range(factor)
            val = float(value)
            center = (high + low) / 2.0
            half_range = (high - low) / 2.0
            if half_range == 0:
                return 0.0
            return (val - center) / half_range
        except ValueError:
            pass

    # Categorical encoding, in the config's order of the levels
    levels = _coded_levels(factor)
    if len(levels) == 2:
        return -1.0 if value == levels[0] else 1.0
    else:
        # Multi-level categorical: use index-based encoding centered around 0
        idx = levels.index(value) if value in levels else 0
        center = (len(levels) - 1) / 2.0
        half_range = (len(levels) - 1) / 2.0
        if half_range == 0:
            return 0.0
        return (idx - center) / half_range


def _decode_factor_value(coded: float, factor: Factor) -> float:
    """The natural value of a numeric factor at *coded*: the inverse of
    ``_encode_factor_value``.

    Coded -1 is the factor's lowest level and +1 its highest
    (``_factor_range``), and 0 is the midpoint between them. A factor with
    more than two levels is decoded over all of them, not over its first
    two. Raises ``ValueError`` when the factor's levels are not numbers.
    """
    low, high = _factor_range(factor)
    center = (low + high) / 2.0
    half_range = (high - low) / 2.0
    return center + coded * half_range


def _decode_categorical(coded: float, factor: Factor) -> str:
    """The level nearest *coded* for a factor the fit codes by its levels:
    the inverse of ``_encode_factor_value``'s categorical coding.

    The levels are taken in the config's order, as the fit takes them
    (``_coded_levels``): with two, a positive value is the second of them,
    and anything else the first; with more, the level whose index is nearest.
    """
    levels = _coded_levels(factor)
    if len(levels) == 2:
        return levels[1] if coded > 0 else levels[0]
    center = (len(levels) - 1) / 2.0
    half_range = (len(levels) - 1) / 2.0
    if half_range == 0:
        return levels[0]
    idx = int(round(center + coded * half_range))
    return levels[max(0, min(len(levels) - 1, idx))]


def _is_numeric_coded(factor: Factor) -> bool:
    """Whether the fit codes *factor* as one number over its range: a
    continuous or ordinal factor whose levels all read as numbers. Any other
    factor is coded by its levels (``_factor_columns``)."""
    if factor.type not in ("continuous", "ordinal"):
        return False
    try:
        _factor_range(factor)
    except ValueError:
        return False
    return True


def _is_indicator_coded(factor: Factor) -> bool:
    """Whether the fit gives *factor* more than one column: a factor coded
    by its levels that has more than two of them."""
    return not _is_numeric_coded(factor) and len(set(factor.levels)) > 2


def _factor_columns(factor: Factor) -> list[str]:
    """The names of *factor*'s columns in the design matrix.

    One column, named after the factor, for a numeric factor and for a
    factor coded by its levels that has at most two (coded -1 and +1).
    A factor coded by its levels that has k > 2 gets k - 1 effect-coded
    columns, ``name[level]`` for every level but the first the config lists
    (``_coded_levels``).
    """
    if not _is_indicator_coded(factor):
        return [factor.name]
    return [f"{factor.name}[{lv}]" for lv in _coded_levels(factor)[1:]]


def _encode_columns(value: str, factor: Factor) -> list[float]:
    """*value* coded as *factor*'s columns (``_factor_columns``).

    Effect coding for a factor with k > 2 levels: the column of the run's
    level is 1 and the others 0, and the first level the config lists (the
    one without a column) is -1 in every column. Each column then sums to
    zero over the levels, so all of them at 0 is the average of the levels,
    and which level is first changes the coefficients but not one
    prediction. A value that is not one of the levels is 0 in every column.
    """
    if not _is_indicator_coded(factor):
        return [_encode_factor_value(value, factor)]
    levels = _coded_levels(factor)
    if value == levels[0]:
        return [-1.0] * (len(levels) - 1)
    return [1.0 if value == lv else 0.0 for lv in levels[1:]]


def _interaction_coef(coefs: dict[str, float], col_a: str, col_b: str) -> float:
    """The coefficient of the product of columns *col_a* and *col_b*, named
    in either order."""
    return float(coefs.get(f"{col_a}*{col_b}", coefs.get(f"{col_b}*{col_a}", 0.0)))


def _build_design_matrix(
    runs: list[ExperimentRun],
    factor_names: list[str],
    factors: list[Factor],
    model_type: str = "linear",
    blocks: list[int] | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Build the design matrix X and return column names.

    Every factor contributes its columns (``_factor_columns``): one for a
    numeric factor or a two-level one, k - 1 effect-coded columns for a
    factor with k > 2 levels coded by its levels.

    For "linear": columns are [1, the factors' columns]
    For "quadratic": those, then the product of every column of one factor
    with every column of each later factor (``x1*x2``, ``x1*C[b]``), then
    the square of every numeric factor (``x1^2``). A factor coded by its
    levels has no square: its columns' squares add nothing a level effect
    does not already have.

    With *blocks* (the block ids, first one the reference) holding more than
    one id, a block term follows: a column ``Block[b]`` for each id after
    the first, effect-coded (+1 in block b, -1 in the first block, 0
    otherwise). So the intercept and the factor terms describe the average
    over the blocks, and a run in none of them (a point to predict at) gets
    that average.
    """
    factor_map = {f.name: f for f in factors}
    n_runs = len(runs)

    # Encode each factor's columns
    factor_cols: list[tuple[list[str], np.ndarray]] = []
    for fname in factor_names:
        factor = factor_map[fname]
        names = _factor_columns(factor)
        block = np.zeros((n_runs, len(names)))
        for i, run in enumerate(runs):
            block[i, :] = _encode_columns(run.factor_values[fname], factor)
        factor_cols.append((names, block))

    col_names = ["intercept"]
    columns = [np.ones(n_runs)]
    for names, block in factor_cols:
        col_names.extend(names)
        columns.extend(block[:, c] for c in range(len(names)))

    if model_type == "quadratic":
        # Interaction terms
        for (names_a, block_a), (names_b, block_b) in combinations(factor_cols, 2):
            for ca, name_a in enumerate(names_a):
                for cb, name_b in enumerate(names_b):
                    col_names.append(f"{name_a}*{name_b}")
                    columns.append(block_a[:, ca] * block_b[:, cb])
        # Squared terms, numeric factors only
        for fname, (names, block) in zip(factor_names, factor_cols):
            if _is_numeric_coded(factor_map[fname]):
                col_names.append(f"{fname}^2")
                columns.append(block[:, 0] ** 2)

    if blocks is not None and len(blocks) > 1:
        reference = blocks[0]
        for b in blocks[1:]:
            col_names.append(f"Block[{b}]")
            columns.append(np.array([
                1.0 if run.block_id == b else -1.0 if run.block_id == reference else 0.0
                for run in runs
            ]))

    return np.column_stack(columns), col_names


def fit_blocks(runs: list[ExperimentRun]) -> list[int]:
    """The block ids ``fit_rsm`` gives *runs* a block term for: every block
    id, sorted, when the runs span more than one block; none otherwise."""
    blocks = sorted({r.block_id for r in runs})
    return blocks if len(blocks) > 1 else []


def predict_runs(
    coefficients: dict[str, float],
    runs: list[ExperimentRun],
    factor_names: list[str],
    factors: list[Factor],
    model_type: str,
    blocks: list[int] | None = None,
) -> np.ndarray:
    """The fitted surface's value at each run's settings: the runs coded and
    expanded as the fit's design matrix, times the coefficients.

    *blocks* are the fit's block ids (``RSMModel.blocks``): with them each
    run gets its block's shift, as in the fit; without them, or for a run in
    none of them, the average over the blocks."""
    X, names = _build_design_matrix(runs, factor_names, factors, model_type,
                                    blocks=blocks)
    return np.asarray(X @ np.array([coefficients.get(n, 0.0) for n in names]), dtype=float)


def fit_rsm(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],  # list of Factor objects
    model_type: str = "linear",  # "linear" or "quadratic"
    direction: str = "maximize",  # "maximize" or "minimize"
    feasible: Callable[[Mapping[str, str]], bool] | None = None,
) -> RSMModel:
    """Fit a polynomial regression model to DOE results.

    Parameters
    ----------
    runs : list of ExperimentRun
        The experiment runs (only those with response data).
    responses : dict mapping run_id -> response value
    factor_names : ordered list of factor names
    factors : list of Factor objects (for encoding info)
    model_type : "linear" or "quadratic"
    direction : "maximize" or "minimize": the response's goal. The predicted
        optimum is the observed run with the highest fitted value for
        "maximize" and the lowest for "minimize", the value averaged over
        the blocks (without the run's own block shift).
    feasible : optional test of a run's settings (``constraints.feasibility_check``):
        with it, the predicted optimum is chosen only among the observed runs
        that satisfy every constraint; when none does, it is empty and the
        predicted value is NaN.

    Returns
    -------
    RSMModel with coefficients, R-squared, and predicted optimum.
    """
    # Filter to runs that have response data
    valid_runs = [r for r in runs if r.run_id in responses]
    if not valid_runs:
        return RSMModel(
            response_name="",
            coefficients={"intercept": 0.0},
            r_squared=0.0,
            adj_r_squared=0.0,
            predicted_optimum={},
            predicted_value=0.0,
        )

    # A block term whenever the runs span more than one block: augment puts
    # its runs in a new block, and a block shift left out of the model
    # would be read as a factor effect or as curvature.
    blocks = fit_blocks(valid_runs)
    X, col_names = _build_design_matrix(valid_runs, factor_names, factors, model_type,
                                        blocks=blocks)
    y = np.array([responses[r.run_id] for r in valid_runs])

    # Least-squares fit
    beta, X_fit, pooled_squares, curvature_df = _fit_columns(X, col_names, y)

    # Predictions and R-squared
    y_pred = X @ beta
    ss_res = np.sum((y - y_pred) ** 2)
    ss_tot = np.sum((y - np.mean(y)) ** 2)

    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0

    n = len(y)
    # The predictors the fit estimates (excluding the intercept): the rank
    # of the matrix fitted, not its column count. Aliased columns (the
    # two-factor interactions of a Resolution IV fraction) add columns but
    # no parameters, as in statsmodels' df_model (DOE-031).
    p = int(np.linalg.matrix_rank(X_fit)) - 1
    if n - p - 1 > 0 and ss_tot > 0:
        adj_r_squared = 1.0 - (ss_res / (n - p - 1)) / (ss_tot / (n - 1))
    else:
        adj_r_squared = r_squared

    # Build coefficients dict
    coefficients = {col_names[i]: float(beta[i]) for i in range(len(beta))}

    # Find predicted optimum: evaluate all observed factor combinations and
    # take the best fitted value by the response's goal.
    # Only runs that satisfy the constraints are candidates: a run outside
    # them may be in the data (a design built before a constraint was added)
    # but cannot be recommended.
    candidates = [i for i, r in enumerate(valid_runs)
                  if feasible is None or feasible(r.factor_values)]
    # Each run's settings are judged by the surface averaged over the blocks
    # (its Block columns at 0), as every other prediction is: a run's own
    # block shift is not part of what its settings give (DOE-034 F57).
    no_block = np.array([0.0 if name.startswith("Block[") else 1.0 for name in col_names])
    y_settings = (X * no_block) @ beta
    predicted_optimum: dict[str, str] = {}
    predicted_value = float("nan")
    if candidates:
        pick = min if direction == "minimize" else max
        best_idx = pick(candidates, key=lambda i: float(y_settings[i]))
        best_run = valid_runs[best_idx]
        predicted_optimum = {fname: best_run.factor_values[fname] for fname in factor_names}
        predicted_value = float(y_settings[best_idx])

    # Model diagnostics: hat matrix, leverage, PRESS
    diagnostics = None
    try:
        XtX_inv = np.linalg.pinv(X_fit.T @ X_fit)
        H = X_fit @ XtX_inv @ X_fit.T
        h_diag = np.diag(H)
        resid = y - y_pred

        # PRESS: leave-one-out via algebraic shortcut
        press_residuals = resid / (1.0 - h_diag + 1e-12)
        press = float(np.sum(press_residuals ** 2))
        predicted_r_squared = 1.0 - press / ss_tot if ss_tot > 0 else 0.0

        diagnostics = ModelDiagnostics(
            residuals=[float(r) for r in resid],
            fitted_values=[float(f) for f in y_pred],
            hat_matrix_diag=[float(h) for h in h_diag],
            press=press,
            predicted_r_squared=predicted_r_squared,
            run_ids=[r.run_id for r in valid_runs],
        )
    except Exception:
        pass  # graceful fallback if diagnostics fail

    return RSMModel(
        response_name="",
        coefficients=coefficients,
        r_squared=r_squared,
        adj_r_squared=adj_r_squared,
        predicted_optimum=predicted_optimum,
        predicted_value=predicted_value,
        diagnostics=diagnostics,
        blocks=blocks,
        pooled_squares=pooled_squares,
        curvature_df=curvature_df,
    )


# A squared term's column, once the other columns' share is taken out, has to
# be at least this long, per square root of a run, for the runs to estimate it
# on its own. A coded square is between 0 and 1, so a real third level (an
# axial or Box-Behnken point) leaves far more than this; a whole-number
# factor's centre rounded off its middle (jobs 1..12 at 6, coded -0.09,
# squared 0.008) leaves far less, and fitting that would be fitting rounding.
CURVATURE_TOL = 0.02


def _fit_columns(
    X: np.ndarray, col_names: list[str], y: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, list[str], int]:
    """Least squares of *y* on *X*, with the squared terms checked.

    Returns ``(beta, X_fit, pooled_squares, curvature_df)``. Without
    squared columns, or when the runs estimate each of them, this is plain
    least squares and ``X_fit`` is *X*. Otherwise (a two-level design with
    centre points gives the squares one column between them, the corners
    against the centre) the squares' columns, less what the other columns
    explain, are reduced to the directions the runs do estimate
    (``CURVATURE_TOL``); the fit uses those, the squares' coefficients are
    the shortest that give it (equal shares of the curvature, for identical
    columns), ``X_fit`` is the matrix actually fitted, and the squares
    involved are returned with the number of directions they keep.
    """
    sq = [i for i, name in enumerate(col_names) if name.endswith("^2")]
    if sq:
        other = [i for i in range(X.shape[1]) if i not in sq]
        Xo, Xs = X[:, other], X[:, sq]
        A = np.linalg.lstsq(Xo, Xs, rcond=None)[0]
        R = Xs - Xo @ A
        _, s, Vt = np.linalg.svd(R, full_matrices=False)
        keep = int(np.sum(s > CURVATURE_TOL * np.sqrt(len(y))))
        if keep < len(sq):
            V = Vt[:keep].T
            X_fit = np.column_stack([Xo, R @ V])
            g = np.linalg.lstsq(X_fit, y, rcond=None)[0]
            beta_s = V @ g[len(other):]
            beta_o = g[:len(other)] - A @ beta_s
            beta = np.zeros(X.shape[1])
            beta[other] = beta_o
            beta[sq] = beta_s
            dropped = Vt[keep:]
            involved = [j for j in range(len(sq))
                        if float(np.linalg.norm(dropped[:, j])) > 1e-6]
            pooled = [col_names[sq[j]] for j in involved]
            return beta, X_fit, pooled, len(involved) - dropped.shape[0]
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    return beta, X, [], 0


# L-BFGS-B's projected-gradient tolerance: scipy's own default, made
# explicit. ``optimize_surface`` gives the solver the surface divided by its
# largest coefficient, so this is relative to the surface's own scale, and the
# same test decides whether a point the solver did not finish cleanly is an
# optimum all the same (``_check_surface_optimum``).
SURFACE_PGTOL = 1e-5

# Restarts whose scaled objective is within this of the best one found the
# same optimum: what separates them is rounding, not a better point.
_SURFACE_TIE = 1e-9


def _surface_terms(
    coefs: dict[str, float], factor_names: list[str],
) -> tuple[np.ndarray, np.ndarray]:
    """The surface's linear terms ``b`` and Hessian ``H`` in coded units.

    ``y(x) = intercept + b·x + ½ xᵀHx``, read with the same coefficient
    names ``optimize_surface`` predicts with (``A``, ``A*B`` in factor order,
    ``A^2``).
    """
    n = len(factor_names)
    b = np.array([float(coefs.get(f, 0.0)) for f in factor_names], dtype=float)
    H = np.zeros((n, n), dtype=float)
    for i, fi in enumerate(factor_names):
        H[i, i] = 2.0 * float(coefs.get(f"{fi}^2", 0.0))
        for j in range(i + 1, n):
            H[i, j] = H[j, i] = float(coefs.get(f"{fi}*{factor_names[j]}", 0.0))
    return b, H


def _check_surface_optimum(
    x: np.ndarray, b: np.ndarray, H: np.ndarray,
) -> tuple[bool, str]:
    """Whether ``x`` minimises ``b·x + ½ xᵀHx`` on [-1, 1]ⁿ, to the solver's tolerance.

    ``b`` and ``H`` are the scaled objective's, so the test does not depend on
    the response's units. It is L-BFGS-B's own convergence test, computed from
    the exact gradient: the largest projected gradient (the gradient without
    the parts that push against a bound the point is on) must be within
    ``SURFACE_PGTOL``. A point that passes it must also not be a saddle: along
    the factors that are not at a bound, the objective may not curve downward
    by more than the same tolerance.

    Returns whether it passes, and the reason in words.
    """
    gradient = b + H @ x
    projected = np.clip(x - gradient, -1.0, 1.0) - x
    largest = float(np.max(np.abs(projected), initial=0.0))
    if not largest <= SURFACE_PGTOL:  # NaN fails too
        return False, (f"its largest projected gradient is {largest:.2g}, above "
                       f"the limit of {SURFACE_PGTOL:g} of the surface's scale")
    free = np.abs(x) < 1.0 - 1e-9
    if free.any() and float(np.linalg.eigvalsh(H[np.ix_(free, free)])[0]) < -SURFACE_PGTOL:
        return False, "it is a saddle point of the surface, not an optimum"
    return True, (f"its largest projected gradient is {largest:.1e}, within the "
                  f"limit of {SURFACE_PGTOL:g} of the surface's scale")


def optimize_surface(
    model: RSMModel,
    factor_names: list[str],
    factors: list[Factor],
    direction: str = "maximize",
    n_restarts: int = 10,
    constraints: list[str] | None = None,
    fixed_factors: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Find the true optimum of a fitted RSM surface using scipy.optimize.

    A factor with more than two levels coded by its levels
    (``_is_indicator_coded``) has no coordinate to search along: every
    combination of such factors' levels is tried, the surface is optimised
    over the other factors at each (``_optimize_coded``), and the best is
    kept, preferring a point that is accepted. Without such factors this
    is ``_optimize_coded`` on the whole surface. Returns the dict
    ``_optimize_coded`` describes.

    With ``constraints`` (the config's expressions, which may name
    ``fixed_factors``), only settings that satisfy them are searched. When
    the unconstrained optimum breaks one, the best feasible point is found
    by sampling the coded box and polishing the best sample with a pattern
    search that never leaves the feasible region (``_feasible_optimum``), at
    each combination of the levels of indicator-coded factors that satisfies
    them; ``converged`` is then False, ``reason`` names the constraint broken
    and the unconstrained settings, and the result carries
    ``unconstrained_settings`` and ``broken_constraint``.
    """
    if model.curvature_df > 0:
        # Its squares' split of the curvature is an assumption, and the
        # optimum would be where that assumption put it.
        return {"optimal_settings": {}, "predicted_value": 0.0,
                "converged": False, "accepted": False,
                "reason": model.curvature_note()}
    result = _optimize_levels(model, factor_names, factors, direction, n_restarts)
    settings = cast("dict[str, str]", result["optimal_settings"])
    if not constraints or not settings:
        return result
    from .constraints import broken_constraint, parse_constraints
    parsed = parse_constraints(list(constraints))
    fixed = dict(fixed_factors or {})
    broken = broken_constraint(settings, parsed, fixed)
    if broken is None:
        return result
    unconstrained = ", ".join(f"{k}={v}" for k, v in settings.items())
    extra: dict[str, object] = {"unconstrained_settings": settings,
                                "broken_constraint": broken}
    constrained = _optimize_levels(
        model, factor_names, factors, direction, n_restarts,
        feasible=lambda s: broken_constraint(s, parsed, fixed) is None)
    if not constrained["optimal_settings"]:
        return {"optimal_settings": {}, "predicted_value": 0.0,
                "converged": False, "accepted": False,
                "reason": (f"The unconstrained optimum ({unconstrained}) breaks "
                           f"the constraint {broken!r}, and no sampled point in "
                           "the factor ranges satisfies every constraint"),
                **extra}
    return {**constrained, "converged": False, "accepted": True,
            "reason": (f"The unconstrained optimum ({unconstrained}) breaks the "
                       f"constraint {broken!r}; this is the best point found that "
                       "satisfies every constraint"
                       f"{_levels_note(factor_names, factors)}"),
            **extra}


def _levels_note(factor_names: list[str], factors: list[Factor]) -> str:
    """``_optimize_levels``' note on the combinations of the levels of the
    indicator-coded factors it tried, or "" when there are none."""
    factor_map = {f.name: f for f in factors}
    fixed = [f for f in factor_names if _is_indicator_coded(factor_map[f])]
    if not fixed:
        return ""
    n_combos = int(np.prod([len(set(factor_map[f].levels)) for f in fixed]))
    return (f"; at the best of the {n_combos} combinations "
            f"of the levels of {', '.join(fixed)}")


def _optimize_levels(
    model: RSMModel,
    factor_names: list[str],
    factors: list[Factor],
    direction: str,
    n_restarts: int,
    feasible: Callable[[dict[str, str]], bool] | None = None,
) -> dict[str, object]:
    """``optimize_surface`` without constraints or, with *feasible* (a test
    of a point's full settings), the best point *feasible* accepts."""
    factor_map = {f.name: f for f in factors}
    fixed = [f for f in factor_names if _is_indicator_coded(factor_map[f])]
    if not fixed:
        return _optimize_coded(model.coefficients, factor_names, factors,
                               direction, n_restarts, feasible=feasible)
    free = [f for f in factor_names if f not in fixed]
    level_lists = [_coded_levels(factor_map[f]) for f in fixed]
    sign = 1.0 if direction == "maximize" else -1.0
    best: dict[str, object] = {}
    best_key: tuple[bool, float] = (False, -np.inf)
    best_levels: dict[str, str] = {}
    for combo in product(*level_lists):
        levels = dict(zip(fixed, combo))
        reduced = _fix_levels(model.coefficients, levels, free, factor_map)
        if free:
            result = _optimize_coded(reduced, free, factors, direction, n_restarts,
                                     feasible=feasible, held=levels)
            if feasible is not None and not result["optimal_settings"]:
                continue  # no feasible point at these levels
        elif feasible is not None and not feasible(levels):
            continue
        else:
            result = {"optimal_settings": {}, "predicted_value": reduced["intercept"],
                      "converged": True, "accepted": True,
                      "reason": "every factor is set by its levels"}
        key = (bool(result["accepted"]), sign * float(cast(float, result["predicted_value"])))
        if not best or key > best_key:
            best, best_key, best_levels = result, key, levels
    if not best:
        return {"optimal_settings": {}, "predicted_value": 0.0, "converged": False,
                "accepted": False,
                "reason": "no combination of levels satisfies every constraint"}
    settings = cast("dict[str, str]", best["optimal_settings"])
    if free and not settings:
        return best  # no restart returned a point at any combination
    out = dict(best)
    out["optimal_settings"] = {
        f: best_levels[f] if f in best_levels else settings[f] for f in factor_names
    }
    out["reason"] = f"{best['reason']}{_levels_note(factor_names, factors)}"
    return out


def _fix_levels(
    coefs: dict[str, float],
    levels: dict[str, str],
    free: list[str],
    factor_map: dict[str, Factor],
) -> dict[str, float]:
    """The surface's coefficients over the *free* factors, with each factor
    in *levels* held at that level: its columns' terms folded into the
    intercept and the free factors' linear terms."""
    values: dict[str, float] = {}
    for fname, level in levels.items():
        factor = factor_map[fname]
        values.update(zip(_factor_columns(factor), _encode_columns(level, factor)))
    intercept = float(coefs.get("intercept", 0.0))
    intercept += sum(float(coefs.get(c, 0.0)) * v for c, v in values.items())
    for a, b in combinations(list(values), 2):
        intercept += _interaction_coef(coefs, a, b) * values[a] * values[b]
    reduced = {"intercept": intercept}
    for f in free:
        reduced[f] = float(coefs.get(f, 0.0)) + sum(
            _interaction_coef(coefs, c, f) * v for c, v in values.items())
        if f"{f}^2" in coefs:
            reduced[f"{f}^2"] = coefs[f"{f}^2"]
    for a, b in combinations(free, 2):
        reduced[f"{a}*{b}"] = _interaction_coef(coefs, a, b)
    return reduced


def _optimize_coded(
    coefs: dict[str, float],
    factor_names: list[str],
    factors: list[Factor],
    direction: str = "maximize",
    n_restarts: int = 10,
    feasible: Callable[[dict[str, str]], bool] | None = None,
    held: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Find the optimum of the surface *coefs* over *factor_names*, each of
    which has one coordinate, using scipy.optimize.

    Uses L-BFGS-B with multiple random restarts to avoid local optima.
    Operates in coded space [-1, 1] then decodes to natural units. The solver
    minimises the surface less its intercept, divided by its largest
    coefficient, with the exact gradient, so its tolerances are relative to
    the surface and the answer does not depend on the response's units.

    Returns a dict:

    - ``optimal_settings``: {factor: setting}, empty if no restart returned
      a point;
    - ``predicted_value``: the surface's value at those settings, in the
      response's units (at the rounded point for a whole-number factor);
    - ``converged``: the solver's own flag, for the restart kept;
    - ``accepted``: whether the point is an optimum to report: the solver
      converged, or it stopped early at a point that passes the same test
      computed exactly (``_check_surface_optimum``);
    - ``reason``: one sentence saying which, and why.

    With *feasible*, a test of a point's settings (with *held*, the levels
    of the factors held fixed, added), the result is instead the best point
    it accepts that ``_feasible_optimum`` finds, with ``converged`` False;
    ``optimal_settings`` is empty when no sampled point is feasible.
    """
    from scipy.optimize import minimize as scipy_minimize

    n_factors = len(factor_names)

    def predict_coded(x_coded: np.ndarray) -> float:
        """Evaluate the polynomial at coded values."""
        val = coefs.get("intercept", 0.0)
        for i, fname in enumerate(factor_names):
            val += coefs.get(fname, 0.0) * x_coded[i]
        for i in range(n_factors):
            for j in range(i + 1, n_factors):
                key = f"{factor_names[i]}*{factor_names[j]}"
                val += coefs.get(key, 0.0) * x_coded[i] * x_coded[j]
            key = f"{factor_names[i]}^2"
            val += coefs.get(key, 0.0) * x_coded[i] ** 2
        return val

    # The objective the solver sees: the surface without its intercept (a
    # constant, which only costs precision), over its largest coefficient,
    # negated to maximise. L-BFGS-B's tolerances are absolute, so on the raw
    # surface they meant something different for every response's units.
    b, H = _surface_terms(coefs, factor_names)
    scale = float(np.max(np.abs(np.concatenate([b, H.ravel()])), initial=0.0))
    if not np.isfinite(scale) or scale == 0.0:
        scale = 1.0
    sign = -1.0 if direction == "maximize" else 1.0
    b_obj, H_obj = sign * b / scale, sign * H / scale

    def objective(x_coded: np.ndarray) -> float:
        return float(b_obj @ x_coded + 0.5 * x_coded @ H_obj @ x_coded)

    def gradient(x_coded: np.ndarray) -> np.ndarray:
        return b_obj + H_obj @ x_coded

    bounds = [(-1.0, 1.0)] * n_factors
    rng = np.random.default_rng(42)

    results = []
    last_error: Exception | None = None
    for _ in range(n_restarts):
        x0 = rng.uniform(-1, 1, size=n_factors)
        try:
            result = scipy_minimize(
                objective, x0, jac=gradient, method="L-BFGS-B", bounds=bounds,
                options={"gtol": SURFACE_PGTOL},
            )
        except Exception as exc:
            last_error = exc
            continue
        if np.isfinite(result.fun):
            results.append(result)

    if not results:
        reason = "No L-BFGS-B restart returned a finite optimum"
        if last_error is not None:
            reason += f" (the last one raised {type(last_error).__name__}: {last_error})"
        return {"optimal_settings": {}, "predicted_value": 0.0, "converged": False,
                "accepted": False, "reason": reason}

    # The best restart, preferring one the solver converged on among those
    # that reached the same value: which of them is lowest is rounding.
    best_fun = min(float(r.fun) for r in results)
    tied = [r for r in results if float(r.fun) <= best_fun + _SURFACE_TIE]
    best_result = min([r for r in tied if r.success] or tied, key=lambda r: float(r.fun))
    message = str(best_result.message)
    if best_result.success:
        accepted, reason = True, f"L-BFGS-B converged ({message})"
    else:
        accepted, detail = _check_surface_optimum(np.asarray(best_result.x, dtype=float),
                                                  b_obj, H_obj)
        if accepted:
            reason = (f"L-BFGS-B stopped early ({message}), but the point passes "
                      f"the optimality check: {detail}")
        else:
            reason = (f"L-BFGS-B did not converge ({message}), and the point fails "
                      f"the optimality check: {detail}")

    # Decode coded values back to natural units, over each factor's whole
    # range as the fit coded it. A whole-number factor's setting is rounded,
    # so the value predicted is the surface's at the rounded point: the
    # settings returned are the ones it predicts for.
    factor_map = {f.name: f for f in factors}

    def decode(x_coded: np.ndarray) -> tuple[dict[str, str], np.ndarray]:
        settings: dict[str, str] = {}
        x_rep = np.array(x_coded, dtype=float)
        for i, fname in enumerate(factor_names):
            factor = factor_map[fname]
            coded_val = x_coded[i]
            if factor.type in ("continuous", "ordinal"):
                try:
                    setting = _format_factor_value(
                        factor, _decode_factor_value(coded_val, factor))
                    settings[fname] = setting
                    if is_whole_number(factor):
                        x_rep[i] = _encode_factor_value(setting, factor)
                except ValueError:
                    settings[fname] = f"{coded_val:.4f}"
            else:
                settings[fname] = _decode_categorical(coded_val, factor)
        return settings, x_rep

    optimal_settings, x_reported = decode(np.asarray(best_result.x, dtype=float))
    converged = bool(best_result.success)

    if feasible is not None:
        held_levels = dict(held or {})
        x_feasible = _feasible_optimum(
            objective, n_factors,
            lambda x: feasible({**held_levels, **decode(x)[0]}),
            rng,
        )
        converged = False
        if x_feasible is None:
            return {"optimal_settings": {}, "predicted_value": 0.0,
                    "converged": False, "accepted": False,
                    "reason": "no sampled point satisfies every constraint"}
        optimal_settings, x_reported = decode(x_feasible)
        accepted = True
        reason = "the best point found that satisfies every constraint"

    predicted_value = predict_coded(x_reported)

    return {
        "optimal_settings": optimal_settings,
        "predicted_value": float(predicted_value),
        "converged": converged,
        "accepted": accepted,
        "reason": reason,
    }


# The constrained search in coded space: how many random points it samples,
# and the step its pattern search starts from and stops below.
_FEASIBLE_SAMPLES = 4096
_FEASIBLE_STEP = 0.25
_FEASIBLE_MIN_STEP = 1e-4


def _feasible_optimum(
    objective: Callable[[np.ndarray], float],
    n_factors: int,
    feasible: Callable[[np.ndarray], bool],
    rng: np.random.Generator,
) -> np.ndarray | None:
    """The lowest ``objective`` found in the coded box ``[-1, 1]^k`` among
    points ``feasible`` accepts, or ``None`` if no sampled point is feasible.

    Samples the box (its corners and centre too), then polishes the best
    feasible sample with a pattern search along every axis and every
    diagonal pair of axes, which can follow a slanted constraint boundary.
    Each step it takes stays inside the box and the feasible region; the
    step halves whenever none improves, down to ``_FEASIBLE_MIN_STEP``.
    """
    import itertools

    corners = [np.array(c, dtype=float) for c in itertools.islice(
        itertools.product((-1.0, 1.0), repeat=n_factors), 256)]
    samples = [np.zeros(n_factors), *corners,
               *rng.uniform(-1.0, 1.0, size=(_FEASIBLE_SAMPLES, n_factors))]
    best: np.ndarray | None = None
    best_value = np.inf
    for x in samples:
        value = objective(x)
        if value < best_value and feasible(x):
            best, best_value = x, value
    if best is None:
        return None

    eye = np.eye(n_factors)
    directions = [sign * eye[i] for i in range(n_factors) for sign in (1.0, -1.0)]
    for i, j in itertools.combinations(range(n_factors), 2):
        for si, sj in itertools.product((1.0, -1.0), repeat=2):
            directions.append((si * eye[i] + sj * eye[j]) / np.sqrt(2.0))
    step = _FEASIBLE_STEP
    while step >= _FEASIBLE_MIN_STEP:
        improved = False
        for d in directions:
            trial = np.clip(best + step * d, -1.0, 1.0)
            value = objective(trial)
            if value < best_value - 1e-15 and feasible(trial):
                best, best_value, improved = trial, value, True
        if not improved:
            step /= 2.0
    return best


def compute_model_adequacy(
    model: RSMModel,
    run_ids_in_order: list[int] | None = None,
) -> ModelAdequacy | None:
    """Compute post-fit adequacy statistics for a fitted RSM.

    Parameters
    ----------
    model : RSMModel
        The fitted model. ``model.diagnostics`` must already contain
        residuals, fitted values, leverages and the PRESS statistic
        (populated by ``fit_rsm``).
    run_ids_in_order : list[int] | None
        Run IDs in physical execution order. When provided, used to
        align residuals so the Durbin-Watson and run-order-drift stats
        reflect time order rather than the order they happen to sit in
        ``model.diagnostics``.
    """
    diag = model.diagnostics
    if diag is None or not diag.residuals:
        return None

    n = len(diag.residuals)
    # The parameters the fit estimates: the trace of its hat matrix, which
    # is the rank of the matrix fitted. Not the number of coefficients:
    # squared terms pooled into one curvature term, and aliased columns,
    # have coefficients but no degrees of freedom of their own (DOE-031).
    p = int(round(float(np.sum(diag.hat_matrix_diag))))
    if n <= p:
        return None  # no degrees of freedom to compute meaningful stats

    # Optionally reorder residuals by physical run order so DW reflects
    # autocorrelation along execution time rather than diagnostic ordering.
    resid_arr = np.array(diag.residuals, dtype=float)
    leverages = np.array(diag.hat_matrix_diag, dtype=float)
    diag_run_ids = list(diag.run_ids) if diag.run_ids else list(range(n))
    if run_ids_in_order:
        position = {rid: i for i, rid in enumerate(diag_run_ids)}
        order_idx = [position[r] for r in run_ids_in_order if r in position]
        if len(order_idx) == n:
            resid_ordered = resid_arr[order_idx]
        else:
            resid_ordered = resid_arr
    else:
        resid_ordered = resid_arr

    notes: list[str] = []
    sse = float(np.sum(resid_arr ** 2))
    observed = np.array(diag.fitted_values, dtype=float) + resid_arr
    if is_exact_fit(sse, float(np.sum((observed - observed.mean()) ** 2))):
        # Rounding of an exact fit, not error: nothing to test (DOE-034 F5).
        resid_arr = np.zeros(n)
        resid_ordered = np.zeros(n)
        sse = 0.0
    mse = sse / (n - p)

    # Durbin-Watson on time-ordered residuals
    if n >= 2 and sse > 0:
        diffs = np.diff(resid_ordered)
        dw = float(np.sum(diffs ** 2) / np.sum(resid_ordered ** 2)) if np.sum(resid_ordered ** 2) > 0 else None
    else:
        dw = None

    # Run-order drift: regress residuals against time index
    drift_slope = None
    drift_p = None
    if n >= 4 and np.std(resid_ordered) > 0:
        try:
            from scipy import stats as _stats
            t = np.arange(n, dtype=float)
            res = _stats.linregress(t, resid_ordered)
            drift_slope = float(res.slope)
            drift_p = float(res.pvalue)
        except Exception:
            pass

    # Shapiro-Wilk on raw residuals
    shapiro_w = None
    shapiro_p = None
    if 3 <= n <= 5000 and np.std(resid_arr) > 0:
        try:
            from scipy import stats as _stats
            w_stat, w_p = _stats.shapiro(resid_arr)
            shapiro_w = float(w_stat)
            shapiro_p = float(w_p)
        except Exception:
            pass

    # Leverage flags: rule of thumb is h_i > 2*p/n
    leverage_threshold = 2.0 * p / n
    high_leverage = [
        diag_run_ids[i] for i, h in enumerate(leverages) if h > leverage_threshold
    ]

    # Cook's distance: D_i = (e_i^2 / (p * MSE)) * (h_i / (1 - h_i)^2)
    cooks: list[float] = []
    if mse > 0:
        for e, h in zip(resid_arr, leverages):
            denom = (1.0 - h) ** 2
            if denom > 0:
                d = (e ** 2 / (p * mse)) * (h / denom)
            else:
                d = float("inf")
            cooks.append(float(d))
    else:
        cooks = [0.0] * n
        notes.append("Residual MS is zero; Cook's distance not meaningful.")

    # F-distribution threshold: F(0.5, p, n-p). This is the well-known
    # "possibly influential" cutoff (Cook & Weisberg) and stays sensible
    # on small designs where the 4/n rule of thumb flags most points.
    # Falls back to 4/n only when scipy's F-distribution isn't usable.
    df_resid = n - p
    cooks_threshold = 4.0 / n
    if df_resid >= 1:
        try:
            from scipy.stats import f as _f
            cooks_threshold = float(_f.ppf(0.5, p, df_resid))
        except Exception:
            pass
    high_influence = [
        diag_run_ids[i] for i, d in enumerate(cooks) if d > cooks_threshold
    ]

    if dw is not None and (dw < 1.0 or dw > 3.0):
        notes.append(
            f"Durbin-Watson {dw:.2f} is far from 2.0; check for run-order autocorrelation."
        )
    if drift_p is not None and drift_p < 0.05:
        notes.append(
            f"Residuals trend with run order (p={drift_p:.3f}); "
            "the experiment may have drifted in time."
        )
    if shapiro_p is not None and shapiro_p < 0.05:
        notes.append(
            f"Residuals fail Shapiro-Wilk normality (p={shapiro_p:.3f})."
        )
    if model.diagnostics is not None and model.diagnostics.predicted_r_squared < model.r_squared - 0.2:
        notes.append(
            "Predicted R² is much lower than R² — model may be over-fit."
        )

    diagnostics = model.diagnostics
    return ModelAdequacy(
        model_type="quadratic" if any("^2" in k or "*" in k for k in model.coefficients) else "linear",
        n_observations=n,
        n_parameters=p,
        r_squared=model.r_squared,
        adj_r_squared=model.adj_r_squared,
        predicted_r_squared=diagnostics.predicted_r_squared if diagnostics is not None else 0.0,
        press=diagnostics.press if diagnostics is not None else 0.0,
        shapiro_w=shapiro_w,
        shapiro_p=shapiro_p,
        durbin_watson=dw,
        runorder_drift_slope=drift_slope,
        runorder_drift_p=drift_p,
        max_leverage=float(np.max(leverages)) if len(leverages) else 0.0,
        leverage_threshold=float(leverage_threshold),
        high_leverage_run_ids=high_leverage,
        max_cooks_distance=float(max(cooks)) if cooks else 0.0,
        cooks_threshold=float(cooks_threshold),
        high_influence_run_ids=high_influence,
        notes=notes,
    )


# The seed cross-validation shuffles the runs with when neither the caller
# nor the design gives one: the same data always gives the same folds.
CV_DEFAULT_SEED = 0


def cv_fold_indices(n: int, k: int, seed: int) -> list[np.ndarray]:
    """The k folds of run positions ``0..n-1`` that seed *seed* draws.

    The positions are shuffled with ``numpy.random.default_rng(seed)`` and
    split into k folds whose sizes differ by at most one. ``k == n`` is
    leave-one-out, each run its own fold, in run order.
    """
    if k >= n:
        return [np.array([i]) for i in range(n)]
    indices = np.arange(n)
    np.random.default_rng(seed).shuffle(indices)
    return list(np.array_split(indices, k))


def _unidentified_folds(X: np.ndarray, folds: list[np.ndarray]) -> list[int]:
    """The folds whose training runs cannot identify the full fit's model.

    A fold's training runs identify the model when their rows of the design
    matrix *X* have the rank all of its rows have. When they do not (a
    centre-composite fold that holds out both axial runs of a factor leaves
    that factor's square confounded with the rest), the training fit is
    one of many that fit equally well and its predictions of the held-out
    runs mean nothing.
    """
    full_rank = int(np.linalg.matrix_rank(X))
    bad = []
    for i, held in enumerate(folds):
        keep = np.ones(X.shape[0], dtype=bool)
        keep[held] = False
        if int(np.linalg.matrix_rank(X[keep])) < full_rank:
            bad.append(i)
    return bad


def compute_cross_validation(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
    model_type: str = "linear",
    k_folds: int | None = None,
    seed: int | None = None,
) -> CrossValidation | None:
    """k-fold cross-validation for the same RSM that ``analyze`` fits.

    Each fold trains on (n - n/k) runs and predicts the held-out runs.
    Aggregated RMSE / MAE / R²_cv plus the per-fold predicted-vs-actual
    table go into the returned ``CrossValidation`` so downstream surfaces
    (printout, HTML, CSV) can render them.

    The folds are drawn by ``cv_fold_indices`` with *seed*
    (``CV_DEFAULT_SEED`` when it is ``None``), so the same data and seed
    always give the same figures. When a fold's training runs cannot
    identify the model (``_unidentified_folds``), or are too few for its
    parameters, the k-fold split is replaced by leave-one-out and a note
    says so; when leave-one-out cannot identify it either, no figures are
    reported (NaN, with a note), never an R²_cv from a model the training
    runs could not fit.

    Returns ``None`` if there are fewer than 4 runs. ``k_folds=None``
    chooses ``min(n, 5)``; pass ``k_folds=n`` for true leave-one-out
    (which matches the PRESS-based predicted_r_squared up to numeric noise).
    """
    valid_runs = [r for r in runs if r.run_id in responses]
    n = len(valid_runs)
    if n < 4:
        return None

    if k_folds is None:
        k_folds = min(n, 5)
    k_folds = max(2, min(k_folds, n))
    if seed is None:
        seed = CV_DEFAULT_SEED

    # The parameters the model has on these runs: the rank of its design
    # matrix, not its column count. A two-level factor's square is a column
    # of ones, and an aliased column adds nothing, so neither is a parameter
    # (as in fit_rsm and compute_model_adequacy, DOE-031; DOE-034 F4).
    X_full, _ = _build_design_matrix(valid_runs, factor_names, factors, model_type,
                                     blocks=fit_blocks(valid_runs))
    n_params = int(np.linalg.matrix_rank(X_full))
    notes: list[str] = []
    # Each fold trains on roughly (k-1)/k of n. Need at least n_params + 1.
    min_train = n - (n // k_folds + (1 if n % k_folds else 0))
    if min_train <= n_params:
        if n - 1 <= n_params:
            return CrossValidation(
                model_type=model_type, k=k_folds, n_observations=n,
                rmse=float("nan"), mae=float("nan"), r_squared_cv=float("nan"),
                seed=seed,
                notes=[
                    f"Skipped: training fold size {min_train} <= parameters {n_params}. "
                    "Use --no-rsm or supply more runs."
                ],
            )
        notes.append(
            f"{k_folds} folds leave {min_train} training runs for {n_params} "
            f"parameters: used leave-one-out ({n} folds) instead."
        )
        k_folds = n

    fold_assignments = cv_fold_indices(n, k_folds, seed)
    bad = _unidentified_folds(X_full, fold_assignments)
    if bad and k_folds < n:
        notes.append(
            f"With seed {seed}, the training runs of fold(s) "
            f"{', '.join(str(i) for i in bad)} of {k_folds} cannot identify the "
            f"{model_type} model: used leave-one-out ({n} folds) instead."
        )
        k_folds = n
        fold_assignments = cv_fold_indices(n, k_folds, seed)
        bad = _unidentified_folds(X_full, fold_assignments)
    if bad:
        held = sorted(valid_runs[int(i)].run_id
                      for b in bad for i in fold_assignments[b])
        notes.append(
            f"Skipped: without run(s) {held} the remaining runs cannot identify "
            f"the {model_type} model, so no cross-validated figures are reported."
        )
        return CrossValidation(
            model_type=model_type, k=k_folds, n_observations=n,
            rmse=float("nan"), mae=float("nan"), r_squared_cv=float("nan"),
            seed=seed, notes=notes,
        )

    grand_mean = float(_np.mean([responses[r.run_id] for r in valid_runs]))
    ss_total = float(_np.sum(
        (_np.array([responses[r.run_id] for r in valid_runs]) - grand_mean) ** 2
    ))

    fold_records: list[CrossValidationFold] = []
    pred_errs_squared = 0.0
    abs_errs_total = 0.0
    n_predicted = 0
    for fold_idx, holdout_idx in enumerate(fold_assignments):
        held_set = set(int(i) for i in holdout_idx)
        train_runs = [r for i, r in enumerate(valid_runs) if i not in held_set]
        test_runs = [valid_runs[i] for i in holdout_idx]
        train_model = fit_rsm(train_runs, responses, factor_names, factors,
                              model_type=model_type)
        # Predict each test run, coded and expanded as the fit's design matrix.
        # With the training fit's block term, so a held-out run gets its
        # block's shift, as the run itself had.
        fold_preds = predict_runs(train_model.coefficients, test_runs,
                                  factor_names, factors, model_type,
                                  blocks=train_model.blocks)
        preds: list[float] = []
        actuals: list[float] = []
        held_ids: list[int] = []
        for run, pred in zip(test_runs, fold_preds):
            actual = float(responses[run.run_id])
            preds.append(float(pred))
            actuals.append(actual)
            held_ids.append(run.run_id)
            err = pred - actual
            pred_errs_squared += err * err
            abs_errs_total += abs(err)
            n_predicted += 1
        fold_records.append(CrossValidationFold(
            fold_index=fold_idx,
            held_out_run_ids=held_ids,
            predictions=preds,
            actuals=actuals,
        ))

    rmse = float(_np.sqrt(pred_errs_squared / n_predicted))
    mae = abs_errs_total / n_predicted
    r_squared_cv = 1.0 - pred_errs_squared / ss_total if ss_total > 0 else 0.0

    return CrossValidation(
        model_type=model_type,
        k=k_folds,
        n_observations=n,
        rmse=rmse,
        mae=mae,
        r_squared_cv=float(r_squared_cv),
        folds=fold_records,
        seed=seed,
        notes=notes,
    )


# numpy already imported at module top
_np = np


def characterize_stationary_point(
    model: RSMModel,
    factor_names: list[str],
    factors: list[Factor],
    ridge_tolerance: float = 0.05,
) -> StationaryPoint | None:
    """Classify the stationary point of a fitted quadratic RSM.

    The fit is taken in coded space (each factor in [-1, 1]). The
    stationary point x* satisfies ∇y(x*) = 0; its nature is decided by
    the eigenvalues of the Hessian H of the quadratic form.

    Returns ``None`` if the model has no quadratic terms (so no
    characterization is possible).

    A factor with more than two levels coded by its levels has no
    coordinate, so it is left out: the point is the stationary point of
    the surface averaged over its levels (all its effect-coded columns at 0).
    """
    coefs = model.coefficients
    factor_map = {f.name: f for f in factors}
    # A factor coded by its levels (categorical, or with levels that are not
    # numbers) has no coded value between them to report: it is left out,
    # at the average of its levels, and the point says so.
    left_out = [f for f in factor_names
                if f in factor_map and not _is_numeric_coded(factor_map[f])]
    factor_names = [f for f in factor_names if f not in left_out]
    n = len(factor_names)
    if n == 0:
        return None
    notes = []
    if left_out:
        notes.append(f"{', '.join(left_out)} {'is' if len(left_out) == 1 else 'are'} "
                     "categorical, so the point is located with "
                     f"{'it' if len(left_out) == 1 else 'them'} averaged over "
                     f"{'its' if len(left_out) == 1 else 'their'} levels.")
    if model.pooled_squares and any(f"{f}^2" in model.pooled_squares for f in factor_names):
        return StationaryPoint(
            nature="not determined", coded_location={}, natural_location={},
            predicted_value=float("nan"), eigenvalues=[], eigenvectors=[],
            factor_order=[], inside_design_region=False,
            notes=[model.curvature_note() + "."])

    # Hessian: H_ii = 2 * coef of x_i^2;  H_ij = coef of x_i*x_j  (i!=j)
    H = np.zeros((n, n), dtype=float)
    has_quadratic_term = False
    for i, fi in enumerate(factor_names):
        sq = coefs.get(f"{fi}^2")
        if sq is not None:
            H[i, i] = 2.0 * sq
            has_quadratic_term = True
        for j in range(i + 1, n):
            fj = factor_names[j]
            cross = coefs.get(f"{fi}*{fj}")
            if cross is None:
                cross = coefs.get(f"{fj}*{fi}")
            if cross is not None:
                H[i, j] = float(cross)
                H[j, i] = float(cross)
                has_quadratic_term = True
    if not has_quadratic_term:
        return None

    b = np.array([coefs.get(fname, 0.0) for fname in factor_names], dtype=float)
    y0 = coefs.get("intercept", 0.0)

    try:
        eigvals, eigvecs = np.linalg.eigh(H)  # symmetric: real, sorted ascending
    except np.linalg.LinAlgError:
        return None
    eigvals = np.real(eigvals)

    max_abs = float(np.max(np.abs(eigvals))) if eigvals.size else 0.0
    if max_abs == 0:
        return StationaryPoint(
            nature="flat",
            coded_location={f: 0.0 for f in factor_names},
            natural_location=_decode_settings({f: 0.0 for f in factor_names}, factor_names, factors),
            predicted_value=float(y0),
            eigenvalues=[0.0] * n,
            eigenvectors=eigvecs.tolist(),
            factor_order=list(factor_names),
            inside_design_region=True,
            ridge_direction=None,
            notes=notes,
        )

    # Threshold for "near-zero" eigenvalue → ridge.
    near_zero = np.abs(eigvals) < ridge_tolerance * max_abs
    pos = (eigvals > 0) & ~near_zero
    neg = (eigvals < 0) & ~near_zero

    # Solve H x* = -b in the eigenbasis over the well-defined axes only: a
    # near-zero eigenvalue is left out, so the point is the minimum-norm
    # stationary point along the other axes (the point of the ridge nearest
    # the centre). Inverting an eigenvalue that is zero to rounding sent the
    # point 1e13 coded units away (DOE-034 F21).
    slopes = eigvecs.T @ b                  # the gradient along each axis
    along = np.zeros(n)
    along[~near_zero] = -slopes[~near_zero] / eigvals[~near_zero]
    x_star = eigvecs @ along

    # Along a near-zero axis the stationary point is where the slope is
    # spent: at the axis' own -slope/eigenvalue when that eigenvalue is not
    # zero to rounding, nowhere when it is and the slope is not. Myers,
    # Montgomery and Anderson-Cook tell a stationary ridge (that point in
    # the design region) from a rising ridge (it far outside: the response
    # keeps rising, or falling, along the ridge) by where that point lies.
    scale = max(max_abs, float(np.max(np.abs(b))))
    full = along.copy()
    finite = True
    for i in np.flatnonzero(near_zero):
        if abs(slopes[i]) <= 1e-9 * scale:
            continue
        if abs(eigvals[i]) <= 1e-9 * max_abs:
            finite = False
            break
        full[i] = -slopes[i] / eigvals[i]
    x_full = eigvecs @ full
    full_inside = finite and bool(np.all(np.abs(x_full) <= 1.0 + 1e-9))

    ridge_direction = None
    remote = False
    if near_zero.any():
        # Pick the eigenvector with the smallest |λ| as the ridge axis.
        idx = int(np.argmin(np.abs(eigvals)))
        ridge_vec = eigvecs[:, idx]
        ridge_direction = {fname: float(ridge_vec[i]) for i, fname in enumerate(factor_names)}
        if pos.any() == neg.any():
            nature = "saddle"
        elif full_inside:
            nature = "stationary_ridge"
            notes.append(
                "The surface is nearly flat along the ridge axis: the "
                f"{'maximum' if neg.any() else 'minimum'} is a ridge of settings "
                "that give about the same response, not a single point.")
        else:
            remote = True
            nature = "rising_ridge" if neg.any() else "falling_ridge"
            notes.append(
                f"The response keeps {'rising' if neg.any() else 'falling'} along "
                "the ridge axis, with no stationary point in the design region; "
                "the location is the point of the ridge nearest the design centre.")
        if finite and not remote:
            x_star = x_full
    else:
        if pos.all():
            nature = "minimum"
        elif neg.all():
            nature = "maximum"
        else:
            nature = "saddle"

    # Predicted value at x*: y0 + b·x* + 0.5 x*ᵀ H x*
    y_star = float(y0 + b @ x_star + 0.5 * x_star @ H @ x_star)
    coded_location = {fname: float(x_star[i]) for i, fname in enumerate(factor_names)}
    inside = not remote and bool(np.all(np.abs(x_star) <= 1.0 + 1e-9))

    return StationaryPoint(
        nature=nature,
        coded_location=coded_location,
        natural_location=_decode_settings(coded_location, factor_names, factors),
        predicted_value=y_star,
        eigenvalues=[float(v) for v in eigvals],
        eigenvectors=eigvecs.T.tolist(),  # row i is eigenvector i, aligned with eigvals[i]
        factor_order=list(factor_names),
        inside_design_region=inside,
        ridge_direction=ridge_direction,
        notes=notes,
    )


def _decode_settings(
    coded: dict[str, float],
    factor_names: list[str],
    factors: list[Factor],
) -> dict[str, str]:
    """Convert coded-space coordinates back to natural factor units.

    A whole-number factor is rounded but not clamped: a stationary point
    can lie outside the design region, and ``inside_design_region`` says so.
    """
    factor_map = {f.name: f for f in factors}
    out: dict[str, str] = {}
    for fname in factor_names:
        factor = factor_map.get(fname)
        coded_val = coded.get(fname, 0.0)
        if factor is None:
            out[fname] = f"{coded_val:.4f}"
            continue
        if factor.type in ("continuous", "ordinal"):
            try:
                out[fname] = format_level(
                    factor, _decode_factor_value(coded_val, factor), clamp=False,
                )
            except ValueError:
                out[fname] = f"{coded_val:.4f}"
        else:
            out[fname] = _decode_categorical(coded_val, factor)
    return out


def steepest_ascent(
    model: RSMModel,
    factor_names: list[str],
    factors: list[Factor],
    direction: str = "maximize",
    n_steps: int = 10,
) -> list[dict[str, object]]:
    """Generate a steepest ascent/descent pathway from a linear RSM model.

    The gradient in coded space is the vector of linear coefficients.
    Returns a list of dicts, each with factor settings at that step. The
    path is meant to leave the design region, so a whole-number factor's
    setting is rounded but not clamped to its levels. A factor coded by its
    levels (categorical, with two levels or more) has no gradient: it is
    held at the level whose effect is best in *direction*, on every step
    from step 0, and its effect is added once and left out of the gradient's
    normalisation (a path of steepest ascent exists only over continuous
    factors). Each step's predicted value is the model's at the settings
    printed: a whole-number factor's rounded setting, not the unrounded
    point (DOE-034 F20, F22).
    """
    coefs = model.coefficients
    factor_map = {f.name: f for f in factors}
    sign = -1.0 if direction == "minimize" else 1.0

    held: dict[str, str] = {}
    held_effect = 0.0
    for fname in factor_names:
        factor = factor_map[fname]
        if not _is_numeric_coded(factor):
            effects = {
                lv: sum(float(coefs.get(c, 0.0)) * v for c, v in
                        zip(_factor_columns(factor), _encode_columns(lv, factor)))
                for lv in _coded_levels(factor)
            }
            held[fname] = max(effects, key=lambda lv: sign * effects[lv])
            held_effect += effects[held[fname]]

    # Gradient = linear coefficients
    gradient = np.array([0.0 if fname in held else coefs.get(fname, 0.0)
                         for fname in factor_names])
    if direction == "minimize":
        gradient = -gradient

    # Normalize so the largest step equals 1 coded unit
    max_grad = np.max(np.abs(gradient))
    if max_grad == 0:
        return []
    step_vector = gradient / max_grad

    pathway = []
    for step in range(n_steps + 1):
        coded_point = step_vector * step * 0.5  # 0.5 coded units per step
        settings = {}
        predicted = coefs.get("intercept", 0.0) + held_effect
        for i, fname in enumerate(factor_names):
            factor = factor_map[fname]
            if fname in held:
                settings[fname] = held[fname]
                continue
            # Decode to natural units, over the factor's whole range, and
            # predict at the setting written (rounded for a whole number).
            settings[fname] = format_level(
                factor, _decode_factor_value(coded_point[i], factor), clamp=False)
            predicted += coefs.get(fname, 0.0) * _encode_factor_value(
                settings[fname], factor)

        pathway.append({
            "step": step,
            "settings": settings,
            "predicted_value": float(predicted),
        })

    return pathway
