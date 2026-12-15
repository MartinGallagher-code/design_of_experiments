# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Recommend a DOE design given factor count, run budget, and goal.

Encodes the standard "which design should I use?" decision tree from
Box, Hunter & Hunter into a small heuristic so users don't need to
memorise the trade-offs:

  * **Screening** (lots of factors, small budget): the smallest
    Resolution-IV fractional factorial when the budget affords it (a
    full factorial when there are too few factors to fraction);
    otherwise Plackett-Burman, which estimates main effects in the
    fewest runs.
  * **Response surface** (continuous factors, want a quadratic
    surface): Box-Behnken for 3-5 continuous factors, then central
    composite, then definitive screening, whichever the budget affords
    first; a 3-level full factorial for one or two factors.
  * **Optimisation** (open-ended search): a Latin hypercube seed plus
    the bayesian / multi_objective adaptive strategy depending on how
    many responses the user has.

Every candidate is built with :func:`doe.design.generate_design` on
placeholder factors, so the run count reported is the run count that
``doe generate`` produces for the same settings, and the resolution text
comes from the built design's alias structure. A budget smaller than the
recommended design is reported, not hidden.

Returns a ``Suggestion`` object listing the operation, run count, any
recommended settings, and short rationale text. The CLI formats it as
advice; ``doe init --factors`` writes it into a config.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import DesignMatrix


GOALS = ("screening", "response_surface", "optimization")
KINDS = ("continuous", "categorical")


@dataclass
class Suggestion:
    operation: str
    estimated_runs: int
    rationale: list[str] = field(default_factory=list)
    block_count: int = 1
    replicate_center: int = 0
    min_resolution: int = 0
    adaptive_strategy: str | None = None
    notes: list[str] = field(default_factory=list)
    lhs_samples: int = 0            # settings.lhs_samples for a Latin hypercube
    continuous_levels: int = 2      # levels per continuous factor the design assumes
    categorical_as_fixed: bool = False  # categorical factors belong in fixed_factors
    over_budget: bool = False       # estimated_runs exceeds the budget


def build_design(
    operation: str,
    factor_kinds: list[str],
    *,
    min_resolution: int = 0,
    replicate_center: int = 0,
    block_count: int = 1,
    lhs_samples: int = 0,
    continuous_levels: int = 2,
) -> DesignMatrix:
    """Build *operation* on placeholder factors, exactly as ``doe generate`` would.

    Continuous factors get ``continuous_levels`` numeric levels between 0
    and 1; categorical factors get the two levels ``A`` and ``B`` that
    ``doe init --factors`` writes. The run count of the result is the run
    count of a config with the same operation, settings and factor kinds.
    """
    from .design import generate_design
    from .models import DOEConfig, Factor

    cont_levels = ["0", "1"] if continuous_levels == 2 else ["0", "0.5", "1"]
    factors = [
        Factor(name=f"x{i + 1}", levels=list(cont_levels), type="continuous")
        if kind == "continuous"
        else Factor(name=f"x{i + 1}", levels=["A", "B"], type="categorical")
        for i, kind in enumerate(factor_kinds)
    ]
    cfg = DOEConfig(
        factors=factors, fixed_factors={}, responses=[], block_count=block_count,
        test_script="", operation=operation, processed_directory="",
        out_directory="", lhs_samples=lhs_samples,
        min_resolution=min_resolution, replicate_center=replicate_center,
    )
    return generate_design(cfg, seed=0)


def describe_design(matrix: DesignMatrix) -> list[str]:
    """Plain-language facts about a built design: its run count and, for a
    two-level screening design, what its alias structure confounds.

    A fractional factorial that turned out to be the full factorial (every
    combination of the two levels) gets no resolution text: nothing in it
    is aliased.
    """
    from .aliasing import compute_alias_structure

    n_runs = len(matrix.runs)
    k = len(matrix.factor_names)
    lines = [f"'{matrix.operation}' on {k} factor(s) builds {n_runs} runs."]
    if matrix.operation == "fractional_factorial":
        n_base = int(str(matrix.metadata.get("n_base_runs", n_runs)))
        if n_base == 2 ** k:
            lines.append(
                f"With {k} factor(s) this is the full 2^{k} factorial: "
                "nothing is aliased, so every main effect and interaction "
                "is estimable."
            )
            return lines
    alias = compute_alias_structure(matrix)
    if alias is not None:
        lines.extend(alias.notes)
    return lines


#: The most factors and responses 'doe suggest' and 'doe init --factors'
#: plan for. A count like 99999999999 used to build a list of that many
#: factor kinds and run out of memory (DOE-033).
MAX_FACTORS = 1000
MAX_RESPONSES = 1000


