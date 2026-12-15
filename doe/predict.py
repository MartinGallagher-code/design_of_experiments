# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""What the fitted model says at given settings, and how sure it is.

``doe predict`` fits the model ``doe optimize`` would use for a response
(``optimize.choose_model``) and gives its value at points named with
``--at``, or over a grid of two factors, each with an interval. For a
mixture design that is the Scheffé model (``doe.mixture``), and a point
whose proportions do not add to 1 is flagged as an extrapolation.

For an ordinary least-squares fit to ``n`` runs, with ``r`` independent
terms (the rank of the design matrix ``X``) and residual standard deviation
``s`` on ``n - r`` degrees of freedom, the value at a point ``x0`` (coded as
the fit codes it) has

* a **prediction interval**, where one new run at ``x0`` should land:
  ``ŷ ± t(1 - α/2, n - r) · s · √(1 + h)``, and
* a **confidence interval** for the mean response at ``x0``:
  ``ŷ ± t(1 - α/2, n - r) · s · √h``,

where ``h = x0ᵀ(XᵀX)⁺x0`` is the point's leverage. ``h`` is computed from
the singular value decomposition of ``X``, not by inverting ``XᵀX``.

A point is flagged as an **extrapolation** when a numeric factor is outside
the range the runs cover, a categorical factor is at a level no run used, or
(inside every range) its leverage is above every run's: the region the runs
cover is not a box, and a point beyond all of them is predicted from a
distance.

When the runs cannot tell some of the model's terms apart (a quadratic
model on a two-level design with centre points, whose squared terms are
then the same column), the value at a point that needs them apart is not
determined by the data. It is still given, as the surface ``doe optimize``
uses has it, but with no interval and a note saying why.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .levels import format_level, is_whole_number
from .mixture import is_mixture_operation, proportions, scheffe_form, scheffe_labels, scheffe_row
from .models import ExperimentRun, Factor
from .optimize import choose_model
from .rsm import RSMModel, _build_design_matrix

KINDS = ("prediction", "confidence", "both")

# A point counts as further out than the runs when its leverage exceeds the
# largest run's by more than rounding.
_LEVERAGE_SLACK = 1e-9
# A point is estimable when it lies in the row space of X to this relative
# tolerance.
_ESTIMABLE_TOL = 1e-9


class PredictError(ValueError):
    """A request ``doe predict`` cannot answer. The message says why."""


def numeric_levels(factor: Factor) -> list[float] | None:
    """The factor's levels as numbers when the fit codes it as a number.

    The same test ``rsm._encode_factor_value`` makes: a continuous or
    ordinal factor whose levels all read as numbers. Anything else is coded
    by its levels, so a setting for it must be one of them.
    """
    if factor.type not in ("continuous", "ordinal"):
        return None
    try:
        return [float(lv) for lv in factor.levels]
    except ValueError:
        return None


def parse_setting(factor: Factor, raw: str) -> float | str:
    """Read *raw* as a setting for *factor*, or raise ``PredictError``."""
    if numeric_levels(factor) is not None:
        try:
            value = float(raw)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            raise PredictError(f"'{raw}' is not a number, and {factor.name} is numeric")
        return value
    if raw not in factor.levels:
        raise PredictError(f"'{raw}' is not one of {factor.name}'s levels: "
                           + ", ".join(factor.levels))
    return raw


def parse_assignments(text: str, factors: dict[str, Factor], what: str) -> dict[str, float | str]:
    """Read ``'f1=v1,f2=v2'`` into settings, or raise ``PredictError``.

    *what* names the option, for the message (``--at``, ``--hold``).
    """
    settings: dict[str, float | str] = {}
    for part in text.split(","):
        name, sep, value = (s.strip() for s in part.partition("="))
        if not sep or not name or not value:
            raise PredictError(f"{what} '{text}': each setting is written NAME=VALUE")
        if name not in factors:
            raise PredictError(f"{what} '{text}': there is no factor '{name}' "
                               f"(the factors are: {', '.join(factors)})")
        if name in settings:
            raise PredictError(f"{what} '{text}' gives {name} twice")
        settings[name] = parse_setting(factors[name], value)
    return settings


