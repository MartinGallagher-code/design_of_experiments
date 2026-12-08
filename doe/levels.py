# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Whole-number factors: which they are, and how a value is written for one.

A factor such as a thread count or a queue depth counts things, and a tool
handed ``--numjobs=4.5`` either refuses it or quietly truncates it. Every
place doe computes a value for a factor, rather than copying one of the
levels the config lists, writes it with :func:`format_level`, and
:func:`is_whole_number` alone decides whether that factor takes whole
numbers only. That covers the middle of a central composite, Box-Behnken or
definitive screening design, a Latin hypercube sample, a sweep, the points
``augment`` adds, the optimum ``doe optimize`` prints and the points
``doe next-batch`` proposes.
"""

from __future__ import annotations

import math

from .models import Factor


def _numeric_levels(factor: Factor) -> list[float] | None:
    """The factor's levels as numbers, or None if any is not a finite number."""
    try:
        values = [float(lv) for lv in factor.levels]
    except (TypeError, ValueError):
        return None
    if not values or not all(math.isfinite(v) for v in values):
        return None
    return values


def is_whole_number(factor: Factor) -> bool:
    """Whether every value doe computes for *factor* must be a whole number.

    ``dtype`` decides when the config gives one: ``"int"`` makes the factor
    whole-number and ``"float"`` (or any other value) keeps it continuous.
    With no ``dtype`` (``""``, auto), the factor is whole-number when every
    level it lists is a whole number and at least one whole number lies
    strictly between its lowest and highest level. So 1..8 is, 0.5..2.5 is
    not, and 0..1 is not either: its middle is 0.5, and rounding that would
    put the middle on one of its ends.
    """
    dtype = (getattr(factor, "dtype", "") or "").strip().lower()
    if dtype:
        return dtype == "int"
    levels = _numeric_levels(factor)
    if levels is None or not all(v.is_integer() for v in levels):
        return False
    return max(levels) - min(levels) >= 2


def format_level(factor: Factor, value: float, *, clamp: bool = True) -> str:
    """Write the computed *value* as a setting for *factor*.

    A whole-number factor gets the nearest whole number. Python's ``round``
    takes a half to the even neighbour, so 16.5 becomes 16 and 4.5 becomes
    4. With *clamp*, a whole number that falls outside the factor's levels is
    moved to the nearest whole number inside them. Pass ``clamp=False`` for
    a point that is meant to leave the range (a star point, a steepest-ascent
    step, a stationary point). Any other factor, and a value that is not a
    finite number, is written with ``%.6g`` as before.
    """
    if not is_whole_number(factor) or not math.isfinite(value):
        return f"{value:.6g}"
    rounded = int(round(value))
    levels = _numeric_levels(factor)
    if clamp and levels is not None:
        lo, hi = math.ceil(min(levels)), math.floor(max(levels))
        if lo <= hi:
            rounded = max(lo, min(hi, rounded))
    return str(rounded)