def check_counts(n_factors: int, n_responses: int, n_categorical: int) -> None:
    """Reject factor, response and categorical counts no design can use."""
    if not 1 <= n_factors <= MAX_FACTORS:
        raise ValueError(f"--factors must be between 1 and {MAX_FACTORS}, "
                         f"got {n_factors}.")
    if not 1 <= n_responses <= MAX_RESPONSES:
        raise ValueError(f"--responses must be between 1 and {MAX_RESPONSES}, "
                         f"got {n_responses}.")
    if not 0 <= n_categorical <= n_factors:
        raise ValueError(
            f"--categorical ({n_categorical}) must be between "
            f"0 and --factors ({n_factors})."
        )


def suggest(
    n_factors: int,
    n_responses: int,
    budget: int,
    goal: str = "screening",
    factor_kinds: list[str] | None = None,
) -> Suggestion:
    """Pick a DOE design based on the user's situation.

    Parameters
    ----------
    n_factors
        Total factor count.
    n_responses
        Response count (>1 nudges towards multi_objective for optim goals).
    budget
        Maximum number of runs the user can afford.
    goal
        ``"screening"`` (which factors matter?), ``"response_surface"``
        (fit a quadratic and find an optimum within bounds), or
        ``"optimization"`` (open-ended sequential search).
    factor_kinds
        Optional list of ``"continuous"`` / ``"categorical"``, one per
        factor. Defaults to all-continuous.
    """
    if n_factors < 1:
        raise ValueError("n_factors must be >= 1")
    if budget < 1:
        raise ValueError("budget must be >= 1")
    if goal not in GOALS:
        raise ValueError(
            f"goal must be one of {GOALS}, got {goal!r}"
        )
    factor_kinds = factor_kinds or ["continuous"] * n_factors
    if len(factor_kinds) != n_factors:
        raise ValueError(
            f"factor_kinds has {len(factor_kinds)} entries for "
            f"{n_factors} factor(s)"
        )
    unknown = sorted(set(factor_kinds) - set(KINDS))
    if unknown:
        raise ValueError(f"factor kinds must be one of {KINDS}, got {unknown}")

    if goal == "screening":
        rec = _suggest_screening(n_factors, budget, factor_kinds)
    elif goal == "response_surface":
        rec = _suggest_response_surface(n_factors, budget, factor_kinds)
    else:
        rec = _suggest_optimization(n_factors, n_responses, budget, factor_kinds)

    if rec.estimated_runs > budget:
        rec.over_budget = True
        rec.notes.insert(0, (
            f"Over budget: '{rec.operation}' needs {rec.estimated_runs} runs "
            f"but the budget is {budget}. No design for this goal fits "
            "the budget; raise it or drop factors."
        ))
    return rec


def _suggest_screening(n_factors: int, budget: int, kinds: list[str]) -> Suggestion:
    """Lots of factors, small budget — pick a 2-level screening design."""
    rationale: list[str] = [
        f"Goal: screening — identify which of {n_factors} factor(s) matter.",
    ]
    from .design import _fractional_factorial_matrix

    # Ask first whether the Resolution-IV design fits the budget: the
    # search stops at the budget instead of building a design (up to the
    # full 2^k factorial) that would only be discarded.
    if _fractional_factorial_matrix(n_factors, 4, max_runs=budget) is not None:
        res4 = build_design("fractional_factorial", kinds, min_resolution=4)
        return Suggestion(
            operation="fractional_factorial",
            estimated_runs=len(res4.runs),
            min_resolution=4,
            rationale=rationale + [
                f"Budget ({budget}) affords the smallest fractional "
                "factorial with main effects clear of two-factor "
                "interactions (settings.min_resolution=4).",
            ] + describe_design(res4),
            notes=[
                "Run 'doe analyze' and inspect the alias structure section "
                "before reading an interaction.",
            ],
        )

    pb = build_design("plackett_burman", kinds)
    return Suggestion(
        operation="plackett_burman",
        estimated_runs=len(pb.runs),
        rationale=rationale + [
            f"Budget ({budget}) is too small for a Resolution-IV "
            "fractional factorial. Plackett-Burman estimates every main "
            "effect in the fewest runs.",
        ] + describe_design(pb),
        notes=[
            "Main effects are aliased, fully or partially, with two-factor "
            "interactions. "
            "Run 'doe analyze' afterwards, check the alias structure, and "
            "consider a fold-over if any effect looks active.",
        ],
    )


