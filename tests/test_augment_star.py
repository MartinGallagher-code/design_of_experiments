# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-015: ``doe augment`` star points and blocks.

The rotatable alpha is (2^k)^(1/4) over the k numeric factors that are
starred (Montgomery, *Design and Analysis of Experiments*, sec. 11.4.2:
alpha = n_F^(1/4) with n_F = 2^k factorial runs), categorical factors are
held at a level, a star point never leaves the values its factor can take
without the user saying so, and the RSM fit has a block term when the runs
span more than one block.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

import doe.cli
from doe.config import load_config
from doe.design import augment_design, generate_design, star_alpha
from doe.models import DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar
from doe.predict import Predictor
from doe.rsm import _encode_factor_value, fit_rsm


def _cfg(factors, operation="full_factorial", replicate_center=0):
    return DOEConfig(
        factors=factors, fixed_factors={}, responses=[ResponseVar("y")],
        block_count=1, test_script="", operation=operation,
        processed_directory="", out_directory="",
        replicate_center=replicate_center,
    )


def _new_runs(augmented, base):
    """The augmented runs in the order augment builds them, before it
    randomises the new block's run order (DOE-017): each starred factor's
    low then high star point, factor by factor, then the centre runs."""
    return _star_order(augmented.runs[len(base.runs):])


def _star_order(runs):
    from collections import Counter
    names = list(runs[0].factor_values)
    centre = {n: Counter(r.factor_values[n] for r in runs).most_common(1)[0][0]
              for n in names}

    def key(run):
        for i, n in enumerate(names):
            if run.factor_values[n] != centre[n]:
                return (i, float(run.factor_values[n]))
        return (len(names), 0.0)
    return sorted(runs, key=key)


def _screen():
    """The kind of screen the ticket found the fault on: positive-only
    whole-number factors, a categorical, a wide range."""
    return [
        Factor("block_kb", ["4", "512"], type="continuous"),
        Factor("queue_depth", ["1", "64"], type="continuous"),
        Factor("jobs", ["1", "16"], type="continuous"),
        Factor("engine", ["libaio", "io_uring"], type="categorical"),
    ]


# ---------------------------------------------------------------------------
# alpha
# ---------------------------------------------------------------------------

def test_rotatable_alpha_is_1_682_for_three_numeric_factors_with_a_categorical():
    factors = [Factor(n, ["-10", "10"], type="continuous", dtype="float")
               for n in ("A", "B", "C")]
    factors.append(Factor("D", ["red", "blue"], type="categorical"))
    cfg = _cfg(factors)
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points")
    star = _new_runs(aug, base)[:6]
    # (2^3)^(1/4) = 1.68179, not sqrt(4) = 2 from counting the categorical.
    assert [r.factor_values["A"] for r in star[:2]] == ["-16.8179", "16.8179"]
    coded = _encode_factor_value(star[1].factor_values["A"], factors[0])
    assert coded == pytest.approx(1.68179, abs=1e-5)
    assert star_alpha("rotatable", 3) == pytest.approx(1.6817928)


def test_categorical_is_held_at_a_level_not_starred():
    factors = [Factor("A", ["-1", "1"], type="continuous"),
               Factor("n", ["1", "2"], type="categorical")]
    cfg = _cfg(factors)
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points")
    new = _new_runs(aug, base)
    # 2 star points for A and 2 centre runs; n never gets 1.5.
    assert len(new) == 4
    assert {r.factor_values["n"] for r in new} == {"1"}
    assert aug.metadata["notes"] == ["n is not starred: held at 1"]


def test_alpha_options():
    assert star_alpha("face", 5) == 1.0
    assert star_alpha(" Rotatable ", 2) == pytest.approx(2 ** 0.5)
    assert star_alpha("2.5", 3) == 2.5
    assert star_alpha(1.3, 3) == 1.3
    for bad in ("bogus", "-1", 0, "nan"):
        with pytest.raises(ValueError, match="alpha must be"):
            star_alpha(bad, 3)


