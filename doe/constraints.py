# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Constraint expressions for filtering generated experimental runs.

Each constraint is a Python expression string that references factor
names and evaluates to a boolean. Numeric factor values are bound as
floats; string-only values stay as ``str``. The expression is parsed
with :mod:`ast` and walked with an explicit allow-list of node types
so users cannot smuggle in attribute access, function calls, or
imports — only arithmetic, comparisons, boolean logic, and ``in``
membership tests.

Example expressions::

    "x + y <= 1"                       # mixture-style sum cap
    "catalyst != 'A' or temperature <= 150"  # conditional cap
    "x * y >= 0"                       # quadrant restriction

An expression may also name a fixed factor (``fixed_factors`` in the
config): its value is the one every run is given, so a constraint such as
``"block_kb * queue_depth * jobs <= 65536"`` can mix varied and fixed
factors. Where a name is both varied and fixed, the fixed value is used,
as it is the one the runner passes last.

Every command that proposes runs applies the constraints: ``generate``,
``next-batch``, ``augment``, and ``optimize`` (which searches only the
feasible region).
"""

from __future__ import annotations

import ast
from typing import Any, Callable
from collections.abc import Mapping

from .models import ExperimentRun


_ALLOWED_NODE_TYPES = (
    ast.Expression,
    ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.Compare,
    ast.And, ast.Or, ast.Not,
    ast.USub, ast.UAdd,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow, ast.FloorDiv,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Constant, ast.Name, ast.Load,
    ast.Tuple, ast.List, ast.Set,
)


class ConstraintError(ValueError):
    """Raised when a constraint expression is malformed or uses unsafe syntax."""


def parse_constraint(expression: str) -> ast.Expression:
    """Parse and validate a constraint expression. Returns the AST."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as e:
        raise ConstraintError(
            f"Invalid constraint syntax: {expression!r} ({e.msg})"
        ) from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODE_TYPES):
            raise ConstraintError(
                f"Constraint {expression!r} uses disallowed syntax: "
                f"{type(node).__name__}. Only arithmetic, comparisons, "
                "and boolean logic referencing factor names are allowed."
            )
    return tree


def evaluate_constraint(
    tree: ast.Expression,
    factor_values: Mapping[str, str],
    expression: str = "",
) -> bool:
    """Evaluate a parsed constraint against a single run's factor values.

    Numeric-looking values are converted to ``float`` so expressions like
    ``x + y <= 1`` work even when factor values are stored as strings.
    """
    namespace: dict[str, Any] = {}
    for name, value in factor_values.items():
        try:
            namespace[name] = float(value)
        except (TypeError, ValueError):
            namespace[name] = value
    try:
        # Compile the validated AST — eval'd against an empty builtins dict
        # so attribute access / imports cannot run even if a future code
        # path bypasses the AST walk.
        code = compile(tree, "<constraint>", "eval")
        result = eval(code, {"__builtins__": {}}, namespace)
    except NameError as e:
        raise ConstraintError(
            f"Constraint {expression!r} references unknown factor: {e}"
        ) from None
    except Exception as e:
        raise ConstraintError(
            f"Constraint {expression!r} failed to evaluate: {e}"
        ) from None
    return bool(result)


def broken_constraint(
    factor_values: Mapping[str, str],
    parsed: list[tuple[str, ast.Expression]],
    fixed_factors: Mapping[str, str] | None = None,
) -> str | None:
    """The first constraint the settings break, or ``None`` if they break none.

    ``parsed`` is a list of ``(expression, tree)`` pairs from
    :func:`parse_constraints`. ``fixed_factors`` are bound too, after the
    settings, so a constraint may name them.
    """
    values = {**factor_values, **(fixed_factors or {})}
    for expr, tree in parsed:
        if not evaluate_constraint(tree, values, expr):
            return expr
    return None


def parse_constraints(constraints: list[str]) -> list[tuple[str, ast.Expression]]:
    """Parse every expression, as ``(expression, tree)`` pairs."""
    return [(expr, parse_constraint(expr)) for expr in constraints]


def feasibility_check(
    constraints: list[str] | None,
    fixed_factors: Mapping[str, str] | None = None,
) -> Callable[[Mapping[str, str]], bool] | None:
    """A function that says whether settings satisfy every constraint, or
    ``None`` when there are no constraints (so callers can skip the check)."""
    if not constraints:
        return None
    parsed = parse_constraints(constraints)
    fixed = dict(fixed_factors or {})

    def feasible(factor_values: Mapping[str, str]) -> bool:
        return broken_constraint(factor_values, parsed, fixed) is None

    return feasible


def filter_runs(
    runs: list[ExperimentRun],
    constraints: list[str],
    fixed_factors: Mapping[str, str] | None = None,
) -> tuple[list[ExperimentRun], list[ExperimentRun]]:
    """Split ``runs`` into ``(kept, dropped)`` according to the constraint set.

    A run is kept only if every constraint evaluates to True for its
    factor values, with ``fixed_factors`` bound as well.
    """
    feasible = feasibility_check(constraints, fixed_factors)
    if feasible is None:
        return list(runs), []
    kept: list[ExperimentRun] = []
    dropped: list[ExperimentRun] = []
    for run in runs:
        (kept if feasible(run.factor_values) else dropped).append(run)
    return kept, dropped
