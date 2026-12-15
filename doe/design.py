# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
from __future__ import annotations

import itertools
import math
import random
import sys
from typing import TYPE_CHECKING, Any

from .levels import format_level, is_whole_number
from .models import DOEConfig, DesignMatrix, ExperimentRun, Factor

if TYPE_CHECKING:
    import numpy as np


def _can_sweep(factor: Factor) -> bool:
    """True if this factor has exactly 2 numeric levels (a sweepable range).

    Categorical factors are never swept — their levels are discrete choices,
    not a numeric range, even when the values happen to be numbers.
    """
    if factor.type == "categorical":
        return False
    if len(factor.levels) != 2:
        return False
    try:
        float(factor.levels[0])
        float(factor.levels[1])
        return True
    except ValueError:
        return False


#: The most runs a design may have. A config past it (64 two-level factors
#: in a full factorial, a factor with 100,000 levels, replicate_center of a
#: million) used to run until it exhausted memory (DOE-033).
MAX_RUNS = 100_000

#: The most work the D-optimal row exchange may do, as candidate points
#: times runs: about 30 seconds (8 two-level continuous factors, 3^8
#: candidates by 16 runs). Its time grows with the product, so a larger
#: one used to look like a hang.
MAX_D_OPTIMAL_WORK = 120_000


def _sweep_count(factor: Factor, n_points: int, operation: str) -> int:
    """How many levels a sweep gives *factor* (see _linear_sweep/_log_sweep)."""
    if not _can_sweep(factor):
        return len(factor.levels)
    if operation == "linear_sweep" and (factor.dtype or "").strip().lower() == "int":
        low, high = float(factor.levels[0]), float(factor.levels[1])
        if not (math.isfinite(low) and math.isfinite(high)):
            raise ValueError(
                f"Factor '{factor.name}' has levels {factor.levels}: a sweep "
                f"needs finite numbers.")
        return max(0, int(round(high)) - int(round(low)) + 1)
    return n_points


def _check_size(cfg: DOEConfig) -> None:
    """Refuse, before building it, a design too big to build or run."""
    k = len(cfg.factors)
    counts = [len(f.levels) for f in cfg.factors]
    op = cfg.operation
    if op == "full_factorial":
        base = math.prod(counts)
    elif op == "split_plot":
        base = math.prod(counts) * max(1, cfg.whole_plot_replicates)
    elif op in ("linear_sweep", "log_sweep"):
        n_points = cfg.sweep_points if cfg.sweep_points > 0 else (
            cfg.lhs_samples if cfg.lhs_samples > 0 else 8)
        base = math.prod(_sweep_count(f, n_points, op) for f in cfg.factors)
    elif op == "central_composite":
        base = 2 ** k + 2 * k + 8
    elif op == "mixture_simplex_centroid":
        base = 2 ** k - 1
    elif op == "fractional_factorial" and cfg.min_resolution >= 3:
        # The fewest runs any fraction of k factors at this resolution can
        # have (the Griesmer bound): the full 2^k factorial above
        # Resolution k, the half fraction at Resolution k.
        base = 2 ** _min_fraction_exponent(k, cfg.min_resolution)
    elif op in ("latin_hypercube", "d_optimal"):
        base = cfg.lhs_samples
    else:
        base = k + 1  # every other design has at least k + 1 runs
    total = (base + max(0, cfg.replicate_center)) * max(1, cfg.block_count)
    if total > MAX_RUNS:
        hint = ("Ask for a lower min_resolution, or use fewer factors, blocks "
                "or replicates." if op == "fractional_factorial" else
                "Use fewer factors, levels, blocks or replicates, or a design "
                "that grows more slowly (fractional_factorial, plackett_burman, "
                "latin_hypercube, d_optimal).")
        raise ValueError(
            f"This {op} design would have {total:,} runs, more than doe builds "
            f"({MAX_RUNS:,}). {hint}")
    if op == "d_optimal":
        candidates = math.prod(
            3 if f.type in ("continuous", "ordinal") and _can_sweep(f) else n
            for f, n in zip(cfg.factors, counts))
        from .rsm import _factor_columns
        n_columns = sum(len(_factor_columns(f)) for f in cfg.factors)
        n_runs = cfg.lhs_samples if cfg.lhs_samples > 0 else max(n_columns + 2, 2 * n_columns)
        if candidates > n_runs and candidates * n_runs > MAX_D_OPTIMAL_WORK:
            raise ValueError(
                f"A d_optimal design here searches {candidates:,} candidate "
                f"points for {n_runs} runs, too many to finish in reasonable "
                f"time (doe stops at {MAX_D_OPTIMAL_WORK:,} candidates x runs). "
                f"Use fewer factors or levels, or latin_hypercube.")


def generate_design(cfg: DOEConfig, seed: int | None = None) -> DesignMatrix:
    _check_size(cfg)
    if cfg.operation == "full_factorial":
        base_runs = _full_factorial(cfg)
    elif cfg.operation == "plackett_burman":
        base_runs = _plackett_burman(cfg)
    elif cfg.operation == "latin_hypercube":
        base_runs = _latin_hypercube(cfg, seed=seed)
    elif cfg.operation == "central_composite":
        base_runs = _central_composite(cfg)
    elif cfg.operation == "fractional_factorial":
        base_runs = _fractional_factorial(cfg)
    elif cfg.operation == "box_behnken":
        base_runs = _box_behnken(cfg)
    elif cfg.operation == "definitive_screening":
        base_runs = _definitive_screening(cfg)
    elif cfg.operation == "taguchi":
        base_runs = _taguchi(cfg)
    elif cfg.operation == "d_optimal":
        base_runs = _d_optimal(cfg)
    elif cfg.operation == "mixture_simplex_lattice":
        base_runs = _mixture_simplex_lattice(cfg)
    elif cfg.operation == "mixture_simplex_centroid":
        base_runs = _mixture_simplex_centroid(cfg)
    elif cfg.operation == "linear_sweep":
        base_runs = _linear_sweep(cfg)
    elif cfg.operation == "log_sweep":
        base_runs = _log_sweep(cfg)
    elif cfg.operation == "split_plot":
        base_runs = _split_plot(cfg)
    else:
        raise ValueError(f"Unknown operation: {cfg.operation}")

    runs = _apply_blocks(base_runs, cfg.block_count)

    # Insert center-point replicates per block (when requested and feasible)
    n_center_replicates = max(0, int(getattr(cfg, "replicate_center", 0) or 0))
    if n_center_replicates > 0:
        runs = _add_center_point_replicates(
            runs, cfg.factors, n_center_replicates, cfg.block_count,
            cfg.operation,
        )

    # Apply user-supplied constraints (e.g. "x + y <= 1"). Filtering before
    # randomisation keeps the seeded shuffle deterministic on whatever
    # subset survives.
    constraints = list(getattr(cfg, "constraints", []) or [])
    if constraints:
        from .constraints import filter_runs
        runs, dropped = filter_runs(runs, constraints, cfg.fixed_factors)
        if not runs:
            raise ValueError(
                "All generated runs were filtered out by the constraints: "
                f"{constraints}. Loosen them or remove."
            )
        if dropped:
            print(
                f"Constraints removed {len(dropped)}/{len(dropped) + len(runs)} runs"
                f" — {len(runs)} remain.",
                file=sys.stderr,
            )
        # Renumber so run_ids are dense after filtering.
        for new_id, run in enumerate(runs, start=1):
            run.run_id = new_id

    # LHS already incorporates randomness via seed; all others randomize here.
    # Split-plot designs shuffle whole plots, then runs within each whole
    # plot — a global shuffle would break the whole-plot structure.
    if cfg.operation == "split_plot":
        runs = _randomize_within_whole_plots(runs, seed=seed)
    elif cfg.operation != "latin_hypercube":
        runs = _randomize_run_order(runs, seed=seed)

    factor_names = [f.name for f in cfg.factors]
    n_base = len(base_runs)

    metadata: dict[str, object] = {
        "n_factors": len(cfg.factors),
        "n_base_runs": n_base,
        "n_blocks": cfg.block_count,
        "n_total_runs": len(runs),
        "seed": seed,
    }

    matrix = DesignMatrix(
        runs=runs,
        factor_names=factor_names,
        operation=cfg.operation,
        metadata=metadata,
    )
    # Include alias structure for fractional factorial designs
    if cfg._alias_structure is not None and constraints and dropped:
        # The regular alias map describes the runs before the constraints
        # removed some; describe the runs that are left (DOE-034 F10).
        metadata["alias_structure"] = _constrained_alias_lines(matrix, len(dropped))
    elif cfg._alias_structure is not None:
        metadata["alias_structure"] = cfg._alias_structure
    return matrix


def _constrained_alias_lines(matrix: DesignMatrix, n_dropped: int) -> list[object]:
    """The alias structure ``doe info`` shows for a fractional factorial
    some of whose runs the constraints removed: no longer the regular
    fraction's alias map but the partial aliasing of the runs left."""
    from .aliasing import compute_alias_structure
    n_left = len(matrix.runs)
    lines: list[object] = [
        f"Constraints removed {n_dropped} of {n_dropped + n_left} runs, so this "
        f"is no longer a regular fraction; for the {n_left} runs left:"]
    alias = compute_alias_structure(matrix)
    if alias is None:
        lines.append("(no alias structure: some factor is not at exactly "
                     "two levels in them)")
        return lines
    lines.extend(alias.notes)
    for entry in alias.main_effects + alias.two_factor_interactions:
        if entry.aliased_with:
            partners = ", ".join(f"{p} ({r:.2f})" for p, r in entry.aliased_with)
            lines.append(f"{entry.effect} ~ {partners}")
    return lines