def centre(factor: Factor) -> float | None:
    """The middle of a numeric factor's range, whole for a whole-number
    factor; None for a categorical factor, which has no middle."""
    levels = numeric_levels(factor)
    if levels is None:
        return None
    middle = (min(levels) + max(levels)) / 2.0
    if is_whole_number(factor):
        return float(format_level(factor, middle))
    return middle


def axis_values(factor: Factor, steps: int) -> list[float | str]:
    """A grid axis: *steps* evenly spaced values over a numeric factor's range,
    as whole numbers for a whole-number factor (so there can be fewer), or a
    categorical factor's levels."""
    levels = numeric_levels(factor)
    if levels is None:
        return list(factor.levels)
    values: list[float | str] = []
    for v in np.linspace(min(levels), max(levels), steps):
        value = float(format_level(factor, float(v))) if is_whole_number(factor) else float(v)
        if value not in values:
            values.append(value)
    return values


def format_setting(value: float | str) -> str:
    """A setting as text: a whole number without its ``.0``, other numbers to
    six significant digits, a level as written."""
    if isinstance(value, str):
        return value
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return f"{value:.6g}"


def json_setting(value: float | str) -> float | int | str:
    """A setting for JSON: a whole number as an integer, at full precision."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return int(value)
    return value


def half_widths(t: float, s: float, leverage: float) -> tuple[float, float]:
    """Half the width of the prediction interval and of the confidence interval."""
    return t * s * math.sqrt(1.0 + leverage), t * s * math.sqrt(leverage)


@dataclass
class Prediction:
    """The model's value at one point, and what is known about it."""
    settings: dict[str, float | str]
    predicted: float
    leverage: float | None
    prediction_interval: tuple[float, float] | None
    confidence_interval: tuple[float, float] | None
    extrapolation: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class Predictor:
    """The model ``doe optimize`` uses for one response, ready to predict from."""

    def __init__(
        self,
        valid_runs: list[ExperimentRun],
        responses: dict[int, float],
        factor_names: list[str],
        factors: list[Factor],
        operation: str = "",
    ) -> None:
        self.factor_names = list(factor_names)
        self.factor_map = {f.name: f for f in factors}
        # The block ids the response surface has a term for (none for a
        # mixture's Scheffé model, or runs in one block).
        self.blocks: list[int] = []
        y = np.array([responses[r.run_id] for r in valid_runs], dtype=float)
        # A mixture is predicted from its Scheffé model, the one doe optimize
        # searches the simplex with: no intercept, so its residual degrees of
        # freedom are n minus the Scheffé terms, not the response surface's.
        self.mixture_form = (scheffe_form(len(factor_names), len(valid_runs))
                             if is_mixture_operation(operation) else None)
        if self.mixture_form is not None:
            self.label = f"Scheffé {self.mixture_form}"
            self.terms = scheffe_labels(self.factor_names, self.mixture_form)
            X = np.array([self._row({n: float(r.factor_values[n]) for n in factor_names})
                          for r in valid_runs])
            self.beta = np.linalg.lstsq(X, y, rcond=None)[0]
        else:
            model: RSMModel
            model, self.label = choose_model(valid_runs, responses, factor_names, factors)
            self.blocks = model.blocks
            X, self.terms = _build_design_matrix(valid_runs, factor_names, factors, self.label,
                                                 blocks=self.blocks)
            self.beta = np.array([model.coefficients[t] for t in self.terms])
        self.n_runs = len(y)

        # The same rank lstsq gives (rcond=None): singular values below
        # eps · max(n, p) of the largest are zero.
        _u, sv, vt = np.linalg.svd(X, full_matrices=False)
        cutoff = sv.max(initial=0.0) * max(X.shape) * np.finfo(float).eps
        self.rank = int(np.sum(sv > cutoff))
        self.residual_df = self.n_runs - self.rank
        if self.residual_df < 1:
            raise PredictError(
                f"too few runs for an interval: the {self.label} model has "
                f"{self.rank} independent terms and there are {self.n_runs} runs "
                f"with a value, so none is left to estimate the noise; it needs "
                f"at least {self.rank + 1}")
        self._v = vt[: self.rank].T
        self._sv = sv[: self.rank]
        residuals = y - X @ self.beta
        self.residual_sd = math.sqrt(float(residuals @ residuals) / self.residual_df)
        # The runs lie on the surface to rounding: no noise is left to see.
        self.exact_fit = self.residual_sd <= 1e-10 * float(np.max(np.abs(y)))
        self.run_leverage_max = float(np.max(self._leverage(X)))

        # The region the runs cover: each numeric factor's range, each
        # categorical factor's levels.
        self.run_range: dict[str, tuple[float, float]] = {}
        self.run_levels: dict[str, set[str]] = {}
        for name in self.factor_names:
            values = [r.factor_values[name] for r in valid_runs]
            if numeric_levels(self.factor_map[name]) is not None:
                numbers = [float(v) for v in values]
                self.run_range[name] = (min(numbers), max(numbers))
            else:
                self.run_levels[name] = set(values)

    def _leverage(self, rows: np.ndarray) -> np.ndarray:
        """``x0ᵀ(XᵀX)⁺x0`` for each row."""
        return np.sum((rows @ self._v / self._sv) ** 2, axis=1)

    def _row(self, settings: dict[str, float | str]) -> np.ndarray:
        """*settings* coded and expanded exactly as the fit's design matrix.

        Block 0 is none of the design's blocks (they count from 1), so with
        a block term the prediction is the average over the blocks.
        """
        if self.mixture_form is not None:
            return scheffe_row([float(settings[n]) for n in self.factor_names],
                               self.mixture_form)
        run = ExperimentRun(run_id=0, block_id=0, factor_values={
            name: value if isinstance(value, str) else repr(value)
            for name, value in settings.items()
        })
        X, _ = _build_design_matrix([run], self.factor_names,
                                    list(self.factor_map.values()), self.label,
                                    blocks=self.blocks)
        return X[0]

    def predict(self, settings: dict[str, float | str], level: float) -> Prediction:
        """The model at *settings* (every factor named), with intervals at *level*."""
        x0 = self._row(settings)
        predicted = float(x0 @ self.beta)
        notes: list[str] = []
        extrapolation: list[str] = []
        for name in self.factor_names:
            value = settings[name]
            factor = self.factor_map[name]
            if isinstance(value, str):
                if value not in self.run_levels[name]:
                    extrapolation.append(f"{name} = {value} is a level no run used")
                continue
            low, high = self.run_range[name]
            if value < low or value > high:
                extrapolation.append(
                    f"{name} = {format_setting(value)} is outside the runs' range, "
                    f"{format_setting(low)} to {format_setting(high)}")
            # A mixture's components are proportions, never rounded (design.py).
            if (is_whole_number(factor) and not value.is_integer()
                    and self.mixture_form is None):
                notes.append(f"{name} takes whole numbers, so "
                             f"{format_setting(value)} is not a setting it can run")
        if self.mixture_form is not None:
            total = float(np.sum(proportions(
                [float(settings[n]) for n in self.factor_names],
                [self.factor_map[n] for n in self.factor_names])))
            if abs(total - 1.0) > 1e-6:
                extrapolation.append(
                    f"the components' proportions add to {total:.6g}, not 1, so the "
                    f"point is not a mixture of them (it is off the simplex)")

        projected = self._v @ (self._v.T @ x0)
        if np.linalg.norm(x0 - projected) > _ESTIMABLE_TOL * max(1.0, float(np.linalg.norm(x0))):
            notes.append("the runs cannot tell apart the model terms this point "
                         "depends on, so the value here is not determined by the "
                         "data and there is no interval")
            return Prediction(settings, predicted, None, None, None, extrapolation, notes)

        leverage = float(self._leverage(x0[np.newaxis, :])[0])
        if not extrapolation and leverage > self.run_leverage_max + _LEVERAGE_SLACK:
            extrapolation.append(
                f"every factor is inside the runs' range, but the point is further "
                f"from the runs than any of them (leverage {leverage:.3g}, "
                f"the runs' largest {self.run_leverage_max:.3g})")
        pi_half, ci_half = half_widths(self.t_quantile(level), self.residual_sd, leverage)
        return Prediction(
            settings, predicted, leverage,
            (predicted - pi_half, predicted + pi_half),
            (predicted - ci_half, predicted + ci_half),
            extrapolation, notes,
        )

    def t_quantile(self, level: float) -> float:
        """The t quantile the intervals at *level* use."""
        from scipy import stats
        return float(stats.t.ppf(0.5 + level / 2.0, self.residual_df))


