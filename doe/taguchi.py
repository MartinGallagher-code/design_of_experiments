# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Taguchi signal-to-noise ratios and their main effects.

Each distinct factor setting of the design (its replicates: the same row
repeated, as ``block_count`` repeats every run of the array) gets one S/N
ratio, in decibels, from its n observations y (Phadke 1989, *Quality
Engineering Using Robust Design*, ch. 5; Montgomery, *Design and Analysis
of Experiments*, section on Taguchi's approach):

- smaller-the-better: -10 log10( (1/n) sum y^2 )
- larger-the-better:  -10 log10( (1/n) sum 1/y^2 )
- nominal-the-best:   10 log10( ybar^2 / s^2 ), s^2 the sample variance

Whatever the type, a higher S/N is better. The main effects are Taguchi's
response table: the mean S/N of the settings at each level of each factor,
the difference between the largest and smallest level mean (delta), the
factors ranked by delta and the level with the highest mean S/N.
"""
from __future__ import annotations

import math

from .models import (
    ExperimentRun,
    Factor,
    ResponseVar,
    SignalToNoise,
    SNEffect,
    SNSetting,
)

SN_TYPES = ("smaller_the_better", "larger_the_better", "nominal_the_best")
SN_CHOICES = SN_TYPES + ("none",)

_FORMULAS = {
    "smaller_the_better": "S/N = -10 log10(mean of y²)",
    "larger_the_better": "S/N = -10 log10(mean of 1/y²)",
    "nominal_the_best": "S/N = 10 log10(ȳ² / s²)",
}


def sn_type_for(resp: ResponseVar, operation: str) -> str | None:
    """The S/N ratio to compute for *resp*, or None for none.

    The response's ``sn_ratio`` when set ("none" turns it off); otherwise,
    on a ``taguchi`` design only, smaller-the-better for a response to
    minimise and larger-the-better for one to maximise. Nominal-the-best is
    never assumed: it needs ``"sn_ratio": "nominal_the_best"``.
    """
    if resp.sn_ratio is not None:
        return None if resp.sn_ratio == "none" else resp.sn_ratio
    if operation != "taguchi":
        return None
    return "smaller_the_better" if resp.optimize == "minimize" else "larger_the_better"


def label(sn_type: str) -> str:
    """``larger_the_better`` -> ``larger-the-better``."""
    return sn_type.replace("_", "-")


def _ratio(sn_type: str, values: list[float]) -> tuple[float | None, str | None]:
    """The S/N of *values*, or (None, why not)."""
    n = len(values)
    if sn_type == "smaller_the_better":
        msq = sum(y * y for y in values) / n
        if msq == 0:
            return None, "every value is 0, so the S/N is infinite"
        return -10 * math.log10(msq), None
    if sn_type == "larger_the_better":
        if any(y <= 0 for y in values):
            return None, "larger-the-better needs every value above 0"
        return -10 * math.log10(sum(1 / (y * y) for y in values) / n), None
    # nominal_the_best
    if n < 2:
        return None, ("nominal-the-best needs at least two replicates of each "
                      "setting (set block_count to 2 or more to repeat the runs)")
    mean = sum(values) / n
    var = sum((y - mean) ** 2 for y in values) / (n - 1)
    if var == 0:
        return None, "the replicates are identical (s = 0), so the S/N is infinite"
    if mean == 0:
        return None, "the mean is 0, so the S/N is minus infinity"
    return 10 * math.log10(mean * mean / var), None


def compute_signal_to_noise(
    runs: list[ExperimentRun],
    responses: dict[int, float],
    factor_names: list[str],
    factors: list[Factor],
    sn_type: str,
) -> SignalToNoise:
    """S/N ratios of *runs* grouped by setting, and their response table."""
    from .analysis import _factor_lookup, _level_order

    groups: dict[tuple[tuple[str, str], ...], list[ExperimentRun]] = {}
    for run in runs:
        key = tuple(sorted((k, str(v)) for k, v in run.factor_values.items()))
        groups.setdefault(key, []).append(run)

    result = SignalToNoise(sn_type=sn_type, formula=_FORMULAS[sn_type])
    settings: list[SNSetting] = []
    for members in groups.values():
        ids = [r.run_id for r in members]
        values = [responses[i] for i in ids]
        sn, why = _ratio(sn_type, values)
        if sn is None:
            result.refusal = (
                f"No {label(sn_type)} S/N ratios: at run(s) "
                f"{', '.join(str(i) for i in ids)} {why}.")
            return result
        n = len(values)
        mean = sum(values) / n
        std = (math.sqrt(sum((y - mean) ** 2 for y in values) / (n - 1))
               if n > 1 else None)
        settings.append(SNSetting(
            run_ids=ids, settings={k: str(members[0].factor_values[k]) for k in factor_names},
            n=n, mean=mean, std=std, sn=sn))
    result.settings = settings

    lookup = _factor_lookup(factors)
    effects: list[SNEffect] = []
    for fname in factor_names:
        by_level: dict[str, list[float]] = {}
        for s in settings:
            by_level.setdefault(s.settings[fname], []).append(s.sn)
        order = _level_order(by_level, lookup.get(fname))
        means = {lv: sum(by_level[lv]) / len(by_level[lv]) for lv in order}
        best = max(order, key=lambda lv: means[lv])
        effects.append(SNEffect(
            factor_name=fname, level_means=means,
            delta=max(means.values()) - min(means.values()),
            rank=0, best_level=best))
    for rank, effect in enumerate(sorted(effects, key=lambda e: -e.delta), start=1):
        effect.rank = rank
    result.effects = effects
    if all(s.n == 1 for s in settings):
        result.notes.append(
            "Each setting was run once, so each S/N is of a single value: "
            "repeat the runs (block_count 2 or more) for S/N ratios that "
            "measure the variation between replicates.")
    return result