def test_face_centred_star_points_stay_inside_the_levels():
    cfg = _cfg(_screen())
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points", alpha="face")
    new = _new_runs(aug, base)
    assert [r.factor_values["block_kb"] for r in new[:2]] == ["4", "512"]
    assert aug.metadata["warnings"] == []


# ---------------------------------------------------------------------------
# bounds
# ---------------------------------------------------------------------------

def test_no_negative_settings_for_a_positive_only_factor():
    cfg = _cfg(_screen())
    base = generate_design(cfg, seed=1)
    # Refused by default, naming each point...
    with pytest.raises(ValueError, match=r"block_kb = -\d+ \(must be at least 1") as err:
        augment_design(base, cfg, "star_points")
    assert "jobs = " in str(err.value) and "--alpha face" in str(err.value)
    # ...or clamped to the lowest level with a warning.
    aug = augment_design(base, cfg, "star_points", out_of_range="clamp")
    for run in _new_runs(aug, base):
        for name in ("block_kb", "queue_depth", "jobs"):
            assert float(run.factor_values[name]) >= 1, run.factor_values
    assert len(aug.metadata["warnings"]) == 3
    assert "clamped to 4, its lowest level" in aug.metadata["warnings"][0]


def test_allow_writes_the_point_with_a_warning():
    cfg = _cfg([Factor("t", ["0", "10"], type="continuous")])
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points", alpha=2, out_of_range="allow")
    assert [r.factor_values["t"] for r in _new_runs(aug, base)[:2]] == ["-5", "15"]
    assert "t = -5" in aug.metadata["warnings"][0]
    assert "--out-of-range allow" in aug.metadata["warnings"][0]


def test_bounds_from_the_levels_sign():
    # Positive continuous levels: 0 itself is out.
    cfg = _cfg([Factor("p", ["1", "3"], type="continuous", dtype="float")])
    base = generate_design(cfg, seed=1)
    with pytest.raises(ValueError, match=r"p = 0 \(must be above 0"):
        augment_design(base, cfg, "star_points", alpha=2)
    # Levels from 0: 0 itself is allowed.
    cfg = _cfg([Factor("z", ["0", "10"], type="continuous")])
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points", alpha="face")
    assert _new_runs(aug, base)[0].factor_values["z"] == "0"
    # A negative level: doe knows no limit, so nothing is refused.
    cfg = _cfg([Factor("n", ["-10", "10"], type="continuous")])
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points", alpha=5)
    assert _new_runs(aug, base)[0].factor_values["n"] == "-50"


def test_a_factor_without_a_range_is_not_starred():
    cfg = _cfg([Factor("A", ["-1", "1"], type="continuous"),
                Factor("one", ["7"], type="continuous")])
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "star_points")
    assert len(_new_runs(aug, base)) == 2 + 2
    assert aug.metadata["notes"] == ["one is not starred: held at 7"]


def test_argument_errors():
    cfg = _cfg([Factor("A", ["-1", "1"], type="continuous")])
    base = generate_design(cfg, seed=1)
    with pytest.raises(ValueError, match="out_of_range must be"):
        augment_design(base, cfg, "star_points", out_of_range="maybe")
    with pytest.raises(ValueError, match="cannot be negative"):
        augment_design(base, cfg, "center_points", n_center=-1)
    with pytest.raises(ValueError, match="at least one centre run"):
        augment_design(base, cfg, "center_points", n_center=0)
    cat = _cfg([Factor("c", ["a", "b"], type="categorical")])
    with pytest.raises(ValueError, match="needs at least one continuous or ordinal"):
        augment_design(generate_design(cat, seed=1), cat, "star_points")


# ---------------------------------------------------------------------------
# blocks
# ---------------------------------------------------------------------------

