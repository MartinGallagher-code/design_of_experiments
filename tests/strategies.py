# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Hypothesis strategies for the differential and property tests (DOE-031).

Random designs (full and fractional factorials, central composite,
Box-Behnken, D-optimal, mixtures, with blocks, centre points, replicated
runs and missing runs) and random responses, built through doehelper's own
``generate_design`` so the tests see the designs a user gets.
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass

from hypothesis import strategies as st

from doe.design import generate_design
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar

LETTERS = "ABCDEFGH"


def make_cfg(
    factors: list[Factor],
    operation: str,
    *,
    block_count: int = 1,
    replicate_center: int = 0,
    min_resolution: int = 0,
    lhs_samples: int = 0,
    constraints: list[str] | None = None,
) -> DOEConfig:
    return DOEConfig(
        factors=factors,
        fixed_factors={},
        responses=[ResponseVar(name="y")],
        block_count=block_count,
        test_script="",
        operation=operation,
        processed_directory="",
        out_directory="",
        min_resolution=min_resolution,
        lhs_samples=lhs_samples,
        replicate_center=replicate_center,
        constraints=list(constraints or []),
    )


def quiet_generate(cfg: DOEConfig, seed: int | None = 0) -> DesignMatrix:
    """``generate_design`` with its progress lines swallowed."""
    with contextlib.redirect_stdout(io.StringIO()):
        return generate_design(cfg, seed=seed)


@st.composite
def numeric_factor(draw: st.DrawFn, name: str, n_levels: int = 2,
                   whole: bool = False) -> Factor:
    """A continuous factor over a random range: written with decimals, so
    it is not a whole-number factor, or with *whole* in whole numbers, so
    doehelper rounds a computed middle (an odd range's centre is then off
    its midpoint)."""
    if whole:
        low = draw(st.integers(-50, 50))
        levels = [low, low + draw(st.integers(2, 15))]
        if n_levels == 3:
            levels.insert(1, (levels[0] + levels[1]) // 2)
        return Factor(name=name, levels=[str(v) for v in levels], type="continuous")
    low = draw(st.integers(-50, 50)) + 0.25
    width = draw(st.integers(1, 40)) + 0.5
    if n_levels == 2:
        levels = [low, low + width]
    else:
        levels = [low + width * i / (n_levels - 1) for i in range(n_levels)]
    return Factor(name=name, levels=[f"{v:g}" for v in levels], type="continuous")


@dataclass
class Case:
    """A generated design, the runs kept for the fit, and their responses."""
    cfg: DOEConfig
    matrix: DesignMatrix
    runs: list[ExperimentRun]
    responses: dict[int, float]


responses_values = st.floats(-100, 100, allow_nan=False, allow_infinity=False)


@st.composite
def designs(draw: st.DrawFn) -> tuple[DOEConfig, DesignMatrix]:
    """A design doehelper generates, with blocks and centre points mixed in."""
    operation = draw(st.sampled_from([
        "full_factorial", "fractional_factorial", "central_composite",
        "box_behnken", "d_optimal", "full_factorial_mixed",
    ]))
    if operation == "box_behnken":
        k = draw(st.integers(3, 4))
    elif operation == "fractional_factorial":
        k = draw(st.integers(4, 6))
    else:
        k = draw(st.integers(2, 3))
    names = list(LETTERS[:k])
    if operation == "full_factorial_mixed":
        # Numeric factors at 2 or 3 levels, plus a categorical one.
        factors = [draw(numeric_factor(n, draw(st.sampled_from([2, 3])), draw(st.booleans())))
                   for n in names[:-1]]
        n_cat = draw(st.integers(2, 3))
        factors.append(Factor(name=names[-1], levels=["x", "y", "z"][:n_cat]))
        operation = "full_factorial"
    else:
        whole = draw(st.booleans())
        factors = [draw(numeric_factor(n, whole=whole)) for n in names]
    block_count = draw(st.integers(1, 2)) if operation != "d_optimal" else 1
    centre = draw(st.integers(0, 2)) if operation in ("full_factorial", "fractional_factorial") else 0
    cfg = make_cfg(
        factors, operation, block_count=block_count, replicate_center=centre,
        lhs_samples=draw(st.integers(8, 14)) if operation == "d_optimal" else 0,
    )
    seed = draw(st.integers(0, 2**16))
    return cfg, quiet_generate(cfg, seed=seed)


@st.composite
def cases(draw: st.DrawFn, min_spare: int = 1) -> Case:
    """A design, with some runs duplicated (replicates) and some missing,
    and a random response for every run left."""
    cfg, matrix = draw(designs())
    runs = list(matrix.runs)
    # Replicate a few runs (a second observation at the same settings).
    n_rep = draw(st.integers(0, 2))
    next_id = max(r.run_id for r in runs) + 1
    for i in draw(st.lists(st.integers(0, len(runs) - 1), min_size=n_rep, max_size=n_rep)):
        src = runs[i]
        runs.append(ExperimentRun(run_id=next_id, block_id=src.block_id,
                                  factor_values=dict(src.factor_values)))
        next_id += 1
    # Drop a few (missing results), keeping enough to fit something.
    n_drop = draw(st.integers(0, min(2, max(0, len(runs) - len(cfg.factors) - 2 - min_spare))))
    drop = set(draw(st.lists(st.sampled_from([r.run_id for r in runs]),
                             min_size=n_drop, max_size=n_drop, unique=True)))
    runs = [r for r in runs if r.run_id not in drop]
    values = draw(st.lists(responses_values, min_size=len(runs), max_size=len(runs)))
    responses = {r.run_id: v for r, v in zip(runs, values)}
    return Case(cfg=cfg, matrix=matrix, runs=runs, responses=responses)