def _suggest_response_surface(n_factors: int, budget: int, kinds: list[str]) -> Suggestion:
    rationale: list[str] = [
        f"Goal: response surface — fit a quadratic over {n_factors} factor(s).",
    ]
    n_cont = sum(1 for k in kinds if k == "continuous")
    n_cat = n_factors - n_cont
    if n_cont == 0:
        # A full factorial is every combination of the levels, so with two
        # levels per factor it has 2^k runs. Only a design that fits the
        # budget is built; a bigger one (2^20 is a million runs) is counted.
        n_runs = 2 ** n_factors
        if n_runs <= budget:
            n_runs = len(build_design("full_factorial", kinds).runs)
        return Suggestion(
            operation="full_factorial",
            estimated_runs=n_runs,
            rationale=rationale + [
                "All factors are categorical — RSM doesn't apply; fall "
                f"back to a full factorial ({n_runs} runs with two "
                "levels per factor; more levels multiply the runs)."
            ],
        )

    as_fixed = n_cat > 0
    if as_fixed:
        rationale.append(
            f"{n_cat} categorical factor(s) detected: hold them in "
            f"fixed_factors and run a numeric-only RSM on the {n_cont} "
            "continuous factor(s); the run counts below are for that design."
        )
    cont = ["continuous"] * n_cont

    def _pick(operation: str, matrix: DesignMatrix, why: str,
              levels: int = 2) -> Suggestion:
        return Suggestion(
            operation=operation, estimated_runs=len(matrix.runs),
            rationale=rationale + [why], continuous_levels=levels,
            categorical_as_fixed=as_fixed,
        )

    if 3 <= n_cont <= 5:
        bb = build_design("box_behnken", cont)
        if len(bb.runs) <= budget:
            return _pick("box_behnken", bb, (
                f"Box-Behnken on {n_cont} continuous factors uses "
                f"{len(bb.runs)} runs (incl. 3 centre points) and avoids "
                "the cube corners."
            ))

    # A central composite contains the 2^k corners, so it cannot fit a
    # budget below 2^k; skip building it (2^k grows fast) when it can't.
    if n_cont >= 2 and 2 ** n_cont <= budget:
        ccd = build_design("central_composite", cont)
        if len(ccd.runs) <= budget:
            return _pick("central_composite", ccd, (
                f"Face-centred central composite on {n_cont} continuous "
                f"factors uses {len(ccd.runs)} runs ({2 ** n_cont} corners "
                f"+ {2 * n_cont} face points + {len(ccd.runs) - 2 ** n_cont - 2 * n_cont} "
                "centre points)."
            ))

    if n_cont >= 3:
        dsd = build_design("definitive_screening", cont)
        return _pick("definitive_screening", dsd, (
            f"Budget ({budget}) is too small for a Box-Behnken or central "
            f"composite; definitive screening uses {len(dsd.runs)} runs "
            "and still detects main effects + curvature."
        ))

    ff3 = build_design("full_factorial", cont, continuous_levels=3)
    return _pick("full_factorial", ff3, (
        f"Few factors — a 3-level full factorial on {n_cont} factor(s) "
        f"uses {len(ff3.runs)} runs and supports a quadratic. Give each "
        "continuous factor three levels (low, middle, high)."
    ), levels=3)


def _suggest_optimization(n_factors: int, n_responses: int, budget: int, kinds: list[str]) -> Suggestion:
    rationale: list[str] = [
        f"Goal: optimisation — sequential search over {n_factors} factor(s).",
    ]

    seed_runs = max(2 * n_factors + 1, 8)
    if seed_runs >= budget:
        # A Latin hypercube needs at least two points to spread.
        n_samples = max(budget, 2)
        lhs = build_design("latin_hypercube", kinds, lhs_samples=n_samples)
        return Suggestion(
            operation="latin_hypercube",
            estimated_runs=len(lhs.runs),
            lhs_samples=n_samples,
            rationale=rationale + [
                f"Budget too small for an iterative loop ({budget} runs). "
                "A space-filling Latin hypercube uses every run on a one-shot "
                "exploration of the factor space (settings.lhs_samples="
                f"{n_samples}).",
            ],
        )

    # Reasonable mix: 1/3 of the budget on the seed, 2/3 on adaptive batches.
    seed = max(seed_runs, budget // 3)
    seed = min(seed, max(2 ** n_factors, seed_runs))
    lhs = build_design("latin_hypercube", kinds, lhs_samples=seed)
    strategy = "multi_objective" if n_responses > 1 else "bayesian"
    return Suggestion(
        operation="latin_hypercube",
        estimated_runs=len(lhs.runs),
        lhs_samples=seed,
        adaptive_strategy=strategy,
        rationale=rationale + [
            f"Seed with a Latin hypercube ({len(lhs.runs)} runs, "
            f"settings.lhs_samples={seed}), then iterate "
            f"with the '{strategy}' adaptive strategy. Each follow-up "
            f"batch uses Expected Improvement on a GP surrogate fit to "
            f"the runs you've already done — typical batch size 4–8.",
        ],
        notes=[
            "Add an 'adaptive' block to your config to enable iterative "
            "batching. After running the seed, call 'doe next-batch'.",
        ],
    )