@dataclass
class PredictRequest:
    """What ``doe predict`` was asked for, after the options are read."""
    points: list[dict[str, float | str]]
    held: dict[str, float | str]
    held_from_centre: list[str]
    grid: list[str]


def plan_points(
    factor_names: list[str],
    factors: list[Factor],
    at: list[str] | None,
    grid: str | None,
    steps: int,
    hold: list[str],
) -> PredictRequest:
    """Turn ``--at``, ``--grid``, ``--steps`` and ``--hold`` into points.

    A factor a point does not name is held: at its ``--hold`` value, or the
    middle of its range (``centre``). A categorical factor has no middle, so
    it must be named. Raises ``PredictError`` on anything it cannot read.
    """
    by_name = {f.name: f for f in factors}
    factor_map = {name: by_name[name] for name in factor_names}
    held: dict[str, float | str] = {}
    for text in hold:
        held.update(parse_assignments(text, factor_map, "--hold"))

    grid_names: list[str] = []
    named: list[dict[str, float | str]] = []
    if grid is not None:
        grid_names = [name.strip() for name in grid.split(",")]
        if len(grid_names) != 2 or len(set(grid_names)) != 2:
            raise PredictError(f"--grid '{grid}': name two different factors, F1,F2")
        for name in grid_names:
            if name not in factor_map:
                raise PredictError(f"--grid '{grid}': there is no factor '{name}' "
                                   f"(the factors are: {', '.join(factor_map)})")
            if name in held:
                raise PredictError(f"{name} is on the grid, so it cannot be held too")
        if steps < 2:
            raise PredictError(f"--steps must be at least 2, not {steps}")
        first, second = (axis_values(factor_map[name], steps) for name in grid_names)
        named = [{grid_names[0]: a, grid_names[1]: b} for a in first for b in second]
    else:
        named = [parse_assignments(text, factor_map, "--at") for text in at or []]

    defaults: dict[str, float | str] = {}
    from_centre: list[str] = []
    for name in factor_names:
        if all(name in point for point in named):
            continue
        if name in held:
            defaults[name] = held[name]
            continue
        middle = centre(factor_map[name])
        if middle is None:
            raise PredictError(f"{name} is categorical, so it has no middle to be held "
                               f"at: give its level with --hold {name}=LEVEL "
                               f"(its levels: {', '.join(factor_map[name].levels)})")
        defaults[name] = middle
        from_centre.append(name)
    points = [{name: point[name] if name in point else defaults[name]
               for name in factor_names} for point in named]
    return PredictRequest(points, defaults, from_centre, grid_names)