def _full_factorial(cfg: DOEConfig) -> list[ExperimentRun]:
    level_lists = [f.levels for f in cfg.factors]
    factor_names = [f.name for f in cfg.factors]
    runs = []
    for i, combo in enumerate(itertools.product(*level_lists)):
        factor_values = dict(zip(factor_names, combo))
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _pb_matrix(pyDOE3: Any, n_factors: int) -> Any:
    """pyDOE3's Plackett-Burman matrix for *n_factors* factors.

    pbdesign builds only 2^k, 12*2^k and 20*2^k runs and fails an assertion
    for a factor count those sizes do not fit directly (24-27, 32-35, 40,
    48, 64 and more). Ask for more factors until it succeeds and keep the
    first *n_factors* columns: unused columns of a Plackett-Burman design
    are the usual dummy factors, and the design stays orthogonal (DOE-033).
    """
    n = n_factors
    while True:  # ends by n = 2^k - 1 at the latest, which always works
        try:
            return pyDOE3.pbdesign(n)[:, :n_factors]
        except AssertionError:
            n += 1


def _plackett_burman(cfg: DOEConfig) -> list[ExperimentRun]:
    try:
        import pyDOE3
    except ImportError:
        raise ImportError(
            "pyDOE3 is required for Plackett-Burman designs. "
            "Install it with: pip install pyDOE3"
        )

    n_factors = len(cfg.factors)
    matrix = _pb_matrix(pyDOE3, n_factors)
    factor_names = [f.name for f in cfg.factors]

    runs = []
    for i, row in enumerate(matrix):
        factor_values = {}
        for j, val in enumerate(row):
            factor = cfg.factors[j]
            level = factor.levels[0] if val < 0 else factor.levels[1]
            factor_values[factor_names[j]] = level
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _latin_hypercube(cfg: DOEConfig, seed: int | None = None) -> list[ExperimentRun]:
    try:
        import pyDOE3
    except ImportError:
        raise ImportError(
            "pyDOE3 is required for Latin Hypercube designs. "
            "Install it with: pip install pyDOE3"
        )

    n_factors = len(cfg.factors)
    n_samples = cfg.lhs_samples if cfg.lhs_samples > 0 else max(10, 2 * n_factors)

    # The seed reaches pyDOE3 through its own ``seed`` argument (pyDOE3 1.5.0
    # and later). pyDOE3 never reads numpy's global random state, so seeding
    # that had no effect. With seed=None each call draws a fresh design.
    # The maximin criterion compares distances between samples, and fails
    # (a numpy error) when there is only one (DOE-032).
    criterion = {"criterion": "maximin"} if n_samples > 1 else {}
    try:
        matrix = pyDOE3.lhs(n_factors, samples=n_samples, seed=seed, **criterion)
    except TypeError:
        matrix = pyDOE3.lhs(n_factors, samples=n_samples, seed=seed)

    runs = []
    for i, row in enumerate(matrix):
        factor_values = {
            cfg.factors[j].name: _decode_lhs_value(x, cfg.factors[j])
            for j, x in enumerate(row)
        }
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _decode_lhs_value(x: float, factor: Factor) -> str:
    """Map a [0, 1] LHS sample to a factor level string.

    A whole-number factor's sample is rounded (``format_level``), so two
    samples can share a value when the range holds fewer whole numbers than
    there are samples.
    """
    n = len(factor.levels)
    if factor.type == "continuous" and n == 2:
        try:
            low = float(factor.levels[0])
            high = float(factor.levels[1])
            return format_level(factor, low + x * (high - low))
        except ValueError:
            pass
    # categorical / ordinal / non-numeric: bin into levels
    return factor.levels[min(int(x * n), n - 1)]


def _central_composite(cfg: DOEConfig) -> list[ExperimentRun]:
    try:
        import pyDOE3
    except ImportError:
        raise ImportError(
            "pyDOE3 is required for Central Composite designs. "
            "Install it with: pip install pyDOE3"
        )

    n_factors = len(cfg.factors)
    # Face-centered CCD: star points sit on the faces of the factorial cube
    # (alpha=1), so every coded value is in {-1, 0, +1} and decoded values
    # never escape the user-supplied [low, high] range.
    matrix = pyDOE3.ccdesign(n_factors, center=(4, 4), face="faced")

    runs = []
    for i, row in enumerate(matrix):
        factor_values = {
            cfg.factors[j].name: _decode_coded_value(code, cfg.factors[j])
            for j, code in enumerate(row)
        }
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _decode_coded_value(code: float, factor: Factor) -> str:
    """Map a coded value (-1 / 0 / +1) to a string level.

    Used by the central composite, Box-Behnken and definitive screening
    designs. Uses the user-supplied middle level when 3 levels are given;
    otherwise the center is (low + high) / 2. A whole-number factor
    (``levels.is_whole_number``) is rounded to the nearest whole number and
    clamped to [low, high], so the design never leaves the user's range and
    never invents a non-integer middle.
    """
    levels = [float(lv) for lv in factor.levels]
    low, high = levels[0], levels[-1]
    if len(levels) == 3:
        center = levels[1]
    else:
        center = (low + high) / 2.0
    if code >= 0:
        decoded = center + code * (high - center)
    else:
        decoded = center + code * (center - low)
    return format_level(factor, decoded)


def _centre_setting(factor: Factor) -> str:
    """The setting ``augment`` puts a factor at for a centre point.

    For a factor with numeric levels, the midpoint of its lowest and highest
    level: the point the fit codes as 0 (``rsm._decode_factor_value``), so a
    factor with more than two levels is centred on its whole range, not on
    its first two. A categorical factor is held at its first level even when
    its levels are numbers: it has no middle. A factor whose levels are not
    numbers, or that has only one, keeps its first level too.
    """
    from .rsm import _decode_factor_value
    if factor.type in ("continuous", "ordinal") and len(factor.levels) >= 2:
        try:
            return format_level(factor, _decode_factor_value(0.0, factor))
        except ValueError:
            pass
    return factor.levels[0]


def _best_generator_choice(
    base_letters: list[str],
    interactions: list[str],
    n_extra: int,
    factor_names: list[str],
) -> list[str]:
    """Pick generators for the extra factors that maximise the design's resolution.

    Searches over candidate combinations of interaction terms (drawn from
    *interactions*, already ordered longest-first), constructs the implied
    fractional factorial via pyDOE3, and scores it by computing the minimum
    correlation magnitude between every (main effect, 2FI) pair and between
    distinct 2FIs. The combination with the lowest such correlation — i.e.
    the highest resolution — wins. Ties are broken by preferring assignments
    that came earlier (longer-order interactions first).

    The search space is bounded: we cap the number of candidates considered
    per ``r`` to keep this tractable for designs up to ~12 factors, which
    is well past the practical use case for fractional factorials.
    """
    import pyDOE3
    from itertools import combinations as _combinations

    # All candidate combinations of size n_extra from the interaction pool.
    # The pool is already sorted longest-first, so iterating in itertools
    # order naturally prefers higher-order interactions.
    pool = interactions[:]
    if n_extra >= len(pool):
        return pool[:n_extra]

    # Cap candidate count to avoid blow-up on large pools.
    MAX_CANDIDATES = 200
    candidates: list[tuple[str, ...]] = []
    for combo in _combinations(pool, n_extra):
        candidates.append(combo)
        if len(candidates) >= MAX_CANDIDATES:
            break

    base_runs_per_candidate = []
    for combo in candidates:
        gen_string = " ".join(list(base_letters) + list(combo))
        try:
            mat = pyDOE3.fracfact(gen_string)
        except Exception:
            continue
        base_runs_per_candidate.append((combo, mat))

    if not base_runs_per_candidate:
        # Fall back to the longest-first greedy assignment
        return pool[:n_extra]

    # Score each candidate lexicographically by:
    #   1. max |correlation| between a main effect and a 2FI  (lower -> higher resolution)
    #   2. max |correlation| between two distinct 2FIs        (tie-breaker)
    # This separates Resolution III, IV, and V cleanly.
    n_factors = len(factor_names)
    best_key: tuple[float, float] = (float("inf"), float("inf"))
    best_combo = base_runs_per_candidate[0][0]
    for combo, mat in base_runs_per_candidate:
        me_2fi, twofi = _resolution_diagnostics(mat[:, :n_factors])
        key = (me_2fi, twofi)
        if key < best_key:
            best_key = key
            best_combo = combo

    # The capped search above misses good designs once the pool is large
    # (11 factors at Resolution IV need 32 runs, but none of the first 200
    # combinations of 26 interactions is Resolution IV). The textbook
    # constructions below reach the highest resolution these runs allow;
    # they replace the searched choice only when strictly better, so every
    # design the search already got right is unchanged.
    constructed = _resolution_generators(base_letters, n_extra)
    if constructed is not None:
        mat = pyDOE3.fracfact(" ".join(list(base_letters) + constructed))
        if _resolution_diagnostics(mat[:, :n_factors]) < best_key:
            return constructed
    return list(best_combo)


# Generators for the largest Resolution-V fraction in 512 runs (23 factors,
# 9 base factors): each is a bitmask over the base factors (bit i = letter i).
# The lexicographic greedy search in _resolution_v_columns reaches the
# known maxima for 16-256 runs (5, 6, 8, 11, 17 factors) but only 22 here.
_RES_V_512 = (472, 305, 223, 195, 102, 330, 63, 171, 182, 470, 314, 445, 241, 420)


def _resolution_v_columns(k: int) -> list[int]:
    """Generator bitmasks for a large Resolution-V fraction on *k* base factors.

    Resolution V means no defining word shorter than five letters: no four or
    fewer columns (base factors included) multiply to the identity. Columns
    are added greedily in increasing bitmask order while that holds, which
    gives the maximum number of factors for 16 to 256 runs; 512 runs use
    the stored maximum set; larger designs keep the greedy set, which may
    need one doubling more than the theoretical minimum.
    """
    if k == 9:
        return list(_RES_V_512)
    chosen = [1 << i for i in range(k)]
    s1 = set(chosen)
    s2 = {a ^ b for a, b in itertools.combinations(chosen, 2)}
    s3 = {a ^ b ^ c for a, b, c in itertools.combinations(chosen, 3)}
    extras: list[int] = []
    for v in range(1, 1 << k):
        if bin(v).count("1") < 4 or v in s1 or v in s2 or v in s3:
            continue
        s3 |= {v ^ x for x in s2}
        s2 |= {v ^ x for x in s1}
        s1.add(v)
        extras.append(v)
    return extras