def _two_factor():
    return [Factor("A", ["-1", "1"], type="continuous"),
            Factor("B", ["-1", "1"], type="continuous")]


def test_centre_points_alone_confound_block_with_curvature():
    cfg = _cfg(_two_factor())
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "center_points")
    assert len(aug.metadata["warnings"]) == 1
    assert "block 2 is confounded with curvature" in aug.metadata["warnings"][0]


def test_centre_points_in_the_first_block_separate_them():
    cfg = _cfg(_two_factor(), replicate_center=2)
    base = generate_design(cfg, seed=1)
    aug = augment_design(base, cfg, "center_points", n_center=2)
    assert len(_new_runs(aug, base)) == 2
    assert aug.metadata["warnings"] == []


def test_star_block_needs_its_centre_runs():
    cfg = _cfg([Factor(n, ["-1", "1"], type="continuous") for n in ("A", "B", "C")])
    base = generate_design(cfg, seed=1)
    # With its 2 centre runs (the default) the star block is estimable...
    assert augment_design(base, cfg, "star_points").metadata["warnings"] == []
    # ...without them it is confounded with the squared terms.
    bare = augment_design(base, cfg, "star_points", n_center=0)
    assert len(_new_runs(bare, base)) == 6
    assert "confounded with curvature" in bare.metadata["warnings"][0]


def _blocked_ccd():
    """A face-centred CCD in two blocks: factorial + 2 centres, then star +
    2 centres, with y = 50 + 3A - 2B - 4A^2 and +10 in block 2."""
    cfg = _cfg(_two_factor(), replicate_center=2)
    base = generate_design(cfg, seed=1)
    matrix = augment_design(base, cfg, "star_points", alpha="face")

    def y(run):
        a, b = (float(run.factor_values[n]) for n in ("A", "B"))
        return 50 + 3 * a - 2 * b - 4 * a * a + (10 if run.block_id == 2 else 0)

    return cfg, matrix, {r.run_id: y(r) for r in matrix.runs}


def test_rsm_fit_has_a_block_term():
    cfg, matrix, responses = _blocked_ccd()
    model = fit_rsm(matrix.runs, responses, matrix.factor_names, cfg.factors,
                    model_type="quadratic")
    assert model.blocks == [1, 2]
    c = model.coefficients
    # Effect coding: Block[2] is half the shift and the intercept the
    # average over the blocks.
    assert c["Block[2]"] == pytest.approx(5.0)
    assert c["intercept"] == pytest.approx(55.0)
    assert c["A^2"] == pytest.approx(-4.0)
    assert c["B^2"] == pytest.approx(0.0, abs=1e-9)
    assert c["A"] == pytest.approx(3.0)
    assert model.r_squared == pytest.approx(1.0)


def test_one_block_has_no_block_term():
    cfg = _cfg(_two_factor())
    base = generate_design(cfg, seed=1)
    model = fit_rsm(base.runs, {r.run_id: 1.0 + r.run_id for r in base.runs},
                    base.factor_names, cfg.factors)
    assert model.blocks == []
    assert not any(k.startswith("Block") for k in model.coefficients)


def test_predictor_predicts_the_average_over_blocks():
    cfg, matrix, responses = _blocked_ccd()
    predictor = Predictor(matrix.runs, responses, matrix.factor_names, cfg.factors)
    assert "Block[2]" in predictor.terms
    p = predictor.predict({"A": 0.0, "B": 0.0}, 0.95)
    assert p.predicted == pytest.approx(55.0)


def test_quadratic_column_count_counts_the_block_columns():
    # The count of the columns the quadratic fit really has (DOE-023)
    # includes the block term the fit adds.
    from doe.optimize import quadratic_column_count
    cfg, matrix, responses = _blocked_ccd()
    model = fit_rsm(matrix.runs, responses, matrix.factor_names, cfg.factors,
                    model_type="quadratic")
    n = quadratic_column_count(matrix.runs, matrix.factor_names, cfg.factors)
    assert n == len(model.coefficients) == 6 + 1