def interval_label(level: float, kind: str) -> str:
    """``95% PI`` and the like, for the table's headings."""
    return f"{level * 100:g}% {'PI' if kind == 'prediction' else 'CI'}"


def render_text(
    response: str,
    predictor: Predictor,
    request: PredictRequest,
    predictions: list[Prediction],
    level: float,
    kind: str,
) -> str:
    """The predictions as a table, with a header and the notes under it."""
    kinds = ["prediction", "confidence"] if kind == "both" else [kind]
    lines = [
        f"Prediction: {response}",
        f"Model: {predictor.label} (the model doe optimize uses), fitted to "
        f"{predictor.n_runs} runs; {predictor.residual_df} residual degrees of "
        f"freedom, residual SD {predictor.residual_sd:.6g}",
    ]
    for each in kinds:
        what = ("where one new run should land" if each == "prediction"
                else "the mean response")
        lines.append(f"Interval: {level * 100:g}% {each} interval, {what}")
    if request.held:
        held = ", ".join(
            f"{name} = {format_setting(value)}"
            + (" (the middle of its range)" if name in request.held_from_centre else "")
            for name, value in request.held.items())
        lines.append(f"Held: {held}")
    if predictor.exact_fit:
        lines.append("The runs fit the model exactly, so the intervals have no width "
                     "beyond rounding.")
    lines.append("")

    header = list(predictor.factor_names) + ["predicted"]
    for each in kinds:
        label = interval_label(level, each)
        header += [f"{label} low", f"{label} high"]
    header.append("")
    rows: list[list[str]] = []
    footnotes: list[str] = []
    for number, p in enumerate(predictions, 1):
        row = [format_setting(p.settings[name]) for name in predictor.factor_names]
        row.append(f"{p.predicted:.6g}")
        for each in kinds:
            interval = p.prediction_interval if each == "prediction" else p.confidence_interval
            row += [f"{v:.6g}" for v in interval] if interval else ["-", "-"]
        flags = (["extrapolation"] if p.extrapolation else []) + (["note"] if p.notes else [])
        row.append(", ".join(f"{flag} [{number}]" for flag in flags))
        rows.append(row)
        for reason in p.extrapolation + p.notes:
            footnotes.append(f"[{number}] {reason}")
    widths = [max(len(r[i]) for r in [header] + rows) for i in range(len(header))]
    for r in [header] + rows:
        cells = [cell.rjust(width) for cell, width in zip(r[:-1], widths)] + [r[-1]]
        lines.append("  ".join(cells).rstrip())
    if footnotes:
        lines.append("")
        lines.extend(footnotes)
    return "\n".join(lines)


