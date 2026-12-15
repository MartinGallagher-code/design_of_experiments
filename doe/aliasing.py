# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Alias / confounding structure for two-level screening designs.

For a two-level design (every factor at -1/+1), each main effect column and
every two-factor interaction column is computed in coded space, then the
absolute Pearson correlation between every pair is examined. A correlation
of 1.0 is full aliasing; 0 is orthogonality; values in between mark partial
aliasing (typical in Plackett-Burman designs).

The same routine handles both fractional factorial (full aliases) and
Plackett-Burman designs (full aliases at 8 and 16 runs, which are regular
fractions; partial at 12 and 20).
"""

from __future__ import annotations

import string
from itertools import combinations
from typing import Any

import numpy as np

from .models import AliasEntry, AliasStructure, DesignMatrix


def fracfact_alias_map(design: np.ndarray, names: list[str] | None = None) -> Any:
    """``pyDOE3.fracfact_aliasing``'s result, computed in a fraction of the time.

    Returns the same ``(alias_map, alias_vector)``: every factor combination
    grouped with those whose contrast column is identical, written
    ``a = bcd = ...``. pyDOE3 multiplies the design's columns out for each of
    the 2^n combinations (about 5 s at 15 factors); a ±1 column is a bit
    pattern here, so a contrast is one XOR of its prefix's pattern. Like
    pyDOE3 it refuses more than 20 factors, and hands any design that is not
    all ±1 to pyDOE3.

    With *names* (one per column) the map is written with them instead of
    letters, an interaction as ``temp*press``, and the defining relation
    (the words whose contrast is constant) as ``I = temp*press*cat*dur``
    rather than a bare word that reads like a group with one member.
    """
    import pyDOE3

    n_factors = design.shape[1]
    if n_factors > 20:
        raise ValueError("Design too big, use 20 factors or less")
    if not np.all(np.abs(design) == 1):
        return pyDOE3.fracfact_aliasing(design)

    cols = [int.from_bytes(np.packbits(design[:, j] < 0).tobytes(), "big")
            for j in range(n_factors)]
    # Combinations come in pyDOE3's order (by size, then lexicographic), so
    # each group's list is already sorted the way pyDOE3 sorts it.
    groups: dict[int, list[tuple[int, ...]]] = {}
    prev: dict[tuple[int, ...], int] = {(): 0}
    for size in range(1, n_factors + 1):
        cur: dict[tuple[int, ...], int] = {}
        for combo in combinations(range(n_factors), size):
            key = prev[combo[:-1]] ^ cols[combo[-1]]
            cur[combo] = key
            groups.setdefault(key, []).append(combo)
        prev = cur
    aliases = sorted(groups.values(), key=lambda g: ([len(a) for a in g], g))

    if names is None:
        letters = string.ascii_lowercase
        readable = [" = ".join("".join(letters[f] for f in a) for a in g) for g in aliases]
    else:
        defining = groups.get(0)
        readable = [("I = " if g is defining else "")
                    + " = ".join("*".join(names[f] for f in a) for a in g)
                    for g in aliases]
    # Count aliased pairs by interaction order: pyDOE3 adds 1 at
    # [size_i - 1, size_j - 1] for every pair i < j within a group.
    alias_matrix = np.zeros((n_factors, n_factors))
    for g in (g for g in aliases if len(g) > 1):
        counts = np.bincount([len(a) for a in g], minlength=n_factors + 1)[1:]
        pairs = np.outer(counts, counts)
        alias_matrix += np.triu(pairs, 1) + np.diag(counts * (counts - 1) // 2)
    return readable, alias_matrix[pyDOE3.alias_vector_indices(n_factors)]


def compute_alias_structure(
    matrix: DesignMatrix,
    factor_names: list[str] | None = None,
    threshold: float = 0.05,
    full_alias_tol: float = 1e-6,
) -> AliasStructure | None:
    """Compute the alias structure of a two-level design.

    Parameters
    ----------
    matrix
        The design matrix.
    factor_names
        Optional override for the factor names. Defaults to ``matrix.factor_names``.
    threshold
        Absolute correlation magnitude below which an alias is suppressed.
        0.05 keeps the report compact while still surfacing meaningful
        partial aliases.
    full_alias_tol
        Absolute correlation distance from 1.0 within which two columns are
        treated as fully aliased (i.e., perfectly confounded).

    Returns ``None`` if the design isn't a two-level screening design or has
    fewer than two factors (so there are no two-factor interactions).
    """
    if matrix.operation not in ("fractional_factorial", "plackett_burman"):
        return None
    names = list(factor_names or matrix.factor_names)
    n_factors = len(names)
    if n_factors < 2 or not matrix.runs:
        return None

    # Build the coded ±1 design matrix from the runs. We require a two-level
    # design; if any factor doesn't have exactly two distinct levels, bail.
    levels_per_factor: list[list[str]] = []
    for f in names:
        vals: list[str] = []
        seen: set[str] = set()
        for run in matrix.runs:
            v = run.factor_values.get(f)
            if v is not None and v not in seen:
                seen.add(v)
                vals.append(v)
        if len(vals) != 2:
            return None
        levels_per_factor.append(sorted(vals))  # deterministic low/high

    n_runs = len(matrix.runs)
    Z = np.zeros((n_runs, n_factors))
    for i, run in enumerate(matrix.runs):
        for j, f in enumerate(names):
            v = run.factor_values[f]
            low, _high = levels_per_factor[j]
            Z[i, j] = -1.0 if v == low else 1.0

    # Build column labels and values: main effects + 2-factor interactions
    me_labels = list(names)
    twofi_pairs: list[tuple[int, int]] = list(combinations(range(n_factors), 2))
    twofi_labels = [f"{names[a]}*{names[b]}" for a, b in twofi_pairs]

    me_cols = Z
    twofi_cols = np.column_stack([Z[:, a] * Z[:, b] for a, b in twofi_pairs])
    cols = np.column_stack([me_cols, twofi_cols])
    labels = me_labels + twofi_labels

    # Pearson-like correlation in coded space. Each column has zero mean and
    # unit norm sqrt(n) when the design is balanced; computing dot/||a||/||b||
    # generalises to PB centre points / unbalanced cases too.
    norms = np.linalg.norm(cols, axis=0)
    safe = norms > 0
    if not np.all(safe):
        # A column with zero variance can't participate in correlation
        # computation. Drop it and remember why.
        keep = np.where(safe)[0]
        cols = cols[:, keep]
        labels = [labels[i] for i in keep]
        norms = norms[keep]
    R = (cols.T @ cols) / np.outer(norms, norms)
    np.fill_diagonal(R, 0.0)
    R_abs = np.abs(R)

    # Pull out alias entries. We iterate main effects first, then two-factor
    # interactions, listing only effects with absolute correlation above the
    # reporting threshold.
    n_me = len(me_labels)

    def _entries(start: int, end: int) -> list[AliasEntry]:
        out: list[AliasEntry] = []
        for i in range(start, end):
            partners: list[tuple[str, float]] = []
            for j in range(len(labels)):
                if i == j:
                    continue
                r = float(R_abs[i, j])
                if r >= threshold:
                    partners.append((labels[j], r))
            partners.sort(key=lambda t: -t[1])
            out.append(AliasEntry(effect=labels[i], aliased_with=partners))
        return out

    main_entries = _entries(0, n_me)
    twofi_entries = _entries(n_me, len(labels))

    # Determine resolution for FF: based on highest-order word that's fully
    # aliased with the intercept (constant column). pyDOE3 already encodes
    # this in the design construction, so a quick stand-in: use the lowest
    # order alias seen.
    resolution: int | None = None
    notes: list[str] = []
    # A regular fraction's effect columns are either identical (up to sign)
    # or orthogonal. A correlation strictly between 0 and 1 means the runs
    # are not a regular fraction (constraints removed some of them, say),
    # and then no single resolution describes them (DOE-034 F10).
    partial = R_abs[(R_abs > full_alias_tol) & (R_abs < 1.0 - full_alias_tol)]
    full_me_me = any(
        (1.0 - r) < full_alias_tol
        for entry in main_entries
        for partner, r in entry.aliased_with
        if "*" not in partner
    )
    if matrix.operation == "fractional_factorial" and partial.size:
        model = np.column_stack([np.ones(n_runs), me_cols, twofi_cols])
        rank = int(np.linalg.matrix_rank(model))
        notes.append(
            f"Not a regular fraction (were runs removed by constraints?): "
            f"effects are partially aliased, with |r| up to "
            f"{float(partial.max()):.2f}, so no single resolution applies. "
            f"See the correlations listed for each effect."
        )
        if rank < model.shape[1]:
            notes.append(
                f"These {n_runs} runs cannot estimate the intercept, "
                f"{n_factors} main effects and {len(twofi_pairs)} two-factor "
                f"interactions together ({model.shape[1]} terms, rank {rank})."
            )
    elif matrix.operation == "fractional_factorial" and full_me_me:
        resolution = 2
        notes.append(
            "Resolution II: some main effects are aliased with each other, "
            "so they cannot be told apart."
        )
    elif matrix.operation == "fractional_factorial":
        full_aliases_me_to_2fi = any(
            (1.0 - r) < full_alias_tol
            for entry in main_entries
            for partner, r in entry.aliased_with
            if "*" in partner
        )
        full_aliases_among_2fi = any(
            (1.0 - r) < full_alias_tol
            for entry in twofi_entries
            for partner, r in entry.aliased_with
            if "*" in partner
        )
        if full_aliases_me_to_2fi:
            resolution = 3
            notes.append(
                "Resolution III: main effects are aliased with two-factor "
                "interactions. A significant 'main effect' could be the "
                "interaction in disguise."
            )
        elif full_aliases_among_2fi:
            resolution = 4
            notes.append(
                "Resolution IV: main effects are clean of two-factor "
                "interactions, but 2FIs are aliased in pairs."
            )
        else:
            # No full alias of length 3 or 4: the shortest defining word,
            # when there is one, gives the resolution exactly (V, VI, ...).
            word = shortest_word_length(Z, start=5)
            resolution = 5 if word is None else word
            notes.append(
                f"Resolution {roman_numeral(resolution)}"
                f"{' or higher' if word is None else ''}: main effects and 2FIs are all "
                "estimable independently."
            )
    else:
        # 8- and 16-run Plackett-Burman designs are regular 2^(k-p)
        # fractions, so their main effects are fully aliased with 2FIs;
        # 12- and 20-run designs only correlate them partially, and the
        # 24-run design does both.
        me_2fi = [
            r for entry in main_entries
            for partner, r in entry.aliased_with if "*" in partner
        ]
        full = any((1.0 - r) < full_alias_tol for r in me_2fi)
        partial = any((1.0 - r) >= full_alias_tol for r in me_2fi)
        if not me_2fi:
            notes.append(
                "Plackett-Burman: main effects are orthogonal to each other "
                "and clear of two-factor interactions."
            )
        else:
            if full and partial:
                how = ("fully aliased with some two-factor interactions and "
                       "partially correlated with others")
            elif full:
                how = ("fully aliased with two-factor interactions (8- and "
                       "16-run designs are regular fractions, aliased like a "
                       "Resolution III fractional factorial)")
            else:
                how = "partially correlated with two-factor interactions"
            notes.append(
                f"Plackett-Burman: main effects are orthogonal to each other "
                f"but {how}. Treat large main effects with caution unless you "
                f"can confirm with a follow-up resolution-V design."
            )

    return AliasStructure(
        design_type=matrix.operation,
        resolution=resolution,
        notes=notes,
        main_effects=main_entries,
        two_factor_interactions=twofi_entries,
    )


def shortest_word_length(coded: np.ndarray, start: int = 1) -> int | None:
    """Length of the shortest defining word of a two-level design.

    A defining word is a set of columns whose elementwise product is constant
    (all +1 or all -1): those effects are confounded with the mean, and the
    length of the shortest such word is the design's resolution. *coded* holds
    the design in ±1 coding, one column per factor. Words shorter than
    *start* are not looked for. Returns ``None`` when no word of length
    *start* or more exists, as in a full factorial.

    The words are a vector space over GF(2): a set of columns is a word
    when the XOR of their bit patterns is 0 or all ones, which is linear in
    the set. Gaussian elimination finds a basis of that space, of dimension
    d (the number of generators of a regular fraction). With d = 0 there is
    no word at all, so a full factorial is answered at once rather than by
    trying all 2^k sets of its k columns; with d up to ``_WORD_SPACE_LIMIT``
    the 2^d words are listed and the shortest kept. Only a larger space
    (many generators, so few runs for the factors, where a short word turns
    up quickly) is searched set by set, shortest first.
    """
    n_runs, n_cols = coded.shape
    # A ±1 column is a bit pattern (bit set where the entry is -1); the
    # product of columns is then the XOR of their patterns, and a product is
    # constant when that XOR is all zeros or all ones.
    patterns = [int("".join("1" if v < 0 else "0" for v in coded[:, j]), 2)
                for j in range(n_cols)]
    all_ones = (1 << n_runs) - 1
    words = _word_basis(patterns, all_ones)
    if not words:
        return None
    if len(words) <= _WORD_SPACE_LIMIT:
        shortest: int | None = None
        word = 0
        for i in range(1, 1 << len(words)):
            # Gray code: each word differs from the last by one basis word.
            word ^= words[(i & -i).bit_length() - 1]
            length = bin(word).count("1")
            if length >= start and (shortest is None or length < shortest):
                shortest = length
        return shortest
    for size in range(max(1, start), n_cols + 1):
        for combo in combinations(patterns, size):
            product = 0
            for p in combo:
                product ^= p
            if product in (0, all_ones):
                return size
    return None


# The largest word space (2^d words) shortest_word_length lists in full.
_WORD_SPACE_LIMIT = 16


def _word_basis(patterns: list[int], all_ones: int) -> list[int]:
    """A basis of the defining words of columns with bit *patterns*, each
    word a bit mask of the columns in it (bit j for column j).

    Gaussian elimination over GF(2), with the all-ones pattern in the basis
    from the start (and in no word's mask), so a set whose XOR is all ones
    counts as a word as well as one whose XOR is 0. Each column that reduces
    to nothing gives a word: itself and the earlier columns it reduced by.
    """
    basis: dict[int, tuple[int, int]] = {all_ones.bit_length(): (all_ones, 0)}
    words = []
    for j, pattern in enumerate(patterns):
        vector, mask = pattern, 1 << j
        while vector:
            top = vector.bit_length()
            if top not in basis:
                basis[top] = (vector, mask)
                break
            pivot, pivot_mask = basis[top]
            vector ^= pivot
            mask ^= pivot_mask
        else:
            words.append(mask)
    return words


def roman_numeral(n: int) -> str:
    """*n* (1 to 3999) in Roman numerals, as resolutions are written: 4 -> 'IV'."""
    numerals = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"),
                (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"),
                (5, "V"), (4, "IV"), (1, "I")]
    out = ""
    for value, letters in numerals:
        while n >= value:
            out += letters
            n -= value
    return out