def _resolution_columns(k: int, resolution: int) -> list[int]:
    """Generator bitmasks for a fraction of resolution *resolution* (6 or
    more) on *k* base factors.

    Resolution R means no defining word shorter than R letters: no R - 1 or
    fewer columns (base factors included) multiply to the identity, so a new
    column may not be the product of R - 2 or fewer of those already chosen.
    Columns are added greedily in increasing bitmask order while that holds.
    For Resolution VI this gives the textbook maxima: 6 factors in 32 runs,
    7 in 64, 9 in 128 and 12 in 256 (2^(11-3) and 2^(12-4) are Resolution
    VI in 256 runs), and 18 in 512.
    """
    reach = resolution - 2  # products of up to this many columns are barred
    # within[m]: every product of 1..m distinct chosen columns.
    within: list[set[int]] = [set() for _ in range(reach + 1)]
    for i in range(k):
        bit = 1 << i
        for m in range(reach, 1, -1):
            within[m] |= {bit ^ x for x in within[m - 1]}
        for m in range(1, reach + 1):
            within[m].add(bit)
    extras: list[int] = []
    for v in range(1, 1 << k):
        if bin(v).count("1") < resolution - 1 or v in within[reach]:
            continue
        for m in range(reach, 1, -1):
            within[m] |= {v ^ x for x in within[m - 1]}
        for m in range(1, reach + 1):
            within[m].add(v)
        extras.append(v)
    return extras


def _resolution_generators(base_letters: list[str], n_extra: int) -> list[str] | None:
    """Generators giving the highest resolution *n_extra* added factors allow.

    Returns Resolution-V generators when the 2^k runs hold that many factors
    at Resolution V, otherwise Resolution-IV generators when they hold them at
    Resolution IV, otherwise ``None``. Resolution IV uses the foldover
    construction: base factors plus odd-weight interactions (three letters or
    more, longest first). No three odd-weight columns multiply to the
    identity, so every 2^k-run design holds up to 2^(k-1) factors at
    Resolution IV, the textbook maximum.
    """
    k = len(base_letters)
    v_cols = _resolution_v_columns(k)
    if n_extra <= len(v_cols):
        return ["".join(base_letters[i] for i in range(k) if v >> i & 1)
                for v in v_cols[:n_extra]]
    if k + n_extra > 2 ** (k - 1):
        return None
    odd = [
        "".join(combo)
        for r in range(k if k % 2 else k - 1, 2, -2)
        for combo in itertools.combinations(base_letters, r)
    ]
    return odd[:n_extra]


def _design_resolution(coded_design: np.ndarray) -> int:
    """Estimate the resolution of a 2-level coded design.

    Resolution III: main effects fully aliased with at least one 2FI.
    Resolution IV : main effects clean of 2FIs, but 2FIs aliased in pairs.
    Resolution V+ : all 2FIs orthogonal to each other; the exact resolution
    is the length of the shortest defining word (5, 6, ...). A design with
    no defining word (the full factorial) has no confounding at all, so it
    scores one more than its number of factors, above any word it could have.
    """
    score_me_2fi, score_2fi_2fi = _resolution_diagnostics(coded_design)
    if score_me_2fi > 1.0 - 1e-6:
        return 3
    if score_2fi_2fi > 1.0 - 1e-6:
        return 4
    from .aliasing import shortest_word_length
    word = shortest_word_length(coded_design, start=5)
    return coded_design.shape[1] + 1 if word is None else word


def _resolution_diagnostics(coded_design: np.ndarray) -> tuple[float, float]:
    """Return (max |corr| ME-vs-2FI, max |corr| between 2FIs)."""
    import numpy as np
    from itertools import combinations as _combinations
    n, k = coded_design.shape
    if k < 2:
        return 0.0, 0.0
    twofi_pairs = list(_combinations(range(k), 2))
    twofi = np.column_stack([coded_design[:, a] * coded_design[:, b]
                             for a, b in twofi_pairs])
    cols = np.column_stack([coded_design, twofi])
    norms = np.linalg.norm(cols, axis=0)
    if not np.all(norms > 0):
        return 1.0, 1.0
    R = np.abs((cols.T @ cols) / np.outer(norms, norms))
    np.fill_diagonal(R, 0.0)
    me_2fi = float(R[:k, k:].max()) if R[:k, k:].size else 0.0
    twofi_block = R[k:, k:]
    twofi_max = float(twofi_block.max()) if twofi_block.size else 0.0
    return me_2fi, twofi_max


def _alias_score(coded_design: np.ndarray) -> float:
    """Maximum absolute correlation between (ME, 2FI) and (2FI, 2FI) pairs.

    A score of 0 means a clean Resolution-V or higher design; 1.0 means
    full aliasing somewhere (Resolution III). Smaller is better.
    Kept as a public helper for compatibility; new code should use
    ``_resolution_diagnostics`` for finer-grained comparisons.
    """
    me_2fi, twofi = _resolution_diagnostics(coded_design)
    return max(me_2fi, twofi)


_MA_CATALOGUE: dict[str, list[int]] | None = None


def _ma_catalogue() -> dict[str, list[int]]:
    """FrF2's minimum-aberration designs, keyed ``"runs:factors"``.

    Each value lists the added factors' columns in Yates order: bit i of a
    column is base factor i, so 7 is ABC. Read once from
    ``doe/data/ma_catalogue.json``, which ``tests/reference/r/ma_catalogue.R``
    writes from FrF2's ``catlg`` (Chen, Sun and Wu 1993 to 32 runs; Block
    and Mee 2005 and Xu 2009 beyond), keeping for each number of factors and
    each resolution the smallest run size that reaches it.
    """
    global _MA_CATALOGUE
    if _MA_CATALOGUE is None:
        import json
        from importlib.resources import files
        text = files("doe").joinpath("data", "ma_catalogue.json").read_text(encoding="utf-8")
        _MA_CATALOGUE = {key: entry["columns"]
                         for key, entry in json.loads(text)["designs"].items()}
    return _MA_CATALOGUE


def _catalogue_generators(base_letters: list[str], n_factors: int) -> list[str] | None:
    """Generators of the minimum-aberration fraction of *n_factors* factors
    in 2^len(*base_letters*) runs, or ``None`` when the catalogue has none.

    Minimum aberration (Fries and Hunter 1980) is the highest resolution and,
    among the designs that have it, the fewest shortest defining words: the
    fewest main effects aliased with 2FIs at Resolution III, the fewest pairs
    of 2FIs aliased with each other at Resolution IV.
    """
    k = len(base_letters)
    columns = _ma_catalogue().get(f"{2 ** k}:{n_factors}")
    if columns is None:
        return None
    return ["".join(base_letters[i] for i in range(k) if c >> i & 1) for c in columns]