def render_json(
    response: str,
    predictor: Predictor,
    request: PredictRequest,
    predictions: list[Prediction],
    level: float,
    kind: str,
) -> dict[str, object]:
    """The predictions as one JSON object, at full precision."""
    kinds = ["prediction", "confidence"] if kind == "both" else [kind]
    coding: dict[str, object] = {}
    for name in predictor.factor_names:
        factor = predictor.factor_map[name]
        levels = numeric_levels(factor)
        if levels is None:
            coding[name] = {"type": "categorical", "levels": list(dict.fromkeys(factor.levels))}
        else:
            coding[name] = {"type": "numeric", "low": json_setting(min(levels)),
                            "high": json_setting(max(levels))}
    points = []
    for p in predictions:
        point: dict[str, object] = {
            "settings": {name: json_setting(value) for name, value in p.settings.items()},
            "predicted": p.predicted,
            "leverage": p.leverage,
        }
        for each in kinds:
            interval = p.prediction_interval if each == "prediction" else p.confidence_interval
            point[f"{each}_interval"] = list(interval) if interval else None
        point["extrapolation"] = bool(p.extrapolation)
        point["notes"] = p.extrapolation + p.notes
        points.append(point)
    return {
        "response": response,
        "model": predictor.label,
        "terms": list(predictor.terms),
        "coefficients": {t: float(b) for t, b in zip(predictor.terms, predictor.beta)},
        "coding": coding,
        "runs": predictor.n_runs,
        "residual_df": predictor.residual_df,
        "residual_sd": predictor.residual_sd,
        "interval": {"level": level, "kind": kind, "t": predictor.t_quantile(level)},
        "held": {name: json_setting(value) for name, value in request.held.items()},
        "grid": request.grid,
        "points": points,
    }
