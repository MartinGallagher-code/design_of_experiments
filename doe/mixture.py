# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Scheffé canonical-form analysis for mixture designs.

For a mixture experiment the components are constrained to sum to 1
(``x_1 + x_2 + ... + x_q = 1``), so the standard linear model
``y = β_0 + Σ β_i x_i`` has a column-space collinearity — the intercept
is linearly dependent on the component columns. The canonical Scheffé
forms drop the intercept and write the model entirely in components:

* **linear**     ``y = Σ β_i x_i``
* **quadratic**  ``y = Σ β_i x_i + Σ_{i<j} β_{ij} x_i x_j``

The model is fitted to the components' values as the runs record them, in
the factors' own units. When those are proportions (levels 0 and 1), each
β_i is the predicted response at the *pure i-th component* and β_{ij}
captures the synergistic / antagonistic effect of blending i and j (the
blend's excess at the 50:50 point is β_{ij}/4). In other units the
coefficients scale with them: with levels 0 and 100 (percentages adding to
100) the pure component predicts 100·β_i and β_{ij} is per percent squared,
so the 50:50 excess is 2500·β_{ij}. With a lower level that is not 0 the
coefficients are not these simple quantities at all; ``optimize_on_simplex``
and ``doe predict`` map each point through the levels, so their results do
not depend on the units.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

import numpy as np

from .models import ExperimentRun, Factor


@dataclass
class ScheffeTerm:
    label: str                 # "x1", "x1*x2", ...
    coefficient: float
    std_error: float | None = None
    t_value: float | None = None
    p_value: float | None = None


@dataclass
class ScheffeModel:
    response_name: str
    model_form: str            # "linear" | "quadratic"
    component_names: list[str]
    n_observations: int
    n_parameters: int
    r_squared: float
    adj_r_squared: float
    residual_ms: float
    terms: list[ScheffeTerm] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # The terms the runs cannot estimate (a component no run contains, a
    # pair never blended): their coefficients are the least-squares fit's
    # arbitrary minimum-norm choice, not estimates (DOE-034 F25).
    not_estimable: list[str] = field(default_factory=list)


def fit_scheffe(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    component_names: list[str],
    response_name: str = "",
    model_form: str = "quadratic",
) -> ScheffeModel | None:
    """Fit a Scheffé canonical form (no intercept) to mixture runs.

    Parameters
    ----------
    runs
        ExperimentRun list — only those whose ``run_id`` is in
        ``responses`` are used.
    responses
        Mapping ``run_id -> y``.
    component_names
        Mixture component names in the order their coefficients should
        appear in the report.
    model_form
        ``"linear"`` (one term per component) or ``"quadratic"`` (linear
        plus all binary blends).
    """
    if model_form not in ("linear", "quadratic"):
        raise ValueError(
            f"model_form must be 'linear' or 'quadratic', got {model_form!r}"
        )

    valid = [r for r in runs if r.run_id in responses]
    if not valid:
        return None
    q = len(component_names)
    if q < 2:
        return None

    rows = np.zeros((len(valid), len(scheffe_labels(component_names, model_form))))
    y = np.zeros(len(valid))
    for i, run in enumerate(valid):
        try:
            x = [float(run.factor_values[c]) for c in component_names]
        except (TypeError, ValueError, KeyError):
            return None
        rows[i] = scheffe_row(x, model_form)
        y[i] = float(responses[run.run_id])

    # Least-squares fit (no intercept — the constraint absorbs it)
    try:
        beta, *_ = np.linalg.lstsq(rows, y, rcond=None)
    except np.linalg.LinAlgError:
        return None
    labels = scheffe_labels(component_names, model_form)
    # A coefficient is estimable when its unit vector lies in the row space
    # of the design matrix (Searle, Linear Models): the projection onto that
    # space, pinv(X) X (the least-squares solution of X B = X), leaves it
    # unchanged, so its diagonal entry is 1.
    # A term that is not (no run contains the component) gets the fit's
    # minimum-norm value (0 for a component no run contains), which the
    # model's notes say is not an estimate.
    projection = np.linalg.lstsq(rows, rows, rcond=None)[0]
    estimable = np.abs(np.diag(projection) - 1.0) < 1e-8
    not_estimable = [label for label, ok in zip(labels, estimable) if not ok]
    n = len(valid)
    # The parameters the runs estimate: the rank of the design matrix.
    p = int(np.linalg.matrix_rank(rows))
    est_notes = [
        f"{', '.join(not_estimable)}: not estimable, because the runs do not "
        "vary it on its own (a component no run contains, or a pair no run "
        "blends); the coefficient shown is not an estimate, and the model "
        "cannot predict blends that depend on it."
    ] if not_estimable else []
    if n <= p:
        return ScheffeModel(
            response_name=response_name,
            model_form=model_form,
            component_names=list(component_names),
            n_observations=n, n_parameters=p,
            r_squared=float("nan"),
            adj_r_squared=float("nan"),
            residual_ms=float("nan"),
            terms=[ScheffeTerm(label=label, coefficient=float(b))
                   for label, b in zip(labels, beta)],
            notes=[
                f"Saturated fit (n={n} <= p={p}); coefficients reported "
                "without t-tests."
            ] + est_notes,
            not_estimable=not_estimable,
        )

    y_pred = rows @ beta
    residuals = y - y_pred
    sse = float(np.sum(residuals ** 2))
    sst = float(np.sum((y - np.mean(y)) ** 2))
    df_error = n - p
    mse = sse / df_error if df_error > 0 else 0.0
    r2 = 1.0 - sse / sst if sst > 0 else 0.0
    adj_r2 = 1.0 - (sse / df_error) / (sst / (n - 1)) if sst > 0 and df_error > 0 and n > 1 else r2

    # Standard errors via (X'X)^-1 * MSE
    try:
        cov = mse * np.linalg.pinv(rows.T @ rows)
        se = np.sqrt(np.maximum(np.diag(cov), 0.0))
    except np.linalg.LinAlgError:
        se = np.full(rows.shape[1], np.nan)

    try:
        from scipy.stats import t as _t
    except Exception:
        _t = None

    terms: list[ScheffeTerm] = []
    for i, label in enumerate(labels):
        s = float(se[i]) if np.isfinite(se[i]) and estimable[i] else None
        t_val = (float(beta[i] / s) if s and s > 0 else None)
        p_val = None
        if _t is not None and t_val is not None and df_error > 0:
            p_val = float(2.0 * (1.0 - _t.cdf(abs(t_val), df=df_error)))
        terms.append(ScheffeTerm(
            label=label,
            coefficient=float(beta[i]),
            std_error=s,
            t_value=t_val,
            p_value=p_val,
        ))

    return ScheffeModel(
        response_name=response_name,
        model_form=model_form,
        component_names=list(component_names),
        n_observations=n,
        n_parameters=p,
        r_squared=r2,
        adj_r_squared=adj_r2,
        residual_ms=mse,
        terms=terms,
        notes=est_notes,
        not_estimable=not_estimable,
    )


def is_mixture_operation(operation: str) -> bool:
    return operation in ("mixture_simplex_lattice", "mixture_simplex_centroid")


def scheffe_form(n_components: int, n_runs: int) -> str:
    """The Scheffé form ``doe analyze``, ``doe optimize`` and ``doe predict`` fit.

    Quadratic when there is at least one run more than the quadratic form
    has terms (``q + q(q-1)/2``), so one degree of freedom is left for the
    noise; linear otherwise.
    """
    n_quad = n_components + n_components * (n_components - 1) // 2
    return "quadratic" if n_runs >= n_quad + 1 else "linear"


def scheffe_labels(component_names: list[str], model_form: str) -> list[str]:
    """The form's terms, in coefficient order: each component, then each
    pair ``a*b`` for the quadratic form."""
    labels = list(component_names)
    if model_form == "quadratic":
        labels += [f"{a}*{b}" for a, b in combinations(component_names, 2)]
    return labels


def scheffe_row(x: list[float], model_form: str) -> np.ndarray:
    """One row of the Scheffé design matrix: the components' values, then
    (quadratic form) the product of each pair."""
    row = list(x)
    if model_form == "quadratic":
        row += [x[a] * x[b] for a, b in combinations(range(len(x)), 2)]
    return np.array(row, dtype=float)


def component_span(factors: list[Factor]) -> tuple[np.ndarray, np.ndarray]:
    """Each component's value at proportion 0 and its change from 0 to 1.

    The mapping the mixture designs use (``design._mixture_simplex_*``): a
    component at proportion ``p`` is set to ``levels[0] + p * (levels[1] -
    levels[0])``, so levels 0 and 100 make the components percentages that
    add to 100.
    """
    lows = np.array([float(f.levels[0]) for f in factors])
    highs = np.array([float(f.levels[1]) for f in factors])
    return lows, highs - lows


def proportions(values: list[float], factors: list[Factor]) -> np.ndarray:
    """Settings in the factors' units as proportions (``component_span``)."""
    lows, spans = component_span(factors)
    return (np.array(values, dtype=float) - lows) / spans


@dataclass
class SimplexOptimum:
    """Where a Scheffé model is best on the simplex."""
    proportions: list[float]           # each component's share, adding to 1
    settings: dict[str, float]         # the same point in the factors' units
    predicted_value: float


def optimize_on_simplex(
    model: ScheffeModel,
    factors: list[Factor],
    direction: str = "maximize",
) -> SimplexOptimum:
    """The best point of *model* where every component is >= 0 and they add to 1.

    The Scheffé model is a quadratic in the proportions, and the simplex is
    a polytope, so its best point is a stationary point of the model on one
    of the simplex's faces (a vertex, an edge, ...; the whole simplex is a
    face too): every point lies inside exactly one face, and a best point
    inside a face is stationary along it. Each face (a set ``S`` of
    components, the others 0) is solved exactly, from the Lagrange
    conditions ``g_S + H_SS p_S = λ·1`` and ``Σ p_S = 1``; the candidates
    with every share >= 0 are compared and the best kept. A face on which
    the model is flat in some direction has no single stationary point, but
    then its best value is also reached on a smaller face, so it is skipped.
    Ties go to the face with fewer components.

    *factors* are the components, in the model's order; their first two
    levels give the units (``component_span``).
    """
    q = len(model.component_names)
    beta = np.array([t.coefficient for t in model.terms], dtype=float)
    lows, spans = component_span(factors)

    # The model in the factors' units: y = b·x + ½ xᵀ H x, H's diagonal 0.
    b = beta[:q]
    hess_x = np.zeros((q, q))
    if model.model_form == "quadratic":
        for k, (i, j) in enumerate(combinations(range(q), 2)):
            hess_x[i, j] = hess_x[j, i] = beta[q + k]
    # x = lows + spans·p, so in the proportions y = c + g·p + ½ pᵀ H p.
    c = float(b @ lows + 0.5 * lows @ hess_x @ lows)
    g = spans * (b + hess_x @ lows)
    hess = hess_x * np.outer(spans, spans)

    sign = -1.0 if direction == "minimize" else 1.0
    best_p: np.ndarray | None = None
    best_value = 0.0
    for size in range(1, q + 1):
        for face in combinations(range(q), size):
            idx = list(face)
            kkt = np.zeros((size + 1, size + 1))
            kkt[:size, :size] = hess[np.ix_(idx, idx)]
            kkt[:size, size] = -1.0
            kkt[size, :size] = 1.0
            rhs = np.append(-g[idx], 1.0)
            try:
                solution = np.linalg.solve(kkt, rhs)
            except np.linalg.LinAlgError:
                continue  # flat along the face: a smaller face does as well
            shares = solution[:size]
            if shares.min() < -1e-9:
                continue  # the face's stationary point is outside it
            p = np.zeros(q)
            p[idx] = np.clip(shares, 0.0, None)
            p /= p.sum()
            value = sign * float(c + g @ p + 0.5 * p @ hess @ p)
            if best_p is None or value > best_value + 1e-12 * max(1.0, abs(best_value)):
                best_p, best_value = p, value

    # Every vertex is a candidate (its system always solves), so one is kept.
    assert best_p is not None
    settings = lows + spans * best_p
    return SimplexOptimum(
        proportions=[float(v) for v in best_p],
        settings={name: float(v) for name, v in zip(model.component_names, settings)},
        predicted_value=sign * best_value,
    )
