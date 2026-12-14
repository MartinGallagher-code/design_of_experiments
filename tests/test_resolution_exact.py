# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Resolutions above V: computed exactly, honoured by min_resolution, and
written in Roman numerals (DOE-027).

A two-level fraction's resolution is the length of the shortest word in its
defining relation. The textbook cases used here (Montgomery, Design and
Analysis of Experiments, table of 2^(k-p) designs):

- 2^(6-1) with F = ABCDE: I = ABCDEF, Resolution VI, 32 runs.
- 2^(7-1) with G = ABCDEF: I = ABCDEFG, Resolution VII, 64 runs.
- 2^(5-1) with E = ABCD: I = ABCDE, Resolution V, 16 runs.
- 2^(4-1) with D = ABC: I = ABCD, Resolution IV, 8 runs.
"""

from itertools import product

import numpy as np

import doe.cli
from doe.aliasing import compute_alias_structure, roman_numeral, shortest_word_length
from doe.design import _design_resolution, generate_design
from doe.models import AliasStructure, DOEConfig, Factor, ResponseVar
from doe.report import _build_alias_structure


def _half_fraction(k):
    """2^(k-1) design: k-1 base columns, the last one their product."""
    base = np.array(list(product([-1.0, 1.0], repeat=k - 1)))
    return np.column_stack([base, base.prod(axis=1)])


def _full_factorial(k):
    return np.array(list(product([-1.0, 1.0], repeat=k)))


def _cfg(n_factors, min_resolution):
    return DOEConfig(
        factors=[Factor(chr(ord("A") + i), ["1", "2"]) for i in range(n_factors)],
        fixed_factors={},
        responses=[ResponseVar(name="y")],
        block_count=1,
        test_script="test.sh",
        operation="fractional_factorial",
        processed_directory="",
        out_directory="",
        min_resolution=min_resolution,
    )


# --- shortest_word_length --------------------------------------------------

def test_shortest_word_half_fractions():
    assert shortest_word_length(_half_fraction(4)) == 4
    assert shortest_word_length(_half_fraction(5)) == 5
    assert shortest_word_length(_half_fraction(6)) == 6
    assert shortest_word_length(_half_fraction(7)) == 7


def test_shortest_word_none_for_full_factorial():
    assert shortest_word_length(_full_factorial(4)) is None


def test_shortest_word_respects_start():
    # The only word of the 2^(4-1) design has four letters.
    assert shortest_word_length(_half_fraction(4), start=5) is None
    assert shortest_word_length(_half_fraction(4), start=4) == 4


# --- _design_resolution ----------------------------------------------------

def test_design_resolution_above_five():
    assert _design_resolution(_half_fraction(4)) == 4
    assert _design_resolution(_half_fraction(5)) == 5
    assert _design_resolution(_half_fraction(6)) == 6
    assert _design_resolution(_half_fraction(7)) == 7


def test_design_resolution_full_factorial_beats_any_word():
    # No defining word: scored above the longest word 5 factors could have.
    assert _design_resolution(_full_factorial(5)) == 6


# --- min_resolution 6 and up -----------------------------------------------

def test_min_resolution_six_gives_the_resolution_vi_half_fraction():
    # Six factors at Resolution VI fit in 32 runs (I = ABCDEF); the cap at
    # 5 used to send this to the 64-run full factorial.
    matrix = generate_design(_cfg(6, 6), seed=1)
    assert len(matrix.runs) == 32
    ali = compute_alias_structure(matrix)
    assert ali is not None and ali.resolution == 6


def test_min_resolution_seven_gives_the_resolution_vii_half_fraction():
    matrix = generate_design(_cfg(7, 7), seed=1)
    assert len(matrix.runs) == 64
    assert compute_alias_structure(matrix).resolution == 7


def test_min_resolution_above_full_factorial_falls_back_to_it():
    # Five factors cannot be fractioned at Resolution VI: the full factorial.
    matrix = generate_design(_cfg(5, 6), seed=1)
    assert len(matrix.runs) == 32


# --- compute_alias_structure notes -----------------------------------------

def test_alias_notes_name_the_exact_resolution():
    ali = compute_alias_structure(generate_design(_cfg(6, 6), seed=1))
    assert ali.notes[0].startswith("Resolution VI: main effects and 2FIs")


def test_alias_notes_resolution_v():
    ali = compute_alias_structure(generate_design(_cfg(5, 5), seed=1))
    assert ali.resolution == 5
    assert ali.notes[0].startswith("Resolution V: ")


def test_alias_notes_full_factorial_stays_v_or_higher():
    ali = compute_alias_structure(generate_design(_cfg(5, 6), seed=1))
    assert ali.resolution == 5
    assert ali.notes[0].startswith("Resolution V or higher: ")


# --- Roman numerals in the labels ------------------------------------------

def test_roman_numeral():
    cases = {3: "III", 4: "IV", 5: "V", 6: "VI", 9: "IX", 14: "XIV",
             40: "XL", 90: "XC", 400: "CD", 900: "CM", 1994: "MCMXCIV"}
    for n, text in cases.items():
        assert roman_numeral(n) == text


def test_cli_alias_label_uses_roman_numerals(capsys):
    doe.cli._print_alias_structure(
        AliasStructure(design_type="fractional_factorial", resolution=4))
    assert "Fractional Factorial (Resolution IV)" in capsys.readouterr().out


def test_report_alias_label_uses_roman_numerals():
    html = _build_alias_structure(
        AliasStructure(design_type="fractional_factorial", resolution=6))
    assert "Fractional Factorial (Resolution VI)" in html
    assert "IIII" not in html
