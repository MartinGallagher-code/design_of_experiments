# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-032: assertions that kill mutmut's surviving mutants in ``doe/aliasing.py``.

Designs are written out by hand from their generators (C = AB, D = ABC,
...), so each resolution and defining-word length is known before the code
runs.  docs/validation.md lists the mutants left as equivalent.
"""

from itertools import product

import numpy as np
import pytest
from pyDOE3 import pbdesign

from doe.aliasing import (
    compute_alias_structure, fracfact_alias_map, roman_numeral, shortest_word_length,
)
from doe.models import DesignMatrix, ExperimentRun


def _full(k):
    """The 2^k full factorial in ±1 coding, standard order."""
    return np.array(list(product([-1, 1], repeat=k)), dtype=float)


def _fraction(k, generators):
    """A 2^(k-p) fraction: base factors, then one column per generator.

    A generator is a tuple of base column indices, negated by a leading '-'.
    """
    base = _full(k)
    cols = [base[:, j] for j in range(k)]
    for gen in generators:
        sign = -1.0 if gen[0] == "-" else 1.0
        idx = gen[1:] if gen[0] == "-" else gen
        cols.append(sign * np.prod(base[:, list(idx)], axis=1))
    return np.column_stack(cols)


def _matrix(design, operation="fractional_factorial"):
    names = [chr(65 + j) for j in range(design.shape[1])]
    runs = [ExperimentRun(i + 1, 1, {n: str(int(v)) for n, v in zip(names, row)})
            for i, row in enumerate(design)]
    return DesignMatrix(runs=runs, factor_names=names, operation=operation)


_PB_CAUTION = ("Treat large main effects with caution unless you can confirm "
               "with a follow-up resolution-V design.")


class TestFracfactAliasMap:
    def test_twenty_factors_is_the_limit(self):
        """20 factors are mapped, 21 refused (kills `> 20` -> `>= 20` / `> 21`)."""
        design20 = np.ones((4, 20))
        design20[:2, :] = -1.0
        readable, _ = fracfact_alias_map(design20)
        # Every column is the same: each odd-sized set is aliased with 'a'.
        assert readable[0].startswith("a = b = c")
        with pytest.raises(ValueError, match=r"^Design too big, use 20 factors or less$"):
            fracfact_alias_map(np.ones((4, 21)))


class TestComputeAliasStructure:
    def test_resolution_three_note(self):
        """2^(3-1), C = AB: resolution III and its warning, word for word."""
        s = compute_alias_structure(_matrix(_fraction(2, [(0, 1)])))
        assert s.resolution == 3
        assert s.notes == [
            "Resolution III: main effects are aliased with two-factor interactions. "
            "A significant 'main effect' could be the interaction in disguise."]

    def test_resolution_four_note(self):
        """2^(4-1), D = ABC: resolution IV."""
        s = compute_alias_structure(_matrix(_fraction(3, [(0, 1, 2)])))
        assert s.resolution == 4
        assert s.notes == [
            "Resolution IV: main effects are clean of two-factor interactions, "
            "but 2FIs are aliased in pairs."]

    def test_resolution_six_is_found_exactly(self):
        """2^(6-1), F = ABCDE: the word ABCDEF has length 6."""
        s = compute_alias_structure(_matrix(_fraction(5, [(0, 1, 2, 3, 4)])))
        assert s.resolution == 6
        assert s.notes == [
            "Resolution VI: main effects and 2FIs are all estimable independently."]

    def test_two_factor_interaction_entries_are_only_the_interactions(self):
        """Kills `range(start, end)` -> `range(end)` for the 2FI list."""
        s = compute_alias_structure(_matrix(_fraction(2, [(0, 1)])))
        assert [e.effect for e in s.two_factor_interactions] == ["A*B", "A*C", "B*C"]
        assert [e.effect for e in s.main_effects] == ["A", "B", "C"]
        # C = AB, so A*B is aliased with C (and A*C with B, B*C with A).
        assert s.two_factor_interactions[0].aliased_with == [("C", 1.0)]

    def test_partial_alias_at_exactly_the_threshold_is_kept(self):
        """PB12 correlations are exactly 1/3; threshold 1/3 keeps them (kills `>`)."""
        s = compute_alias_structure(_matrix(pbdesign(11), "plackett_burman"),
                                    threshold=1 / 3)
        # A main effect is correlated 1/3 with every 2FI not containing it:
        # C(10, 2) = 45 of them.
        assert len(s.main_effects[0].aliased_with) == 45
        assert all(r == pytest.approx(1 / 3) for _, r in s.main_effects[0].aliased_with)

    def test_partners_are_listed_strongest_first(self):
        """24-run PB: full aliases (1.0) before partial ones (1/3)."""
        s = compute_alias_structure(_matrix(pbdesign(20), "plackett_burman"))
        rs = [r for _, r in s.main_effects[0].aliased_with]
        assert rs[0] == pytest.approx(1.0)
        assert rs[-1] == pytest.approx(1 / 3)
        assert rs == sorted(rs, reverse=True)

    @pytest.mark.parametrize("k, how", [
        (5, "but fully aliased with two-factor interactions (8- and 16-run designs "
            "are regular fractions, aliased like a Resolution III fractional "
            "factorial). "),
        (11, "but partially correlated with two-factor interactions. "),
        (20, "but fully aliased with some two-factor interactions and partially "
             "correlated with others. "),
    ])
    def test_plackett_burman_notes(self, k, how):
        """8-run: full; 12-run: partial (1/3); 24-run: both."""
        s = compute_alias_structure(_matrix(pbdesign(k), "plackett_burman"))
        assert s.notes == [
            "Plackett-Burman: main effects are orthogonal to each other " + how + _PB_CAUTION]

    def test_plackett_burman_two_factors_are_clear(self):
        """4-run PB with two factors: A*B is orthogonal to A and B."""
        s = compute_alias_structure(_matrix(pbdesign(2), "plackett_burman"))
        assert s.notes == ["Plackett-Burman: main effects are orthogonal to each other "
                           "and clear of two-factor interactions."]


class TestShortestWordLength:
    def test_default_start_finds_a_constant_column(self):
        """A constant column is a word of length 1 (kills default start = 2)."""
        coded = np.column_stack([_full(2), np.ones(4)])
        assert shortest_word_length(coded) == 1

    def test_negative_generator_is_a_word(self):
        """C = -AB: the product ABC is all -1, still a word of length 3.

        Kills the all-ones pattern off by one bit and the basis seeded with
        a non-empty mask.
        """
        assert shortest_word_length(_fraction(2, [("-", 0, 1)])) == 3

    def test_two_generators(self):
        """2^(5-2), D = AB, E = AC: words ABD, ACE, BCDE; shortest 3, then 4."""
        coded = _fraction(3, [(0, 1), (0, 2)])
        assert shortest_word_length(coded) == 3
        assert shortest_word_length(coded, start=4) == 4

    def _many(self, n_a, n_b):
        """4 runs, *n_a* copies of A and *n_b* of B: more than 16 generators,
        so the set-by-set search runs."""
        a = np.array([-1.0, -1.0, 1.0, 1.0])
        b = np.array([-1.0, 1.0, -1.0, 1.0])
        return np.column_stack([a] * n_a + [b] * n_b)

    def test_set_by_set_search_finds_a_four_word(self):
        """10 A + 9 B, start 3: no odd set is a word, AABB is (length 4).

        Kills the product seeded with 1, replaced by `=` or `&=`, and the
        word test negated or comparing with 1.
        """
        assert shortest_word_length(self._many(10, 9), start=3) == 4

    def test_set_by_set_search_reaches_the_last_but_one_size(self):
        """10 A + 9 B, start 18: drop one B, the rest multiply to 1 (length 18).

        Kills the search stopping at n_cols - 2.
        """
        assert shortest_word_length(self._many(10, 9), start=18) == 18


@pytest.mark.parametrize("n, roman", [
    (3999, "MMMCMXCIX"), (1666, "MDCLXVI"), (444, "CDXLIV"), (500, "D"),
    (100, "C"), (50, "L"), (49, "XLIX"), (6, "VI"),
])
def test_roman_numeral(n, roman):
    """Hand-written numerals covering every symbol and subtractive pair."""
    assert roman_numeral(n) == roman
