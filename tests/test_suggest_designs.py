# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""``doe suggest`` and ``doe init`` report the designs they build (DOE-021).

The suggester used to estimate run counts with its own formulas, which did
not match the design code: Box-Behnken on 3 factors was "13 runs" (plus 3
replicated centre points) where ``doe generate`` built 15 + 3 = 18; the
central composite was 2^k + 2k + 5 against the 2^k + 2k + 8 that pyDOE3's
face-centred design holds. It never checked the budget, accepted
``--categorical 5`` for 2 factors, and printed "Resolution III will mix main
effects with 2FIs" for a 2^(4-1) design (resolution IV) and for the full
2^3 factorial. ``doe init --template`` printed the suggester's reasoning
for its own pick under the configured design's name.

Every expected run count here comes from building the design the way
``doe generate`` does, after ``doe init --factors`` wrote the config.
"""

from __future__ import annotations

import io
import contextlib
import json
import re
import sys
from argparse import Namespace
from pathlib import Path

import pytest

import doe.cli
from doe.config import load_config
from doe.design import _fractional_factorial_matrix, generate_design
from doe.models import DesignMatrix, ExperimentRun
from doe.suggest import Suggestion, build_design, describe_design, suggest


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def _kinds(n_factors: int, n_categorical: int) -> list[str]:
    return ["categorical"] * n_categorical + ["continuous"] * (n_factors - n_categorical)


# (goal, factors, categorical, budget, operation the suggester should pick)
CASES = [
    ("screening", 4, 0, 8, "fractional_factorial"),     # 2^(4-1), resolution IV
    ("screening", 3, 0, 8, "fractional_factorial"),     # the full 2^3
    ("screening", 5, 1, 32, "fractional_factorial"),    # 2^(5-1), resolution V
    ("screening", 11, 0, 40, "fractional_factorial"),   # 2^(11-6), resolution IV
    ("screening", 7, 0, 8, "plackett_burman"),          # saturated, 8 runs
    ("screening", 7, 0, 4, "plackett_burman"),          # over budget
    ("screening", 11, 0, 12, "plackett_burman"),
    ("screening", 3, 0, 4, "plackett_burman"),
    ("response_surface", 3, 0, 20, "box_behnken"),
    ("response_surface", 4, 1, 30, "box_behnken"),      # categorical held fixed
    ("response_surface", 5, 0, 46, "box_behnken"),
    ("response_surface", 2, 0, 16, "central_composite"),
    ("response_surface", 6, 0, 200, "central_composite"),
    ("response_surface", 5, 0, 11, "definitive_screening"),  # 2k+3 = 13: over
    ("response_surface", 4, 0, 10, "definitive_screening"),  # 2k+1 = 9
    ("response_surface", 6, 0, 13, "definitive_screening"),  # 2k+1 = 13
    ("response_surface", 2, 0, 9, "full_factorial"),    # 3-level, 3^2
    ("response_surface", 1, 0, 3, "full_factorial"),
    ("response_surface", 3, 3, 8, "full_factorial"),    # all categorical
    ("optimization", 4, 0, 8, "latin_hypercube"),       # one shot
    ("optimization", 4, 1, 40, "latin_hypercube"),      # seed + adaptive
    ("optimization", 3, 0, 1, "latin_hypercube"),       # needs 2 points: over
]


@pytest.mark.parametrize("goal,n_factors,n_cat,budget,operation", CASES)
def test_estimated_runs_equal_generated_runs(tmp_path, capsys, goal, n_factors,
                                             n_cat, budget, operation):
    rec = suggest(n_factors=n_factors, n_responses=1, budget=budget, goal=goal,
                  factor_kinds=_kinds(n_factors, n_cat))
    assert rec.operation == operation
    assert rec.over_budget == (rec.estimated_runs > budget)

    args = Namespace(factors=n_factors, responses=1, budget=budget, goal=goal,
                     categorical=n_cat, output_dir=str(tmp_path), with_test=False)
    doe.cli._handle_init_bootstrap(args)
    out = capsys.readouterr().out
    assert f"operation : {operation}  ({rec.estimated_runs} runs)" in out
    assert ("Warning: the design needs" in out) == rec.over_budget

    cfg = load_config(str(tmp_path / "config.json"), strict=False)
    assert cfg.operation == operation
    with contextlib.redirect_stdout(io.StringIO()):
        matrix = generate_design(cfg, seed=3)
    assert len(matrix.runs) == rec.estimated_runs


def test_cases_cover_every_operation_suggest_can_pick():
    picked = {case[-1] for case in CASES}
    assert picked == {
        "fractional_factorial", "plackett_burman", "box_behnken",
        "central_composite", "definitive_screening", "full_factorial",
        "latin_hypercube",
    }


def test_eleven_factors_budget_forty_picks_32_run_resolution_iv(monkeypatch,
                                                               capsys):
    # DOE-026: the foldover construction puts 11 factors at Resolution IV in
    # 32 runs (the capped search alone needed 512), so a 40-run budget fits.
    assert _fractional_factorial_matrix(11, 4, max_runs=40).shape == (32, 11)
    rec = suggest(11, 1, 40, "screening")
    assert (rec.operation, rec.estimated_runs, rec.min_resolution) == (
        "fractional_factorial", 32, 4)
    assert not rec.over_budget
    text = " ".join(rec.rationale)
    assert "Resolution IV" in text
    assert "Resolution III" not in text

    _run(monkeypatch, ["suggest", "--factors", "11", "--budget", "40"])
    out = capsys.readouterr().out
    assert "operation        : fractional_factorial" in out
    assert "estimated runs   : 32" in out


def test_box_behnken_three_factors_is_fifteen_runs():
    # 12 edge midpoints + 3 centre points; no replicated centres on top.
    rec = suggest(3, 1, 30, "response_surface")
    assert (rec.operation, rec.estimated_runs, rec.replicate_center) == (
        "box_behnken", 15, 0)


def test_central_composite_is_corners_plus_faces_plus_eight_centres():
    # pyDOE3's face-centred design holds 4 + 4 centre points: 2^k + 2k + 8,
    # so 22 runs for 3 factors and 84 for 6.
    assert len(build_design("central_composite", ["continuous"] * 3).runs) == 22
    rec = suggest(6, 1, 200, "response_surface")
    assert rec.estimated_runs == 2 ** 6 + 2 * 6 + 8


# ---------------------------------------------------------------------------
# Resolution text from the built design's alias structure
# ---------------------------------------------------------------------------

def test_resolution_text_for_two_to_the_four_minus_one_says_iv():
    rec = suggest(4, 1, 8, "screening")
    text = " ".join(rec.rationale)
    assert rec.estimated_runs == 8
    assert "Resolution IV" in text
    assert "Resolution III" not in text


def test_full_factorial_gets_no_resolution_text():
    rec = suggest(3, 1, 8, "screening")
    text = " ".join(rec.rationale)
    assert "full 2^3 factorial" in text
    assert "Resolution" not in text.replace("Resolution-IV", "")


def test_resolution_v_half_fraction():
    rec = suggest(5, 1, 16, "screening")
    assert rec.estimated_runs == 16
    assert "Resolution V" in " ".join(rec.rationale)


def test_describe_design_without_base_run_metadata():
    # A fractional factorial matrix with no n_base_runs falls back to its
    # run count: 4 runs on 2 factors is the full 2^2.
    runs = [
        ExperimentRun(run_id=i + 1, block_id=1,
                      factor_values={"a": a, "b": b})
        for i, (a, b) in enumerate([("0", "0"), ("0", "1"), ("1", "0"), ("1", "1")])
    ]
    matrix = DesignMatrix(runs=runs, factor_names=["a", "b"],
                          operation="fractional_factorial")
    assert "full 2^2 factorial" in " ".join(describe_design(matrix))


def test_describe_design_for_a_surface_design_is_the_run_count():
    matrix = build_design("box_behnken", ["continuous"] * 3)
    assert describe_design(matrix) == ["'box_behnken' on 3 factor(s) builds 15 runs."]


# ---------------------------------------------------------------------------
# Budget and input checks
# ---------------------------------------------------------------------------

def test_budget_below_the_smallest_design_is_reported(monkeypatch, capsys):
    rec = suggest(7, 1, 4, "screening")
    assert rec.over_budget
    assert rec.notes[0].startswith("Over budget: 'plackett_burman' needs 8 runs")
    _run(monkeypatch, ["suggest", "--factors", "7", "--budget", "4"])
    out = capsys.readouterr().out
    assert "budget           : 4 (too small: the design needs 8 runs)" in out
    assert "supports 8 runs" not in out


def test_seven_factors_suggest_plackett_burman():
    rec = suggest(7, 1, 12, "screening")
    assert (rec.operation, rec.estimated_runs) == ("plackett_burman", 8)


def test_all_categorical_surface_over_budget_is_counted_not_built():
    rec = suggest(5, 1, 10, "response_surface", ["categorical"] * 5)
    assert (rec.operation, rec.estimated_runs, rec.over_budget) == (
        "full_factorial", 32, True)


@pytest.mark.parametrize("n_cat", ["5", "-1"])
def test_suggest_refuses_categorical_outside_factor_count(monkeypatch, capsys, n_cat):
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["suggest", "--factors", "2", "--budget", "10",
                           "--categorical", n_cat])
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert (f"Error: --categorical ({n_cat}) must be between 0 and --factors (2)."
            in captured.err)
    assert "Suggestion" not in captured.out


def test_suggest_checks_factor_kinds():
    with pytest.raises(ValueError, match="factor_kinds has 1 entries for 2"):
        suggest(2, 1, 10, factor_kinds=["continuous"])
    with pytest.raises(ValueError, match="factor kinds must be one of"):
        suggest(2, 1, 10, factor_kinds=["continuous", "ordinal"])


def test_suggest_cli_prints_lhs_samples(monkeypatch, capsys):
    _run(monkeypatch, ["suggest", "--factors", "4", "--budget", "30",
                       "--goal", "optimization"])
    out = capsys.readouterr().out
    assert "lhs_samples      : 10" in out
    assert '"lhs_samples": 10,' in out


# ---------------------------------------------------------------------------
# The fractional factorial search with a run cap
# ---------------------------------------------------------------------------

def test_fractional_factorial_matrix_stops_at_max_runs():
    assert _fractional_factorial_matrix(4, 4, max_runs=7) is None
    assert _fractional_factorial_matrix(4, 4, max_runs=8).shape == (8, 4)
    # One factor: the search loop is empty and the full 2^1 is the fallback.
    assert _fractional_factorial_matrix(1, 4, max_runs=1) is None
    assert _fractional_factorial_matrix(1, 4, max_runs=2).shape[0] == 2


# ---------------------------------------------------------------------------
# init --template: each rationale sits under the design it describes
# ---------------------------------------------------------------------------

def test_template_rationale_names_the_design_it_describes(tmp_path, monkeypatch, capsys):
    _run(monkeypatch, ["init", "--template", "parallel_io_tuning",
                       "--output-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert "rationale (as configured)" not in out
    configured = out.index("The configured design, 'fractional_factorial':")
    picked = out.index("The suggester's reasoning for 'plackett_burman':")
    assert configured < picked
    assert "'fractional_factorial' on 5 factor(s) builds 8 runs." in out[configured:picked]
    assert "Resolution III" in out[configured:picked]


def test_template_rationale_when_suggester_agrees(tmp_path, monkeypatch, capsys):
    _run(monkeypatch, ["init", "--template", "reactor_optimization",
                       "--output-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert "'box_behnken' on 3 factor(s) builds 15 runs." in out
    assert "Why 'box_behnken'?" in out


# ---------------------------------------------------------------------------
# Template READMEs state the run counts their designs build
# ---------------------------------------------------------------------------

USE_CASES = Path(doe.cli.__file__).parent / "use_cases"


def _template_dirs():
    return sorted(p for p in USE_CASES.iterdir() if (p / "README.md").is_file())


def test_template_readme_run_lines_match_their_designs():
    checked = 0
    for d in _template_dirs():
        text = (d / "README.md").read_text(encoding="utf-8")
        base = re.search(r"^Base runs\s*:\s*(\d+)", text, re.M)
        total = re.search(r"^Total runs\s*:\s*(\d+)", text, re.M)
        if not (base or total):
            continue
        cfg = load_config(str(d / "config.json"), strict=False)
        with contextlib.redirect_stdout(io.StringIO()):
            matrix = generate_design(cfg, seed=0)
        if base:
            assert int(base.group(1)) == matrix.metadata["n_base_runs"], d.name
        if total:
            assert int(total.group(1)) == len(matrix.runs), d.name
        checked += 1
    assert checked >= 5


def test_template_readmes_state_their_screening_run_counts():
    for d in _template_dirs():
        text = (d / "README.md").read_text(encoding="utf-8")
        assert "N+1 runs" not in text, d.name
        cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
        op = cfg["settings"]["operation"]
        if op not in ("plackett_burman", "fractional_factorial"):
            continue
        k = len(cfg["factors"])
        with contextlib.redirect_stdout(io.StringIO()):
            matrix = generate_design(load_config(str(d / "config.json"), strict=False))
        n_base = matrix.metadata["n_base_runs"]
        if "half the runs" in text:
            assert n_base == 2 ** (k - 1), d.name
        for claim in re.findall(r"(\d+) runs per block", text):
            assert int(claim) == n_base, d.name
        resolution = re.findall(r"[Rr]esolution[ -](III|IV|V)\b", text)
        if op == "fractional_factorial" and resolution:
            assert resolution[0] == {3: "III", 4: "IV", 5: "V"}[
                _resolution_of(matrix)], d.name


def _resolution_of(matrix):
    from doe.aliasing import compute_alias_structure
    alias = compute_alias_structure(matrix)
    assert alias is not None
    return alias.resolution


def test_suggestion_defaults():
    rec = Suggestion(operation="x", estimated_runs=1)
    assert (rec.lhs_samples, rec.continuous_levels, rec.categorical_as_fixed,
            rec.over_budget) == (0, 2, False, False)