def _min_fraction_exponent(n_factors: int, min_res: int) -> int:
    """The smallest m such that a fraction of *n_factors* factors in 2^m runs
    can reach Resolution *min_res*, by the Griesmer bound.

    A 2^(n - p) fraction's defining relation is a binary linear code of
    length n (the factors), dimension p (the generators) and minimum weight
    equal to the resolution. The Griesmer bound (Griesmer 1960; MacWilliams
    and Sloane 1977, ch. 17) says such a code exists only if
    n >= sum_{i < p} ceil(R / 2^i), so no fraction at Resolution R has
    fewer than 2^(n - p) runs for the largest p meeting it. Above
    Resolution n this gives the full factorial, at Resolution n the half
    fraction. It is a lower bound: the search starts there and may need
    more runs.
    """
    if min_res < 3:
        return min(2, n_factors)
    p, used = 0, 0
    while True:
        used += -(-min_res // 2 ** p)  # ceil(R / 2^p)
        if used > n_factors:
            return n_factors - p
        p += 1


def _fractional_factorial_matrix(
    n_factors: int, min_res: int, max_runs: int | None = None,
) -> np.ndarray | None:
    """The coded matrix ``fractional_factorial`` builds for *n_factors*.

    With *max_runs*, the search stops as soon as the next candidate would
    need more runs than that and returns ``None``: ``doe suggest`` uses this
    to learn whether the design fits a budget without building a huge
    fallback it would only discard.
    """
    import pyDOE3
    from itertools import combinations

    factor_names = [f"x{i}" for i in range(n_factors)]

    # Determine the smallest k whose run budget supports the user's
    # min_resolution (or just enough columns when min_resolution is 0).
    # We try increasing k and search generator combinations; the first
    # k that satisfies the resolution target wins.
    matrix = None
    # No fraction smaller than the Griesmer bound reaches min_res: start the
    # search there, and refuse at once when even that is over max_runs,
    # rather than building every smaller fraction first (DOE-034 F11). A
    # resolution above n is reached only by the full factorial, Resolution n
    # only by the half fraction (one word, all n letters).
    fewest = _min_fraction_exponent(n_factors, min_res)
    if max_runs is not None and 2 ** fewest > max_runs:
        return None
    first_k = max(2, fewest)
    last_k = n_factors if min_res <= n_factors else 1
    for candidate_k in range(first_k, last_k + 1):
        if max_runs is not None and 2 ** candidate_k > max_runs:
            return None
        # Need candidate_k + interactions >= n_factors columns
        n_interactions = sum(
            len(list(combinations(range(candidate_k), r)))
            for r in range(2, candidate_k + 1)
        )
        if candidate_k + n_interactions < n_factors:
            continue

        base_letters = [chr(ord('a') + i) for i in range(candidate_k)]
        interactions: list[str] = []
        for r in range(candidate_k, 1, -1):
            for combo in combinations(base_letters, r):
                interactions.append("".join(combo))

        catalogued = (_catalogue_generators(base_letters, n_factors)
                      if n_factors > candidate_k else None)
        high = (_resolution_columns(candidate_k, min_res)
                if min_res >= 6 and n_factors > candidate_k and catalogued is None else [])
        if n_factors == candidate_k:
            extras: list[str] = []
        elif catalogued is not None:
            # The minimum-aberration design: the highest resolution these
            # runs allow and, at that resolution, the fewest shortest words.
            extras = catalogued
        elif len(high) >= n_factors - candidate_k:
            # Resolution VI and above: the search below only separates
            # Resolution III, IV and V, so build these from the construction.
            extras = ["".join(base_letters[i] for i in range(candidate_k) if v >> i & 1)
                      for v in high[:n_factors - candidate_k]]
        else:
            extras = _best_generator_choice(
                base_letters, interactions, n_factors - candidate_k, factor_names,
            )

        gen_string = " ".join(base_letters + extras)
        candidate_matrix = pyDOE3.fracfact(gen_string)
        candidate_resolution = _design_resolution(candidate_matrix[:, :n_factors])

        # Either no minimum was requested, or this k achieves it.
        if min_res == 0 or candidate_resolution >= min_res:
            matrix = candidate_matrix
            break

    if matrix is None:
        # (Over max_runs this was refused above or in the loop.)
        # min_resolution not achievable even with k = n_factors (full factorial).
        # Fall back to full factorial (the user gets Resolution >> requested).
        base_letters = [chr(ord('a') + i) for i in range(n_factors)]
        gen_string = " ".join(base_letters)
        matrix = pyDOE3.fracfact(gen_string)

    return matrix


def _fractional_factorial(cfg: DOEConfig) -> list[ExperimentRun]:
    try:
        import pyDOE3  # noqa: F401  (availability check)
    except ImportError:
        raise ImportError(
            "pyDOE3 is required for Fractional Factorial designs. "
            "Install it with: pip install pyDOE3"
        )

    n_factors = len(cfg.factors)
    factor_names = [f.name for f in cfg.factors]
    min_res = max(0, int(getattr(cfg, "min_resolution", 0) or 0))
    matrix = _fractional_factorial_matrix(n_factors, min_res, max_runs=MAX_RUNS)
    if matrix is None:
        raise ValueError(
            f"This fractional_factorial design needs more than {MAX_RUNS:,} "
            f"runs to reach Resolution {min_res} with {n_factors} factors, "
            f"more than doe builds. Ask for a lower min_resolution or use "
            f"fewer factors.")

    # Compute alias structure
    try:
        from .aliasing import fracfact_alias_map
        alias_info = fracfact_alias_map(matrix, names=factor_names)
        if isinstance(alias_info, tuple) and len(alias_info) >= 1:
            # alias_info may be (alias_map, alias_vectors) or just alias_map
            cfg._alias_structure = alias_info[0] if isinstance(alias_info[0], list) else list(alias_info[0])
        elif isinstance(alias_info, list):
            cfg._alias_structure = alias_info
    except Exception:
        pass  # alias analysis is optional

    runs = []
    for i, row in enumerate(matrix):
        factor_values = {}
        for j, val in enumerate(row):
            factor = cfg.factors[j]
            level = factor.levels[0] if val < 0 else factor.levels[1]
            factor_values[factor_names[j]] = level
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _box_behnken(cfg: DOEConfig) -> list[ExperimentRun]:
    try:
        import pyDOE3
    except ImportError:
        raise ImportError(
            "pyDOE3 is required for Box-Behnken designs. "
            "Install it with: pip install pyDOE3"
        )

    n_factors = len(cfg.factors)
    matrix = pyDOE3.bbdesign(n_factors, center=3)

    # Every coded value is -1, 0 or +1, decoded as the central composite
    # decodes them: a whole-number factor's middle is rounded, as 16.5 to 16.
    runs = []
    for i, row in enumerate(matrix):
        factor_values = {
            cfg.factors[j].name: _decode_coded_value(code, cfg.factors[j])
            for j, code in enumerate(row)
        }
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _split_plot(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a split-plot design.

    Exactly one factor must carry ``role='whole_plot'`` (the hard-to-change
    factor). For each level of the whole-plot factor — repeated
    ``cfg.whole_plot_replicates`` times — every combination of the
    subplot (easy-to-change) factors is run inside a single whole plot.
    Whole plots are randomised at outer order and subplot runs at inner
    (by ``_randomize_within_whole_plots``).

    Returned runs carry both ``whole_plot_id`` (1..n_whole_plots) and a
    ``block_id`` of 1; the block subsystem stays orthogonal so users can
    still ask for explicit blocks of split-plot designs by setting
    ``block_count > 1`` (each whole plot is then replicated per block,
    with ids that stay unique across blocks).
    """
    whole_plot_factors = [f for f in cfg.factors if f.role == "whole_plot"]
    subplot_factors = [f for f in cfg.factors if f.role != "whole_plot"]
    htc = whole_plot_factors[0]

    # All combinations of subplot factor levels (full factorial inside the plot)
    subplot_combos: list[dict[str, str]] = [{}]
    for f in subplot_factors:
        next_combos: list[dict[str, str]] = []
        for combo in subplot_combos:
            for lv in f.levels:
                merged = dict(combo)
                merged[f.name] = lv
                next_combos.append(merged)
        subplot_combos = next_combos

    n_replicates = max(1, int(getattr(cfg, "whole_plot_replicates", 1) or 1))

    runs: list[ExperimentRun] = []
    run_id = 1
    whole_plot_id = 1
    for htc_level in htc.levels:
        for _replicate in range(n_replicates):
            for sub in subplot_combos:
                fv = {htc.name: htc_level}
                fv.update(sub)
                runs.append(ExperimentRun(
                    run_id=run_id,
                    block_id=1,
                    factor_values=fv,
                    whole_plot_id=whole_plot_id,
                ))
                run_id += 1
            whole_plot_id += 1
    return runs


def _numeric_levels(factor: Factor) -> bool:
    """True if *factor* has at least two levels and every one is a number."""
    if len(factor.levels) < 2:
        return False
    try:
        [float(lv) for lv in factor.levels]
    except ValueError:
        return False
    return True


def _add_center_point_replicates(
    runs: list[ExperimentRun],
    factors: list[Factor],
    n_per_block: int,
    block_count: int,
    operation: str = "",
) -> list[ExperimentRun]:
    """Append N center-point runs to each block.

    A center point puts every continuous or ordinal factor with numeric
    levels at the middle of its whole range, as ``augment`` does
    (``_centre_setting``): a factor with three or more levels is centred
    between its lowest and highest, not left at its first level. A
    categorical factor has no middle, even when its levels are numbers, so
    it is held at its first level; so is a factor whose levels are not
    numbers. In a mixture design the centre point is the overall centroid,
    every component at proportion 1/q, so that it lies on the simplex like
    the other runs (Cornell, *Experiments with Mixtures*, ch. 2). Bails out
    with a no-op when no factor has a numeric range, since center points
    would be indistinguishable from the corners.
    """
    centre_values: dict[str, str] = {}
    has_numeric_range = False
    from .mixture import is_mixture_operation
    if is_mixture_operation(operation):
        q = len(factors)
        for f in factors:
            centre_values[f.name] = _mixture_level(f, 1.0 / q)
        has_numeric_range = True
    for f in factors:
        if f.name in centre_values:
            continue
        if f.type in ("continuous", "ordinal") and _numeric_levels(f):
            # %g (no trailing zeros), or a whole number for a
            # whole-number factor.
            centre_values[f.name] = _centre_setting(f)
            has_numeric_range = True
            continue
        # Fallback: keep the first level for categorical / non-numeric factors.
        centre_values[f.name] = f.levels[0] if f.levels else ""

    if not has_numeric_range:
        # Every factor is categorical or single-level — center points
        # would just duplicate corner runs.  Skip silently.
        return runs

    next_id = max((r.run_id for r in runs), default=0) + 1
    out = list(runs)
    for block_id in range(1, max(1, block_count) + 1):
        for _ in range(n_per_block):
            out.append(ExperimentRun(
                run_id=next_id,
                block_id=block_id,
                factor_values=dict(centre_values),
            ))
            next_id += 1
    return out


def _apply_blocks(base_runs: list[ExperimentRun], block_count: int) -> list[ExperimentRun]:
    # A split-plot design's whole plots are physical units: the copy of
    # whole plot 1 in block 2 is a different plot from whole plot 1 in
    # block 1, so it gets its own id (offset by the plots per block).
    n_plots = max((base.whole_plot_id for base in base_runs), default=0)
    all_runs = []
    run_id = 1
    for block_id in range(1, block_count + 1):
        for base in base_runs:
            whole_plot_id = base.whole_plot_id
            if whole_plot_id > 0:
                whole_plot_id += (block_id - 1) * n_plots
            all_runs.append(
                ExperimentRun(
                    run_id=run_id,
                    block_id=block_id,
                    factor_values=dict(base.factor_values),
                    whole_plot_id=whole_plot_id,
                )
            )
            run_id += 1
    return all_runs


def _definitive_screening(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a Definitive Screening Design (Jones and Nachtsheim 2011).

    Built from a conference matrix C (``doe.conference``): the runs C, -C
    and one centre run, at three levels (-1, 0, +1). For m factors that is
    2m + 1 runs when m is even and 2m + 3 when m is odd (the conference
    matrix of order m + 1 with a column dropped, Xiao, Lin and Bai 2012).
    The main effects are orthogonal to each other and to every squared and
    two-factor-interaction column.
    """
    from .conference import definitive_screening_matrix

    matrix = definitive_screening_matrix(len(cfg.factors))
    categorical = [j for j, f in enumerate(cfg.factors) if f.type == "categorical"]
    if categorical:
        matrix = _dsd_with_categorical(matrix, categorical)
    runs = []
    for i, row in enumerate(matrix):
        factor_values = {
            cfg.factors[j].name: (
                cfg.factors[j].levels[0 if code < 0 else 1] if j in categorical
                else _decode_coded_value(float(code), cfg.factors[j]))
            for j, code in enumerate(row)
        }
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _dsd_with_categorical(matrix: np.ndarray, columns: list[int]) -> np.ndarray:
    """A definitive screening matrix with two-level categorical *columns*.

    Jones and Nachtsheim's (2013) "DSD-augment" construction ("Definitive
    Screening Designs with Added Two-Level Categorical Factors", J. Quality
    Technology 45(2), 121-129; the designs ``daewr::DefScreen`` tabulates):
    a categorical factor has no middle level, so in each such column the 0
    of row i of C becomes +1 or -1 and the 0 of its fold-over row in -C the
    opposite sign, which keeps the fold-over (every main effect orthogonal
    to every two-factor interaction and squared term) and each column
    balanced. The one centre run becomes two, the categorical factors all
    at +1 in one and all at -1 in the other, so the design has one run more.

    The sign put in place of each 0 is free, and it sets how strongly the
    categorical columns correlate with each other (each continuous column
    correlates with a categorical one by 2 / n whatever the sign): the
    signs chosen make as few categorical pairs as possible correlate by
    6 / n rather than 2 / n.
    """
    import numpy as np
    body = np.array(matrix[:-1], dtype=float)
    half = len(body) // 2
    zero_row = {j: int(np.flatnonzero(body[:half, j] == 0)[0]) for j in columns}
    signs = _categorical_zero_signs(body[:half], columns, zero_row)
    for j in columns:
        body[zero_row[j], j] = signs[j]
        body[half + zero_row[j], j] = -signs[j]
    centre_hi = np.zeros(matrix.shape[1])
    centre_hi[columns] = 1.0
    return np.vstack([body, centre_hi, -centre_hi])


def _categorical_zero_signs(
    c: np.ndarray, columns: list[int], zero_row: dict[int, int],
) -> dict[int, float]:
    """Signs for the 0 of each categorical column of the conference rows *c*.

    With sign s_j in row r_j of column j, the inner product of categorical
    columns j and l over C, -C and the two centre runs is
    2 (s_j C[r_j, l] + s_l C[r_l, j]) + 2: 2 when the bracket is 0 or -2,
    6 when it is +2. Every assignment is tried for up to 12 categorical
    columns (the first, lowest-scoring one wins), then single sign flips
    are made while they help.
    """
    import itertools

    def bad_pairs(signs: dict[int, float]) -> int:
        return sum(
            signs[j] * c[zero_row[j], l] + signs[l] * c[zero_row[l], j] > 0
            for j, l in itertools.combinations(columns, 2))

    if len(columns) <= 12:
        return min((dict(zip(columns, combo))
                    for combo in itertools.product((1.0, -1.0), repeat=len(columns))),
                   key=bad_pairs)
    signs = dict.fromkeys(columns, 1.0)
    improved = True
    while improved:
        improved = False
        for j in columns:
            before = bad_pairs(signs)
            signs[j] = -signs[j]
            if bad_pairs(signs) < before:
                improved = True
            else:
                signs[j] = -signs[j]
    return signs


def _taguchi_columns(column_levels: list[int], factor_levels: list[int]) -> list[int] | None:
    """Columns of an orthogonal array to put each factor in, or None.

    A factor needs a column with at least as many levels as it has; a
    column with more levels takes it by the dummy-level method (its extra
    levels repeat the factor's first ones). The factors with the most
    levels choose first, each taking the free column with the fewest
    levels that is enough (the leftmost on a tie).
    """
    free = list(range(len(column_levels)))
    chosen = [0] * len(factor_levels)
    for j in sorted(range(len(factor_levels)), key=lambda j: -factor_levels[j]):
        fits = [c for c in free if column_levels[c] >= factor_levels[j]]
        if not fits:
            return None
        best = min(fits, key=lambda c: column_levels[c])
        chosen[j] = best
        free.remove(best)
    return chosen


def _taguchi(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a Taguchi orthogonal array design.

    Uses the smallest of pyDOE3's orthogonal arrays that has a column for
    every factor with enough levels (:func:`_taguchi_columns`), and raises
    ``ValueError`` when none has.
    """
    try:
        import pyDOE3
    except ImportError:
        raise ImportError(
            "pyDOE3 is required for Taguchi designs. "
            "Install it with: pip install pyDOE3"
        )

    levels_per_factor = [len(f.levels) for f in cfg.factors]

    # Arrays are tried smallest first; a mixed array (L18 is 6^1 3^6) is
    # judged column by column, not by its largest level.
    best = None
    for oa_name in pyDOE3.list_orthogonal_arrays():
        try:
            oa = pyDOE3.get_orthogonal_array(oa_name)
        except Exception:
            continue
        column_levels = [int(oa[:, c].max()) + 1 for c in range(oa.shape[1])]
        columns = _taguchi_columns(column_levels, levels_per_factor)
        if columns is not None and (best is None or oa.shape[0] < best[0].shape[0]):
            best = (oa, columns)
    if best is None:
        raise ValueError(
            f"No Taguchi orthogonal array has room for {len(levels_per_factor)} factor(s) "
            f"with {', '.join(str(n) for n in levels_per_factor)} levels (pyDOE3's "
            f"arrays: {', '.join(pyDOE3.list_orthogonal_arrays())}). "
            "Use fewer levels or factors, or full_factorial or d_optimal.")
    oa, columns = best
    matrix = oa[:, columns]

    factor_names = [f.name for f in cfg.factors]
    runs = []
    for i, row in enumerate(matrix):
        factor_values = {}
        for j, val in enumerate(row):
            factor = cfg.factors[j]
            level_idx = int(val) % len(factor.levels)
            factor_values[factor_names[j]] = factor.levels[level_idx]
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _d_optimal(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a D-optimal design using coordinate exchange algorithm.

    Maximizes det(X'X) to get the most information-rich design for a
    given number of runs.
    """
    import numpy as np
    from .rsm import _build_design_matrix, _factor_columns

    # The linear model's columns besides the intercept: one per factor, but
    # k - 1 for a factor with k > 2 levels coded by its levels.
    n_columns = sum(len(_factor_columns(f)) for f in cfg.factors)
    # Default n_runs: 2 * n_terms for linear model
    n_runs = cfg.lhs_samples if cfg.lhs_samples > 0 else max(n_columns + 2, 2 * n_columns)

    # Build a candidate set. For continuous factors with only 2 levels we'd
    # otherwise be stuck with corner-only candidates, so add interior points
    # at low / mid / high to give the coordinate-exchange algorithm room to
    # pick a more information-rich design.
    enriched_levels = []
    for f in cfg.factors:
        if f.type in ("continuous", "ordinal") and len(f.levels) == 2:
            try:
                low = float(f.levels[0])
                high = float(f.levels[1])
                mid = (low + high) / 2.0
                enriched_levels.append([
                    format_level(f, v) for v in (low, mid, high)
                ])
                continue
            except (TypeError, ValueError):
                pass
        enriched_levels.append(list(f.levels))
    level_lists = enriched_levels
    all_candidates = list(itertools.product(*level_lists))

    if len(all_candidates) <= n_runs:
        # If fewer candidates than runs, just use all of them
        factor_names = [f.name for f in cfg.factors]
        runs = []
        for i, combo in enumerate(all_candidates):
            factor_values = dict(zip(factor_names, combo))
            runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
        return runs

    rng = np.random.default_rng(42)

    # Start with random subset
    indices = rng.choice(len(all_candidates), size=n_runs, replace=False)
    current_design = [all_candidates[i] for i in indices]

    factor_names = [f.name for f in cfg.factors]

    def design_to_runs(design: list[tuple[str, ...]]) -> list[ExperimentRun]:
        return [
            ExperimentRun(run_id=i + 1, block_id=1,
                         factor_values=dict(zip(factor_names, combo)))
            for i, combo in enumerate(design)
        ]

    def compute_d_criterion(design: list[tuple[str, ...]]) -> float:
        runs_list = design_to_runs(design)
        X, _ = _build_design_matrix(runs_list, factor_names, cfg.factors, model_type="linear")
        try:
            return float(np.linalg.det(X.T @ X))
        except Exception:
            return 0.0

    # Row exchange: iteratively swap rows to maximize D-criterion
    best_d = compute_d_criterion(current_design)
    improved = True
    max_iters = 100

    for iteration in range(max_iters):
        if not improved:
            break
        improved = False
        for i in range(n_runs):
            current_row = current_design[i]
            best_row = current_row
            for candidate in all_candidates:
                if candidate == current_row:
                    continue
                # Skip if candidate already in design
                if candidate in current_design:
                    continue
                current_design[i] = candidate
                d_val = compute_d_criterion(current_design)
                if d_val > best_d:
                    best_d = d_val
                    best_row = candidate
                    improved = True
                current_design[i] = current_row
            current_design[i] = best_row

    return design_to_runs(current_design)


def _d_optimal_augment(
    existing_runs: list[ExperimentRun],
    cfg: DOEConfig,
    n_new: int,
    max_run_id: int,
    max_block_id: int,
    seed: int | None = None,
    mixture: bool = False,
) -> list[ExperimentRun]:
    """Pick *n_new* candidate rows that maximise det(X'X) for the pooled
    design. Existing rows are kept fixed; new rows come from a candidate
    set of corner + midpoint level combinations. For a *mixture* design
    the candidates are blends (``_mixture_candidates``) and X is the
    Scheffé model's (``mixture.scheffe_form`` for the pooled run count).

    Uses coordinate exchange: start from a random subset, then for each
    new row try every candidate and pick the one that gives the largest
    determinant. Iterate until no swap improves the score. *seed* picks
    the random starting subset; without one the start is fixed (seed 42)
    so the same design always gets the same augmentation runs.
    """
    import numpy as np
    from .rsm import _build_design_matrix

    factor_names = [f.name for f in cfg.factors]

    # Same enrichment as _d_optimal: 2-level continuous factors get a midpoint.
    enriched_levels = []
    for f in cfg.factors:
        if f.type in ("continuous", "ordinal") and len(f.levels) == 2:
            try:
                low = float(f.levels[0])
                high = float(f.levels[1])
                mid = (low + high) / 2.0
                enriched_levels.append([format_level(f, v) for v in (low, mid, high)])
                continue
            except (TypeError, ValueError):
                pass
        enriched_levels.append(list(f.levels))
    candidates = list(itertools.product(*enriched_levels))
    if mixture:
        candidates = [tuple(_mixture_settings(cfg, shares).values())
                      for shares in _mixture_candidates(len(cfg.factors))]
    # Only feasible candidates may be chosen, so the exchange draws its
    # replacements from inside the constraints.
    from .constraints import feasibility_check
    feasible = feasibility_check(list(cfg.constraints or []), cfg.fixed_factors)
    if feasible is not None:
        candidates = [c for c in candidates if feasible(dict(zip(factor_names, c)))]

    rng = np.random.default_rng(42 if seed is None else seed)

    def runs_for(combos: list[tuple[str, ...]]) -> list[ExperimentRun]:
        out: list[ExperimentRun] = []
        rid = max_run_id
        for combo in combos:
            rid += 1
            out.append(ExperimentRun(
                run_id=rid, block_id=max_block_id + 1,
                factor_values=dict(zip(factor_names, combo)),
            ))
        return out

    def score(extra_combos: list[tuple[str, ...]]) -> float:
        pooled = list(existing_runs) + runs_for(extra_combos)
        if mixture:
            from .mixture import scheffe_form, scheffe_row
            form = scheffe_form(len(factor_names), len(pooled))
            X = np.array([scheffe_row([float(r.factor_values[n]) for n in factor_names],
                                      form) for r in pooled])
            return float(np.linalg.det(X.T @ X))
        try:
            X, _ = _build_design_matrix(pooled, factor_names, cfg.factors,
                                          model_type="linear")
            return float(np.linalg.det(X.T @ X))
        except Exception:
            return 0.0

    if not candidates:
        return list(existing_runs)
    if len(candidates) <= n_new:
        return list(existing_runs) + runs_for(list(candidates))

    # Initial: random subset
    init_idx = rng.choice(len(candidates), size=n_new, replace=False)
    current = [candidates[int(i)] for i in init_idx]
    best_score = score(current)

    improved = True
    iteration = 0
    while improved and iteration < 200:
        improved = False
        iteration += 1
        for slot in range(n_new):
            saved = current[slot]
            for cand in candidates:
                if cand == saved:
                    continue
                trial = list(current)
                trial[slot] = cand
                s = score(trial)
                if s > best_score * (1 + 1e-9):
                    current = trial
                    best_score = s
                    improved = True
                    break

    return list(existing_runs) + runs_for(current)


# Default number of centre runs each augmentation type adds.
_AUGMENT_CENTRE_RUNS = {"center_points": 3, "star_points": 2}


def star_alpha(alpha: str | float, n_star: int) -> float:
    """The coded distance from the centre at which ``augment`` puts a star point.

    ``"rotatable"`` is ``(2**k) ** (1/4)``, where *k* is the number of
    factors that get star points (continuous or ordinal, with numeric
    levels): 1.682 for three. It makes the design rotatable when the
    existing runs are the full two-level factorial over those factors.
    ``"face"`` is 1: the star points sit on the faces of the factorial
    cube, inside the levels. A positive number is used as given.
    """
    if isinstance(alpha, str):
        key = alpha.strip().lower()
        if key == "rotatable":
            return float((2 ** n_star) ** 0.25)
        if key == "face":
            return 1.0
        try:
            value = float(key)
        except ValueError:
            value = math.nan
    else:
        value = float(alpha)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            f"alpha must be 'rotatable', 'face' or a positive number, not {alpha!r}")
    return value


def _star_factors(cfg: DOEConfig) -> list[Factor]:
    """The factors ``augment`` puts star points on: continuous or ordinal
    factors whose levels are numbers spanning a range. Categorical factors
    are held at a level, never starred."""
    from .rsm import _factor_range
    chosen = []
    for factor in cfg.factors:
        if factor.type not in ("continuous", "ordinal"):
            continue
        try:
            low, high = _factor_range(factor)
        except ValueError:
            continue
        if high > low:
            chosen.append(factor)
    return chosen


def _allowed_minimum(factor: Factor) -> tuple[float, bool, str] | None:
    """The least value a star point may take for *factor*, or None if any.

    A star point leaves the range of the levels by design, but not the
    range of values the factor can take. doe knows that range only from the
    levels' sign: when every level is positive a setting must stay positive
    (at least 1 for a whole-number factor, ``levels.is_whole_number``), and
    when none is negative it must not go below 0. Returns the bound,
    whether the bound itself is allowed, and the reason, for messages.
    """
    from .rsm import _factor_range
    low, _high = _factor_range(factor)
    if low > 0:
        if is_whole_number(factor):
            return 1.0, True, "at least 1: its levels are positive whole numbers"
        return 0.0, False, "above 0: its levels are all positive"
    if low == 0:
        return 0.0, True, "at least 0: none of its levels is negative"
    return None


def _block_confounded_with_curvature(
    runs: list[ExperimentRun], factor_names: list[str], factors: list[Factor],
) -> bool:
    """Whether a quadratic fit of *runs* cannot tell its blocks apart from
    its own terms: the block columns add less to the rank of the model
    matrix than there are of them. A block of centre points added to a
    two-level factorial with none is the usual case: the block shift and
    the squared terms are then the same column."""
    import numpy as np
    from .rsm import _build_design_matrix
    blocks = sorted({r.block_id for r in runs})
    plain, _ = _build_design_matrix(runs, factor_names, factors, model_type="quadratic")
    blocked, _ = _build_design_matrix(runs, factor_names, factors,
                                      model_type="quadratic", blocks=blocks)
    gain = int(np.linalg.matrix_rank(blocked)) - int(np.linalg.matrix_rank(plain))
    return gain < len(blocks) - 1


def _fold_level(factor: Factor, value: str) -> str:
    """The fold-over of one setting of a two-level *factor*.

    The low and high levels swap. A numeric setting between or beyond them
    is mirrored about the middle of the range, so a centre run stays a
    centre run and a star point goes to the other side (before DOE-032
    every setting but the low level became the low level). A setting that
    is neither level and not a number is kept.
    """
    low, high = factor.levels
    if value == low:
        return high
    if value == high:
        return low
    if value == _centre_setting(factor):
        return value
    try:
        return format_level(factor, float(low) + float(high) - float(value), clamp=False)
    except ValueError:
        return value


def _mixture_settings(cfg: DOEConfig, shares: list[float]) -> dict[str, str]:
    """A blend of the mixture components, given as proportions adding to 1,
    in the components' units: each component's ``_mixture_level``, the one
    conversion the mixture designs write their runs with."""
    return {f.name: _mixture_level(f, share) for f, share in zip(cfg.factors, shares)}


def _mixture_axial_blends(q: int) -> list[list[float]]:
    """The axial check blends of a *q*-component simplex: each halfway from
    the centroid to a vertex, the component at (q + 1) / 2q and every other
    at 1 / 2q (Cornell, Experiments with Mixtures, the augmented
    simplex-centroid design)."""
    return [[(q + 1) / (2 * q) if j == i else 1 / (2 * q) for j in range(q)]
            for i in range(q)]


def _mixture_candidates(q: int) -> list[list[float]]:
    """The blends ``augment --type d_optimal`` chooses from for a mixture:
    the simplex-centroid points (every vertex and the centroid of every
    face) and the axial check blends."""
    points = []
    for r in range(1, q + 1):
        for combo in itertools.combinations(range(q), r):
            points.append([1.0 / r if j in combo else 0.0 for j in range(q)])
    return points + _mixture_axial_blends(q)


def augment_design(
    existing_matrix: DesignMatrix,
    cfg: DOEConfig,
    augment_type: str = "fold_over",
    *,
    alpha: str | float = "rotatable",
    out_of_range: str = "refuse",
    n_center: int | None = None,
    seed: int | None = None,
) -> DesignMatrix:
    """Augment an existing design with additional runs, in a new block.

    Parameters
    ----------
    existing_matrix : DesignMatrix
        The existing design to augment.
    cfg : DOEConfig
        The experiment configuration.
    augment_type : str
        One of "fold_over", "star_points", "center_points", "d_optimal".
    alpha : str or float
        star_points: the coded distance of each star point from the centre,
        ``"rotatable"`` (default), ``"face"`` or a positive number
        (:func:`star_alpha`).
    out_of_range : str
        star_points: what to do with a star point outside the values its
        factor can take (:func:`_allowed_minimum`): ``"refuse"`` (default)
        raises ``ValueError``; ``"clamp"`` moves it to the factor's lowest
        level and records a warning; ``"allow"`` writes it as it is and
        records a warning (for a factor whose levels' sign says nothing about
        its real limits).
    n_center : int or None
        Centre runs to add: 3 by default for center_points, and 2 for
        star_points, which puts them in the star points' block.
    seed : int | None
        Random seed. The new runs form one new block whose run order is
        randomised, as ``generate_design`` randomises each block: the same
        seed gives the same order. With no seed, the seed the existing design
        was built with (``metadata["seed"]``) is used, and only a design built
        without one gets a fresh order each call.
        For "d_optimal" the seed also picks the coordinate exchange's
        starting subset (a fixed start when no seed is given).

    A mixture design (``mixture.is_mixture_operation``) is augmented on the
    simplex, so every new run is a blend whose components add to 100%
    (DOE-034 F17): a centre point is the overall centroid, the star points
    are the axial check blends (each component at (q + 1) / 2q, the others
    at 1 / 2q) plus centroid runs, and d_optimal chooses among the
    simplex-centroid points and the axial blends by the Scheffé model.
    fold_over has no meaning for a blend and raises ``ValueError``.

    Returns
    -------
    DesignMatrix with additional runs appended. ``metadata["warnings"]``
    lists what the caller should be told: clamped or allowed star points, and a new
    block that a quadratic fit cannot separate from curvature;
    ``metadata["notes"]`` names the factors held at a level.
    """
    if out_of_range not in ("refuse", "clamp", "allow"):
        raise ValueError(
            f"out_of_range must be 'refuse', 'clamp' or 'allow', not {out_of_range!r}")
    if n_center is None:
        n_center = _AUGMENT_CENTRE_RUNS.get(augment_type, 0)
    if n_center < 0:
        raise ValueError(f"the number of centre runs cannot be negative ({n_center})")
    if n_center > MAX_RUNS:
        raise ValueError(f"--center {n_center:,} is more runs than doe builds "
                         f"({MAX_RUNS:,}).")

    if seed is None:
        # Without --seed, a design built with a seed is augmented with the
        # same seed, so a repeatable experiment stays repeatable (DOE-029).
        saved = existing_matrix.metadata.get("seed")
        if isinstance(saved, int) and not isinstance(saved, bool):
            seed = saved

    existing_runs = existing_matrix.runs
    max_run_id = max(r.run_id for r in existing_runs)
    max_block_id = max(r.block_id for r in existing_runs)
    factor_names = existing_matrix.factor_names
    new_runs = list(existing_runs)
    factor_map = {f.name: f for f in cfg.factors}
    centre = {fname: _centre_setting(factor_map[fname]) for fname in factor_names}
    warnings: list[str] = []
    notes: list[str] = []
    from .mixture import is_mixture_operation
    mixture = is_mixture_operation(cfg.operation)
    if mixture:
        if augment_type == "fold_over":
            raise ValueError(
                "fold_over is not defined for a mixture design: mirroring a blend's "
                "components does not give a blend (they would no longer add to "
                "100%). Use center_points, star_points (axial check blends) or "
                "d_optimal")
        q = len(cfg.factors)
        centre = _mixture_settings(cfg, [1.0 / q] * q)

    def add_run(vals: dict[str, str]) -> None:
        nonlocal max_run_id
        max_run_id += 1
        new_runs.append(ExperimentRun(
            run_id=max_run_id, block_id=max_block_id + 1, factor_values=vals,
        ))

    if augment_type == "fold_over":
        # Mirror each run: swap high/low levels for 2-level factors
        two_level = {f.name: f for f in cfg.factors if len(f.levels) == 2}

        for run in existing_runs:
            new_vals = {}
            for fname in factor_names:
                if fname in two_level:
                    new_vals[fname] = _fold_level(two_level[fname], run.factor_values[fname])
                else:
                    new_vals[fname] = run.factor_values[fname]
            add_run(new_vals)

    elif augment_type == "star_points" and mixture:
        for shares in _mixture_axial_blends(len(cfg.factors)):
            add_run(_mixture_settings(cfg, shares))
        notes.append("mixture design: the star points are the axial check blends, "
                     "halfway from the centroid to each vertex (--alpha and "
                     "--out-of-range do not apply)")
        for _ in range(n_center):
            add_run(dict(centre))

    elif augment_type == "star_points":
        # Axial (star) points at coded ±alpha on the scale the fit codes
        # each factor over: its whole range, lowest level to highest
        # (rsm._factor_range). Only numeric continuous/ordinal factors are
        # starred, and alpha counts only them.
        from .rsm import _decode_factor_value, _factor_range
        starred = _star_factors(cfg)
        if not starred:
            raise ValueError(
                "star_points needs at least one continuous or ordinal factor "
                "with numeric levels")
        a = star_alpha(alpha, len(starred))
        starred_names = {f.name for f in starred}
        for fname in factor_names:
            if fname not in starred_names:
                notes.append(f"{fname} is not starred: held at {centre[fname]}")
        refused: list[str] = []
        for factor in starred:
            bound = _allowed_minimum(factor)
            for sign in (-1, 1):
                # A star point may lie outside [low, high]: rounded for a
                # whole-number factor, and checked against the values the
                # factor can take rather than against its levels.
                text = format_level(
                    factor, _decode_factor_value(sign * a, factor), clamp=False)
                if bound is not None:
                    least, inclusive, why = bound
                    value = float(text)
                    if value < least or (value == least and not inclusive):
                        if out_of_range == "refuse":
                            refused.append(f"{factor.name} = {text} (must be {why})")
                            continue
                        if out_of_range == "allow":
                            warnings.append(
                                f"star point {factor.name} = {text} is outside the "
                                f"values its levels suggest it can take (must be "
                                f"{why}); written as it is (--out-of-range allow)")
                        else:
                            clamped = format_level(factor, _factor_range(factor)[0])
                            warnings.append(
                                f"star point {factor.name} = {text} is outside the "
                                f"values it can take (must be {why}); clamped to "
                                f"{clamped}, its lowest level")
                            text = clamped
                vals = dict(centre)
                vals[factor.name] = text
                add_run(vals)
        if refused:
            raise ValueError(
                f"star points at alpha = {a:.4g} fall outside the values their "
                f"factors can take: {'; '.join(refused)}. Use --alpha face, a "
                "smaller --alpha, or --out-of-range clamp or allow")
        for _ in range(n_center):
            add_run(dict(centre))

    elif augment_type == "center_points":
        if n_center == 0:
            raise ValueError("center_points needs at least one centre run")
        for _ in range(n_center):
            add_run(dict(centre))
    elif augment_type == "d_optimal":
        # Append N D-optimal runs that maximise det(X'X) for the *pooled*
        # design (existing rows treated as fixed, new rows chosen by
        # coordinate exchange from a candidate set of corner+midpoint
        # combinations). Defaults to max(4, k + 1) new runs for k factors;
        # override via cfg.lhs_samples (a "how many augmentation runs?" knob).
        n_new = cfg.lhs_samples if cfg.lhs_samples > 0 else max(4, len(cfg.factors) + 1)
        new_runs = _d_optimal_augment(existing_runs, cfg, n_new, max_run_id, max_block_id,
                                      seed=seed, mixture=mixture)

    else:
        raise ValueError(
            f"Unknown augment_type: {augment_type}. Choose from: "
            "fold_over, star_points, center_points, d_optimal"
        )

    # The fold-over, star and centre runs are fixed points with no
    # replacement to draw: a new run that breaks a constraint is dropped
    # and reported. (d_optimal chose only feasible candidates above.)
    added = new_runs[len(existing_runs):]
    n_infeasible = 0
    if cfg.constraints:
        from .constraints import filter_runs
        kept, dropped = filter_runs(added, list(cfg.constraints), cfg.fixed_factors)
        n_infeasible = len(dropped)
        if dropped:
            print(
                f"Constraints removed {len(dropped)}/{len(added)} new {augment_type} "
                f"run(s) — {len(kept)} added.",
                file=sys.stderr,
            )
        added = kept

    # Randomise the run order of the new block, as generate_design does for
    # each block of a design, and renumber its runs after the existing ones.
    random.Random(seed).shuffle(added)
    first_id = max(r.run_id for r in existing_runs) + 1
    for offset, run in enumerate(added):
        run.run_id = first_id + offset
    new_runs = list(existing_runs) + added

    if (not mixture and augment_type in ("star_points", "center_points")
            and _block_confounded_with_curvature(
                new_runs, factor_names, cfg.factors)):
        warnings.append(
            f"block {max_block_id + 1} is confounded with curvature: a quadratic "
            "fit cannot tell the new block's shift from the squared terms, so "
            "neither can be estimated. Centre points in the earlier block(s) "
            "separate them (doe generate --replicate-center N)")

    return DesignMatrix(
        runs=new_runs,
        factor_names=factor_names,
        operation=f"{existing_matrix.operation}+{augment_type}",
        metadata={
            "n_factors": len(factor_names),
            "n_base_runs": len(existing_runs),
            "n_augmented_runs": len(new_runs) - len(existing_runs),
            "n_infeasible_dropped": n_infeasible,
            # Blocks are numbered from 1 and the new runs form one more.
            "n_blocks": max(r.block_id for r in new_runs),
            "n_total_runs": len(new_runs),
            "augment_type": augment_type,
            "warnings": warnings,
            "notes": notes,
            "seed": seed,
        },
    )


def _sweep_levels(factor: Factor, points: np.ndarray) -> list[str]:
    """Write a sweep's points for *factor*, dropping a whole-number repeat."""
    levels = [format_level(factor, float(v)) for v in points]
    if is_whole_number(factor):
        levels = list(dict.fromkeys(levels))
    return levels


def _linear_sweep(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a full factorial design using linearly-spaced levels.

    Factors with exactly 2 numeric levels are expanded:
      - dtype="int": every integer between low and high inclusive.
      - otherwise: *sweep_points* evenly-spaced points. A factor taken as
        whole-number without ``dtype="int"`` (``levels.is_whole_number``)
        has each point rounded, and a point that rounds onto another is
        dropped.

    Factors with >2 levels or non-numeric levels are kept as-is and
    crossed with the expanded factors (full factorial).
    """
    import numpy as np

    n_points = cfg.sweep_points if cfg.sweep_points > 0 else (
        cfg.lhs_samples if cfg.lhs_samples > 0 else 8
    )

    expanded_levels = []
    for factor in cfg.factors:
        if not _can_sweep(factor):
            expanded_levels.append(list(factor.levels))
            continue
        low = float(factor.levels[0])
        high = float(factor.levels[1])
        if (factor.dtype or "").strip().lower() == "int":
            int_low = int(round(low))
            int_high = int(round(high))
            expanded_levels.append([str(v) for v in range(int_low, int_high + 1)])
        else:
            pts = np.linspace(low, high, n_points)
            expanded_levels.append(_sweep_levels(factor, pts))

    factor_names = [f.name for f in cfg.factors]
    runs = []
    for i, combo in enumerate(itertools.product(*expanded_levels)):
        factor_values = dict(zip(factor_names, combo))
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _log_sweep(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a full factorial design using logarithmically-spaced levels.

    Factors with exactly 2 numeric levels are expanded to *n* log-spaced
    points; a whole-number factor's points are rounded, and a point that
    rounds onto another is dropped.  Factors with >2 levels or non-numeric
    levels are kept as-is and crossed with the expanded factors (full
    factorial).
    """
    import numpy as np

    n_points = cfg.sweep_points if cfg.sweep_points > 0 else (
        cfg.lhs_samples if cfg.lhs_samples > 0 else 8
    )

    expanded_levels = []
    for factor in cfg.factors:
        if not _can_sweep(factor):
            expanded_levels.append(list(factor.levels))
            continue
        low = float(factor.levels[0])
        high = float(factor.levels[1])
        log_levels = np.logspace(np.log10(low), np.log10(high), n_points)
        if is_whole_number(factor):
            int_levels = sorted(set(int(format_level(factor, v)) for v in log_levels))
            expanded_levels.append([str(v) for v in int_levels])
        else:
            expanded_levels.append([f"{v:.6g}" for v in log_levels])

    factor_names = [f.name for f in cfg.factors]
    runs = []
    for i, combo in enumerate(itertools.product(*expanded_levels)):
        factor_values = dict(zip(factor_names, combo))
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _mixture_level(factor: Factor, proportion: float) -> str:
    """A mixture component's setting at *proportion*: ``levels[0] + p *
    (levels[1] - levels[0])`` when its first two levels are numbers
    (``mixture.component_span``), else the proportion itself.

    The one place a proportion becomes a setting: the designs
    (``_mixture_simplex_*``, the centre point) and ``augment``/``next-batch``
    (``_mixture_settings``) all write their blends with it."""
    if len(factor.levels) >= 2:
        try:
            low = float(factor.levels[0])
            high = float(factor.levels[1])
            return f"{low + proportion * (high - low):.6g}"
        except ValueError:
            pass
    return f"{proportion:.4f}"


def _mixture_simplex_lattice(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a simplex-lattice design for mixture experiments.

    For q components with degree m, generates all points where each
    component takes values 0, 1/m, 2/m, ..., 1 subject to sum = 1.
    Uses degree 2 (quadratic) by default.

    Values are never rounded to whole numbers, here or in the simplex
    centroid: they are proportions, and rounding one would break the sum.
    """
    from itertools import combinations_with_replacement

    q = len(cfg.factors)
    m = 2  # quadratic lattice

    # Generate all compositions of m into q parts
    points = []
    for combo in combinations_with_replacement(range(q), m):
        point = [0.0] * q
        for idx in combo:
            point[idx] += 1.0 / m
        # Check for duplicates
        if point not in points:
            points.append(point)

    factor_names = [f.name for f in cfg.factors]
    runs = []
    for i, point in enumerate(points):
        factor_values = {}
        for j, proportion in enumerate(point):
            factor_values[factor_names[j]] = _mixture_level(cfg.factors[j], proportion)
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def _mixture_simplex_centroid(cfg: DOEConfig) -> list[ExperimentRun]:
    """Generate a simplex-centroid design for mixture experiments.

    Includes: vertices, edge midpoints, face centroids, and overall centroid.
    For q components: q vertices + q*(q-1)/2 edge midpoints + ... + 1 centroid.
    """
    from itertools import combinations

    q = len(cfg.factors)
    points = []

    # Vertices: one component = 1, others = 0
    for i in range(q):
        point = [0.0] * q
        point[i] = 1.0
        points.append(point)

    # Edge midpoints: two components = 0.5 each
    for combo_2 in combinations(range(q), 2):
        point = [0.0] * q
        for idx in combo_2:
            point[idx] = 0.5
        points.append(point)

    # Face centroids: three components = 1/3 each (if q >= 3)
    if q >= 3:
        for combo_3 in combinations(range(q), 3):
            point = [0.0] * q
            for idx in combo_3:
                point[idx] = 1.0 / 3.0
            points.append(point)

    # Higher-order centroids up to overall centroid
    for r in range(4, q + 1):
        for combo_r in combinations(range(q), r):
            point = [0.0] * q
            for idx in combo_r:
                point[idx] = 1.0 / r
            points.append(point)

    factor_names = [f.name for f in cfg.factors]
    runs = []
    for i, point in enumerate(points):
        factor_values = {}
        for j, proportion in enumerate(point):
            factor_values[factor_names[j]] = _mixture_level(cfg.factors[j], proportion)
        runs.append(ExperimentRun(run_id=i + 1, block_id=1, factor_values=factor_values))
    return runs


def evaluate_design(matrix: DesignMatrix, cfg: DOEConfig) -> dict[str, float]:
    """Compute design evaluation metrics: D-efficiency, A-efficiency, G-efficiency.

    Returns dict with metric names and values.
    """
    import numpy as np
    from .mixture import is_mixture_operation
    from .rsm import _build_design_matrix

    if is_mixture_operation(matrix.operation):
        return _evaluate_mixture_design(matrix, cfg)
    X, col_names = _build_design_matrix(matrix.runs, matrix.factor_names, cfg.factors, model_type="linear")
    n = X.shape[0]  # number of runs
    p = X.shape[1]  # number of parameters

    metrics = {}
    try:
        XtX = X.T @ X
        det_XtX = np.linalg.det(XtX)

        # D-efficiency: (|X'X|^(1/p) / n) * 100
        if det_XtX > 0:
            metrics["d_efficiency"] = float((det_XtX ** (1.0 / p)) / n * 100)
        else:
            metrics["d_efficiency"] = 0.0

        # A-efficiency: p / (n * trace((X'X)^-1)) * 100, a percentage like
        # the other two (100 for an orthogonal two-level design). Without
        # the n it grew with the run count (DOE-032).
        try:
            XtX_inv = np.linalg.inv(XtX)
            trace_inv = np.trace(XtX_inv)
            metrics["a_efficiency"] = (float(p / (n * trace_inv) * 100)
                                       if trace_inv > 0 else 0.0)
        except np.linalg.LinAlgError:
            metrics["a_efficiency"] = 0.0

        # G-efficiency: p / (n * max(h_ii)) * 100. With fewer independent
        # runs than parameters the leverages no longer add up to p and the
        # ratio can pass 100% (300% for one run of a three-parameter
        # model), so a rank-deficient design scores 0, as D and A do
        # (DOE-034 F38).
        try:
            if np.linalg.matrix_rank(X) < p:
                raise np.linalg.LinAlgError("rank-deficient design")
            XtX_inv = np.linalg.pinv(XtX)
            H = X @ XtX_inv @ X.T
            max_leverage = float(np.max(np.diag(H)))
            metrics["g_efficiency"] = float(p / (n * max_leverage) * 100) if max_leverage > 0 else 0.0
        except Exception:
            metrics["g_efficiency"] = 0.0

    except Exception:
        metrics["d_efficiency"] = 0.0
        metrics["a_efficiency"] = 0.0
        metrics["g_efficiency"] = 0.0

    return metrics


def _evaluate_mixture_design(matrix: DesignMatrix, cfg: DOEConfig) -> dict[str, float]:
    """D- and G-efficiency of a mixture design for the Scheffé model.

    The components add to 1, so the intercept-plus-linear model the other
    designs are scored on is singular here (DOE-034 F12). The design is
    scored instead on the Scheffé form ``doe analyze`` fits for it
    (``mixture.scheffe_form``), in proportions. D-efficiency is relative to
    the D-optimal design for that form on the simplex, |M|^(1/p) /
    |M*|^(1/p) with M = X'X/n: the vertices for the linear form and the
    {q, 2} simplex lattice for the quadratic one (Kiefer 1961; Cornell,
    *Experiments with Mixtures*, ch. 2), so the lattice scores 100%.
    G-efficiency is p / (n max h_ii) as for any design. A-efficiency is
    left out (no ``a_efficiency`` key): the A-optimal quadratic design has
    unequal weights, so there is no simple reference to score it against.
    The returned ``scheffe_terms`` is p, the number of terms.
    """
    import numpy as np
    from itertools import combinations_with_replacement
    from .mixture import scheffe_form, scheffe_row

    q = len(cfg.factors)
    props = []
    for run in matrix.runs:
        row = []
        for f in cfg.factors:
            value = float(run.factor_values[f.name])
            try:
                low, high = float(f.levels[0]), float(f.levels[1])
                row.append((value - low) / (high - low))
            except (ValueError, IndexError, ZeroDivisionError):
                row.append(value)
        props.append(row)
    form = scheffe_form(q, len(props))
    X = np.array([scheffe_row(x, form) for x in props])
    if form == "linear":
        reference = [list(e) for e in np.eye(q)]
    else:
        reference = []
        for combo in combinations_with_replacement(range(q), 2):
            point = [0.0] * q
            for idx in combo:
                point[idx] += 0.5
            reference.append(point)
    R = np.array([scheffe_row(x, form) for x in reference])
    n, p = X.shape
    metrics: dict[str, float] = {"scheffe_terms": float(p)}
    if np.linalg.matrix_rank(X) < p:
        metrics["d_efficiency"] = 0.0
        metrics["g_efficiency"] = 0.0
        return metrics
    M = X.T @ X / n
    M_ref = R.T @ R / len(R)
    ratio = np.linalg.det(M) / np.linalg.det(M_ref)
    metrics["d_efficiency"] = float(ratio ** (1.0 / p) * 100)
    leverage = np.diag(X @ np.linalg.inv(X.T @ X) @ X.T)
    metrics["g_efficiency"] = float(p / (n * leverage.max()) * 100)
    return metrics


def _randomize_within_whole_plots(
    runs: list[ExperimentRun],
    seed: int | None = None,
) -> list[ExperimentRun]:
    """Randomise a split-plot design at both levels.

    Within each block (blocks stay in order, as in a blocked design) the
    order of the whole plots is shuffled, then the order of the runs
    inside each whole plot. The runs of one whole plot stay together, so
    the hard-to-change factor is set once per whole plot. Runs outside any
    whole plot (``whole_plot_id`` 0, such as centre points) form one group
    of their own in their block."""
    rng = random.Random(seed)
    blocks: dict[int, dict[int, list[ExperimentRun]]] = {}
    for run in runs:
        blocks.setdefault(run.block_id, {}).setdefault(run.whole_plot_id, []).append(run)

    result: list[ExperimentRun] = []
    run_id = 1
    for block_id in sorted(blocks):
        plots = list(blocks[block_id].values())
        rng.shuffle(plots)
        for plot_runs in plots:
            rng.shuffle(plot_runs)
            for r in plot_runs:
                r.run_id = run_id
                run_id += 1
            result.extend(plot_runs)
    return result


def _randomize_run_order(runs: list[ExperimentRun], seed: int | None = None) -> list[ExperimentRun]:
    rng = random.Random(seed)
    blocks: dict[int, list[ExperimentRun]] = {}
    for run in runs:
        blocks.setdefault(run.block_id, []).append(run)

    result = []
    run_id = 1
    for block_id in sorted(blocks.keys()):
        block_runs = blocks[block_id]
        rng.shuffle(block_runs)
        for run in block_runs:
            run.run_id = run_id
            run_id += 1
        result.extend(block_runs)
    return result
