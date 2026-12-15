# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-010: textbook non-centrality, honest error df and the sigma estimate.

Power is checked against values computed by hand with scipy's non-central F
(one-way ANOVA non-centrality ``sum_i r * (mu_i - mu)**2 / sigma**2``).
"""

import json
import os
import sys

import numpy as np
import pytest
from scipy.stats import f as f_dist, ncf

import doe.cli
from doe.analysis import analyze
from doe.config import load_config
from doe.design import generate_design
from doe.models import (
    DOEConfig, DesignMatrix, ExperimentRun, Factor, ResponseVar, RunnerConfig,
)
from doe.power import (
    achieved_power, estimate_sigma, main_effects_error_df, mde_for_factor,
    power_for_factor,
)


def _textbook_power(df1, df2, ncp, alpha=0.05):
    crit = f_dist.ppf(1 - alpha, df1, df2)
    return float(1 - ncf.cdf(crit, df1, df2, ncp))


def _run(run_id, block_id=1, **values):
    return ExperimentRun(run_id=run_id, block_id=block_id,
                         factor_values={k: str(v) for k, v in values.items()})


# ---------------------------------------------------------------------------
# power_for_factor / mde_for_factor
# ---------------------------------------------------------------------------

class TestNonCentrality:
    def test_two_level_eight_runs_df4_matches_hand_value(self):
        # 8 runs, 4 at each level, df_error 4, sigma 97, delta 200:
        # ncp = 4 * 200^2 / (2 * 97^2) = 8.5026...
        ncp = 4 * 200.0 ** 2 / (2 * 97.0 ** 2)
        expected = _textbook_power(1, 4, ncp)
        got = power_for_factor(8, 2, 4, delta=200.0, sigma=97.0)
        assert got == pytest.approx(expected, rel=1e-12)
        assert got == pytest.approx(0.5961, abs=1e-4)   # not the old 0.863

    def test_three_levels_least_favourable_configuration(self):
        # Means -d/2, 0, +d/2 with r = 3 per level:
        # sum r (mu_i - mu)^2 / sigma^2 = 3 * (d^2/4 + d^2/4) / sigma^2.
        d, sigma = 2.0, 1.5
        ncp = 3 * (d ** 2 / 4 + d ** 2 / 4) / sigma ** 2
        expected = _textbook_power(2, 4, ncp)
        assert power_for_factor(9, 3, 4, delta=d, sigma=sigma) == pytest.approx(expected, rel=1e-12)

    def test_mde_inverts_power_at_target(self):
        mde = mde_for_factor(8, 2, 4, sigma=97.0, target_power=0.8)
        assert power_for_factor(8, 2, 4, delta=mde, sigma=97.0) == pytest.approx(0.8, abs=1e-5)
        # sqrt(2) larger than the old (ncp = r d^2 / sigma^2) answer.
        old_ncp_mde = mde / np.sqrt(2)
        assert power_for_factor(8, 2, 4, delta=old_ncp_mde, sigma=97.0) < 0.8


# ---------------------------------------------------------------------------
# achieved_power never invents error df
# ---------------------------------------------------------------------------

def _two_level_matrix(n_factors, n_runs):
    names = [f"X{i}" for i in range(n_factors)]
    runs = [_run(i + 1, **{n: (i >> j) & 1 for j, n in enumerate(names)}) for i in range(n_runs)]
    factors = [Factor(name=n, levels=["0", "1"]) for n in names]
    return DesignMatrix(runs=runs, factor_names=names, operation="full_factorial"), factors


class TestErrorDf:
    def test_main_effects_error_df(self):
        _, factors = _two_level_matrix(7, 8)
        assert main_effects_error_df(8, factors) == 0
        assert main_effects_error_df(8, factors[:3]) == 4

    def test_saturated_screen_gives_no_power(self):
        # 8 runs, 7 two-level factors: a Lenth-style df of 9 must not be used.
        # The 2^(7-4) design: X3..X6 are products of X0..X2, so every factor
        # runs both its levels (the levels power counts are the design's).
        matrix, factors = _two_level_matrix(7, 8)
        for run in matrix.runs:
            a, b, c = (int(run.factor_values[n]) for n in ("X0", "X1", "X2"))
            for name, value in (("X3", a ^ b), ("X4", a ^ c), ("X5", b ^ c), ("X6", a ^ b ^ c)):
                run.factor_values[name] = str(value)
        assert achieved_power(matrix, factors, residual_ms=1.0, df_error=9) is None

    def test_df_capped_at_runs_minus_parameters(self):
        matrix, factors = _two_level_matrix(3, 8)
        ap = achieved_power(matrix, factors, residual_ms=1.0, df_error=9)
        assert ap is not None and ap.df_error == 4


# ---------------------------------------------------------------------------
# estimate_sigma
# ---------------------------------------------------------------------------

class TestEstimateSigma:
    def test_pure_error_from_replicates(self):
        runs = [_run(1, A=0), _run(2, A=0), _run(3, A=1), _run(4, A=1), _run(5, A=1)]
        y = {1: 10.0, 2: 12.0, 3: 20.0, 4: 21.0, 5: 23.0}
        # SS_pe = 2 + (1 + 0 + 4)... group A=1 mean 21.333: 0.111+0.111+2.778
        ss = 2.0 + sum((v - 64 / 3) ** 2 for v in (20.0, 21.0, 23.0))
        est = estimate_sigma(runs, y, ["A"])
        assert est is not None and est.source == "pure error" and est.df == 3
        assert est.sigma == pytest.approx((ss / 3) ** 0.5)

    def test_pure_error_keys_on_block(self):
        # Same settings in different blocks are not replicates of each other.
        runs = [_run(1, 1, A=0), _run(2, 2, A=0), _run(3, 1, A=1), _run(4, 1, A=1)]
        y = {1: 0.0, 2: 100.0, 3: 5.0, 4: 7.0}
        est = estimate_sigma(runs, y, ["A"])
        assert est is not None and est.df == 1
        assert est.sigma == pytest.approx(2.0 ** 0.5)

    def test_main_effects_residual_absorbs_curvature(self):
        # Three-level factor with pure curvature plus small noise: a straight
        # line would call the curvature noise; the indicator model does not.
        runs, y = [], {}
        noise = [0.1, -0.1, 0.05, -0.05, 0.02, -0.02]
        rid = 1
        for x in (-1, 0, 1):
            for b in (0, 1):
                runs.append(_run(rid, X=x, B=b))
                y[rid] = 50.0 * x * x + 3.0 * b + noise[rid - 1]
                rid += 1
        est = estimate_sigma(runs, y, ["X", "B"])
        assert est is not None and est.source == "main-effects residual"
        assert est.df == 2
        xm = np.array([[1, r.factor_values["X"] == "0", r.factor_values["X"] == "1",
                        r.factor_values["B"] == "1"] for r in runs], dtype=float)
        yv = np.array([y[r.run_id] for r in runs])
        resid = yv - xm @ np.linalg.lstsq(xm, yv, rcond=None)[0]
        assert est.sigma == pytest.approx(float(np.sqrt(resid @ resid / 2)))
        assert est.sigma < 0.2

    def test_residual_includes_block_terms(self):
        runs = [_run(1, 1, A=0), _run(2, 1, A=1), _run(3, 2, A=0), _run(4, 2, A=1)]
        y = {1: 1.0, 2: 3.0, 3: 11.0, 4: 13.5}
        est = estimate_sigma(runs, y, ["A"])
        assert est is not None and est.df == 1
        # Additive fit leaves residuals of +-(1 - 3 - 11 + 13.5)/4 = +-0.125.
        assert est.sigma == pytest.approx(0.25)

    def test_saturated_returns_none(self):
        runs = [_run(1, A=0, B=0), _run(2, A=1, B=0), _run(3, A=0, B=1)]
        assert estimate_sigma(runs, {1: 1.0, 2: 2.0, 3: 4.0}, ["A", "B"]) is None


# ---------------------------------------------------------------------------
# analyze: no Achieved Power from Lenth's pseudo standard error
# ---------------------------------------------------------------------------

def test_analyze_skips_power_on_lenth_error(tmp_path):
    factors = [Factor(name="A", levels=["0", "1"]), Factor(name="B", levels=["0", "1"])]
    runs = [_run(1, A=0, B=0), _run(2, A=1, B=0), _run(3, A=0, B=1), _run(4, A=1, B=1)]
    matrix = DesignMatrix(runs=runs, factor_names=["A", "B"], operation="full_factorial")
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar(name="y")],
                    block_count=1, test_script="", operation="full_factorial",
                    processed_directory="", out_directory="", runner=RunnerConfig())
    rdir = tmp_path / "r"
    rdir.mkdir()
    for rid, v in {1: 1.0, 2: 4.0, 3: 2.0, 4: 9.0}.items():
        (rdir / f"run_{rid}.json").write_text(json.dumps({"y": v}))
    ra = analyze(matrix, cfg, results_dir=str(rdir), no_plots=True).results_by_response["y"]
    assert ra.anova_table.error_method == "lenth"
    assert ra.achieved_power is None


# ---------------------------------------------------------------------------
# doe power (CLI)
# ---------------------------------------------------------------------------

def _cli(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def _cli_fails(monkeypatch, capsys, argv):
    """Run a doe command that must refuse: exit 1, message on stderr (DOE-016)."""
    with pytest.raises(SystemExit) as exc:
        _cli(monkeypatch, argv)
    assert exc.value.code == 1
    captured = capsys.readouterr()
    return captured.out, captured.err


def _config(tmp_path, factors, out_dir, **settings):
    cfg = {"factors": factors, "responses": [{"name": "y", "optimize": "maximize"}],
           "settings": {"operation": "full_factorial", "block_count": 1,
                        "test_script": "", "out_directory": out_dir, **settings}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return str(path)


TWO_BY_TWO = [{"name": "A", "type": "continuous", "levels": ["1", "2"]},
              {"name": "B", "type": "continuous", "levels": ["10", "20"]}]


def _populate(cfg_path, out_dir, values):
    matrix = generate_design(load_config(cfg_path, strict=False))
    doe.cli._save_matrix(matrix, out_dir)
    for run in matrix.runs:
        v = values(run)
        if v is not None:
            with open(os.path.join(out_dir, f"run_{run.run_id}.json"), "w") as fh:
                json.dump({"y": v}, fh)
    return matrix


def test_cli_saturated_design_says_cannot_compute(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, [{"name": "A", "type": "continuous", "levels": ["1", "2"]}], out_dir)
    # Two runs, one factor: 2 - 1 - 1 = 0 error df.  Old code used df 1.
    _populate(cfg, out_dir, lambda r: None)
    out, err = _cli_fails(monkeypatch, capsys,
                          ["power", "--config", cfg, "--sigma", "1.0", "--delta", "2.0"])
    assert "Error: Cannot compute power: 2 runs leave no error degrees of freedom" in err
    assert "Power Analysis" not in out


def test_cli_rejects_non_positive_sigma(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, TWO_BY_TWO, out_dir)
    _populate(cfg, out_dir, lambda r: None)
    _, err = _cli_fails(monkeypatch, capsys, ["power", "--config", cfg, "--sigma", "0"])
    assert "Error: --sigma must be greater than zero" in err


def test_cli_zero_estimate_is_unusable(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, TWO_BY_TWO, out_dir)
    # Exactly additive results: the main-effects residual is zero.
    _populate(cfg, out_dir, lambda r: float(r.factor_values["A"]) + float(r.factor_values["B"]))
    out, err = _cli_fails(monkeypatch, capsys,
                          ["power", "--config", cfg, "--results-dir", out_dir])
    assert "is zero, which is unusable" in err
    assert "Power Analysis" not in out


def test_cli_no_df_for_estimate(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, TWO_BY_TWO, out_dir)
    matrix = _populate(cfg, out_dir, lambda r: float(r.run_id))
    os.remove(os.path.join(out_dir, f"run_{matrix.runs[-1].run_id}.json"))
    _, err = _cli_fails(monkeypatch, capsys,
                        ["power", "--config", cfg, "--results-dir", out_dir, "--partial"])
    assert "Cannot estimate sigma from the results for 'y'" in err


def test_cli_pure_error_estimate(tmp_path, monkeypatch, capsys):
    # Strong curvature at the centre: a fitted model would call it noise,
    # but three centre replicates give pure error 1.0 on 2 df.
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, TWO_BY_TWO, out_dir, replicate_center=3)
    centre = iter([99.0, 100.0, 101.0])

    def value(run):
        if run.factor_values["A"] not in ("1", "2"):
            return next(centre)
        return float(run.run_id)

    _populate(cfg, out_dir, value)
    _cli(monkeypatch, ["power", "--config", cfg, "--results-dir", out_dir])
    out = capsys.readouterr().out
    assert "Estimated sigma from pure error (response 'y', 2 df): 1.0000" in out
    assert "Power Analysis" in out