def test_lack_of_fit_pure_error_is_within_a_block():
    # With a block term, a replicate is a run at the same settings in the
    # same block: the block shift is in the model, not in the pure error.
    from scipy.stats import f as f_dist

    from doe.optimize import lack_of_fit_p
    factors = [Factor("x", ["-1", "1"], type="continuous")]
    xs = ["-1", "1", "0", "0"]
    runs = [ExperimentRun(run_id=i + 1, block_id=1 + i // 4,
                          factor_values={"x": xs[i % 4]}) for i in range(8)]
    y = dict(zip(range(1, 9), [1.0, 5.0, 3.4, 3.0, 11.2, 15.0, 13.0, 13.6]))
    model = fit_rsm(runs, y, ["x"], factors)
    assert model.blocks == [1, 2]
    ss_res = sum(r ** 2 for r in model.diagnostics.residuals)
    ss_pe = 0.4 ** 2 / 2 + 0.6 ** 2 / 2
    # 8 runs in 6 (block, setting) cells, 3 terms: df_pe 2, df_lof 3.
    expected = f_dist.sf(((ss_res - ss_pe) / 3) / (ss_pe / 2), 3, 2)
    assert lack_of_fit_p(model, runs, y, ["x"]) == pytest.approx(expected)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _write(tmp_path, factors):
    out_dir = str(tmp_path / "results")
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "factors": factors,
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "block_count": 1,
                     "test_script": "", "out_directory": out_dir},
    }))
    cfg = load_config(str(path), strict=False)
    doe.cli._save_matrix(generate_design(cfg, seed=1), out_dir)
    return str(path), out_dir


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def test_cli_star_points_options(tmp_path, monkeypatch, capsys):
    cfg, out_dir = _write(tmp_path, [
        {"name": "jobs", "type": "continuous", "levels": ["1", "16"]},
        {"name": "engine", "type": "categorical", "levels": ["a", "b"]},
    ])
    output = str(tmp_path / "aug.sh")
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["augment", "--config", cfg, "--type", "star_points",
                           "--output", output])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Error: star points at alpha = 1.189" in err
    assert not os.path.exists(output)

    _run(monkeypatch, ["augment", "--config", cfg, "--type", "star_points",
                       "--out-of-range", "clamp", "--center", "1", "--output", output])
    captured = capsys.readouterr()
    out = captured.out
    assert "Augmented design: 4 original + 3 new = 7 total runs" in out
    assert "Note: engine is not starred: held at a" in out
    assert "Warning: star point jobs = 0 is outside" in captured.err
    with open(os.path.join(out_dir, "design_matrix.json")) as f:
        saved = json.load(f)
    # The new block's run order is randomised (DOE-017).
    assert sorted(r["factor_values"]["jobs"] for r in saved["runs"][4:]) == ["1", "17", "8"]


def test_cli_center_points_warns_of_confounding(tmp_path, monkeypatch, capsys):
    cfg, _ = _write(tmp_path, [
        {"name": "A", "type": "continuous", "levels": ["1", "5"]},
        {"name": "B", "type": "continuous", "levels": ["2", "8"]},
    ])
    _run(monkeypatch, ["augment", "--config", cfg, "--type", "center_points",
                       "--output", str(tmp_path / "aug.sh")])
    err = capsys.readouterr().err
    assert "Warning: block 2 is confounded with curvature" in err


def test_augment_metadata_is_json():
    # augment's metadata lists are plain lists, so design_matrix.json stays JSON.
    m = DesignMatrix(runs=[ExperimentRun(1, 1, {"A": "1"})], factor_names=["A"],
                     operation="x")
    cfg = _cfg([Factor("A", ["1", "3"], type="continuous")])
    aug = augment_design(m, cfg, "center_points")
    json.dumps(aug.metadata)
