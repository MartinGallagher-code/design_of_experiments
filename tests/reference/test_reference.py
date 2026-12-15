# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-030: doehelper's statistics against published and reference results.

Each data set in ``tests/reference/data/`` holds the data, the book (or
NIST page) it comes from, and the values printed there (``published`` or
``certified``). ``tests/reference/r_values.json`` holds the same quantities
computed by R (rsm, pwr, FrF2, DoE.base) with ``tests/reference/r/reference.R``,
so CI never needs R. ``docs/validation.md`` lists what is checked against
what, and every convention in which doehelper differs from a book.

Published values are compared to the precision they are printed with; R
values to 1e-9 relative.
"""

from __future__ import annotations

import json
import math
import os
import sys
from decimal import Decimal
from itertools import combinations
from pathlib import Path

import numpy as np
import pytest

import doe.cli
from doe.analysis import analyze, lenth_analysis
from doe.design import _fractional_factorial_matrix
from doe.models import (
    DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar, RunnerConfig,
)
from doe.power import mde_for_factor, power_for_factor
from doe.rsm import fit_rsm

HERE = Path(__file__).parent
R = json.loads((HERE / "r_values.json").read_text())
REL = 1e-9


def _load(name: str) -> dict:
    return json.loads((HERE / "data" / f"{name}.json").read_text())


def _published_tol(value: float) -> float:
    """Half a unit in the last printed digit of *value* (as it is written
    in the data file), so a published figure is matched to its precision."""
    exp = Decimal(repr(value)).as_tuple().exponent
    assert isinstance(exp, int)
    return 0.5 * 10.0 ** exp + 1e-12


def _close_published(got: float, published: float, tol: float | None = None) -> None:
    assert got == pytest.approx(published, abs=tol or _published_tol(published))


def _close_r(got: float, expected: float, rel: float = REL) -> None:
    assert got == pytest.approx(expected, rel=rel, abs=1e-12)


def _runs(ds: dict) -> tuple[list[ExperimentRun], dict[int, float], list[Factor]]:
    factors = [Factor(**f) for f in ds["factors"]]
    names = [f.name for f in factors]
    cols = ds["columns"]
    runs, y = [], {}
    for i, row in enumerate(ds["rows"], 1):
        rec = dict(zip(cols, row))
        runs.append(ExperimentRun(
            run_id=i, block_id=int(rec.get("block", 1)),
            factor_values={n: str(rec[n]) for n in names},
            whole_plot_id=int(rec.get("whole_plot", 0)),
        ))
        y[i] = float(rec["y"])
    return runs, y, factors


def _analyze(ds: dict, tmp_path):
    runs, y, factors = _runs(ds)
    rdir = tmp_path / ds["id"]
    rdir.mkdir()
    for rid, v in y.items():
        (rdir / f"run_{rid}.json").write_text(json.dumps({"y": v}))
    matrix = DesignMatrix(runs=runs, factor_names=[f.name for f in factors],
                          operation=ds["operation"])
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar(name="y")],
                    block_count=1, test_script="", operation=ds["operation"],
                    processed_directory="", out_directory="", runner=RunnerConfig())
    return analyze(matrix, cfg, results_dir=str(rdir), no_plots=True)


def _effects(ra) -> dict[str, float]:
    out = {e.factor_name: e.main_effect for e in ra.effects}
    out.update({f"{i.factor_a}*{i.factor_b}": i.interaction_effect for i in ra.interactions})
    return out


def _anova(ra) -> dict:
    t = ra.anova_table
    rows = {r.source: r for r in t.rows}
    for r in (t.error_row, t.total_row, t.lack_of_fit_row, t.pure_error_row):
        if r is not None:
            rows.setdefault(r.source, r)
    return rows


# ---------------------------------------------------------------------------
# One-factor ANOVA: Montgomery Example 3.1 and NIST StRD
# ---------------------------------------------------------------------------

def test_montgomery_ex3_1_oneway_anova(tmp_path):
    ds = _load("montgomery_ex3_1_etch_oneway")
    rows = _anova(_analyze(ds, tmp_path).results_by_response["y"])
    pub, r = ds["published"]["anova"], R[ds["id"]]
    assert rows["power"].df == pub["power"]["df"]
    _close_published(rows["power"].ss, pub["power"]["ss"])
    _close_published(rows["power"].f_value, pub["power"]["f"])
    _close_published(rows["Error"].ss, pub["Error"]["ss"])
    assert rows["Error"].df == pub["Error"]["df"]
    _close_published(rows["Total"].ss, pub["Total"]["ss"])
    _close_r(rows["power"].ss, r["between"]["ss"])
    _close_r(rows["power"].f_value, r["between"]["f"])
    _close_r(rows["power"].p_value, r["between"]["p"], rel=1e-6)
    _close_r(rows["Error"].ss, r["within"]["ss"])


def _lre(got: float, certified: float) -> float:
    """Log relative error: the number of correct significant digits."""
    if got == certified:
        return 15.0
    return -math.log10(abs(got - certified) / abs(certified))


# The digits doehelper must get right. Higher-difficulty SmLs07 stores
# 1e12 + 0.4: a double holds that to about 1e-4, so no double-precision
# program gets more than about 4 digits (R's lm gets 4.0 too).
STRD_MIN_LRE = {"sirstv": 12, "smls01": 13, "smls04": 9, "smls07": 3.5, "atmwtag": 9.5}


@pytest.mark.parametrize("name", sorted(STRD_MIN_LRE))
def test_nist_strd_anova(tmp_path, name):
    ds = _load(f"nist_strd_{name}")
    rows = _anova(_analyze(ds, tmp_path).results_by_response["y"])
    cert = ds["certified"]
    factor = ds["factors"][0]["name"]
    between, within = rows[factor], rows["Error"]
    assert between.df == cert["between"]["df"]
    assert within.df == cert["within"]["df"]
    need = STRD_MIN_LRE[name]
    assert _lre(between.ss, float(cert["between"]["ss"])) >= need
    assert _lre(between.ms, float(cert["between"]["ms"])) >= need
    assert _lre(within.ss, float(cert["within"]["ss"])) >= need
    assert _lre(within.ms, float(cert["within"]["ms"])) >= need
    assert _lre(between.f_value, float(cert["between"]["f"])) >= need
    # No worse than R by more than a digit.
    r = R[ds["id"]]
    assert (_lre(between.ss, float(cert["between"]["ss"]))
            >= _lre(r["between"]["ss"], float(cert["between"]["ss"])) - 1)


# ---------------------------------------------------------------------------
# Two-level factorials
# ---------------------------------------------------------------------------

def test_montgomery_ex6_1_effects_and_anova(tmp_path):
    ds = _load("montgomery_ex6_1_plasma_etch")
    ra = _analyze(ds, tmp_path).results_by_response["y"]
    pub, r = ds["published"], R[ds["id"]]
    effects = _effects(ra)
    for term, value in pub["effects"].items():
        if term.count("*") < 2:  # doehelper reports main effects and 2FIs
            _close_published(effects[term], value)
            _close_r(effects[term], r["effects"][term])
    rows = _anova(ra)
    for term, row in pub["anova"].items():
        # The three-factor interaction is outside doehelper's model (main
        # effects and 2FIs): it is the Lack of Fit row (docs/validation.md).
        got = rows["Lack of Fit" if term == "A*B*C" else term]
        assert got.df == row["df"]
        _close_published(got.ss, row["ss"])
        if "f" in row:
            _close_published(got.f_value, row["f"])
            ref = r["anova"][term.replace("*", ":")]
            _close_r(got.f_value, ref["f"])
            _close_r(got.p_value, ref["p"], rel=1e-6)
    # The effect's standard error, 2 * sqrt(MS_E / (n 2^k)).
    se = 2 * math.sqrt(rows["Error"].ms / 16)
    assert all(e.std_error == pytest.approx(se) for e in ra.effects)


def test_montgomery_ex6_2_effects_anova_and_lenth(tmp_path):
    ds = _load("montgomery_ex6_2_filtration")
    ra = _analyze(ds, tmp_path).results_by_response["y"]
    pub, r = ds["published"], R[ds["id"]]
    effects = _effects(ra)
    for term, value in pub["effects"].items():
        if term.count("*") < 2:
            _close_published(effects[term], value)
            _close_r(effects[term], r["effects"][term])
    rows = _anova(ra)
    assert ra.anova_table.error_method == "pooled"
    for term, ref in r["anova"].items():
        got = rows["Error" if term == "Residuals" else term.replace(":", "*")]
        assert got.df == ref["df"]
        _close_r(got.ss, ref["ss"])
        if ref["f"] is not None:
            _close_r(got.f_value, ref["f"])
            _close_r(got.p_value, ref["p"], rel=1e-6)
    # Lenth's method on all fifteen effects (the full model is saturated).
    lenth = lenth_analysis(list(pub["effects"].items()))
    assert lenth is not None
    _close_r(lenth.pse, r["lenth"]["pse"])
    _close_r(lenth.df, r["lenth"]["df"])
    _close_r(lenth.margin_of_error, r["lenth"]["me"])
    _close_r(lenth.simultaneous_margin, r["lenth"]["sme"])
    active = {e.term for e in lenth.effects if e.active}
    assert active == {"A", "C", "D", "A*C", "A*D"}  # Montgomery's model


def test_montgomery_ex8_1_half_fraction(tmp_path):
    ds = _load("montgomery_ex8_1_half_fraction")
    rep = _analyze(ds, tmp_path)
    ra = rep.results_by_response["y"]
    pub, r = ds["published"], R[ds["id"]]
    effects = _effects(ra)
    for term, value in pub["effects"].items():
        _close_published(effects[term], value)
        _close_r(effects[term], r["effects"][term])
    alias = rep.alias_structure
    assert alias.resolution == pub["resolution"]
    twofi = {e.effect: dict(e.aliased_with) for e in alias.two_factor_interactions}
    for a, b in pub["aliases"].items():
        assert twofi[a][b] == pytest.approx(1.0)
    r_pairs = [sorted(p) for p in r["aliases"] if isinstance(p, list)]
    assert sorted([a.replace("*", ":"), b.replace("*", ":")]
                  for a, b in pub["aliases"].items()) == sorted(r_pairs)
    assert all(not e.aliased_with for e in alias.main_effects)
    # Saturated: Lenth's method on the seven estimable effects.
    t = ra.anova_table
    assert t.error_method == "lenth"
    assert sorted(t.aliased_terms) == ["B*C", "B*D", "C*D"]
    _close_r(t.lenth.pse, r["lenth"]["pse"])
    _close_r(t.lenth.df, r["lenth"]["df"])
    _close_r(t.lenth.margin_of_error, r["lenth"]["me"])
    _close_r(t.lenth.simultaneous_margin, r["lenth"]["sme"])
    judged = {e.term: e.effect for e in t.lenth.effects}
    for term, value in pub["effects"].items():
        _close_published(judged[term], value)


def test_bhh_pilot_plant_effects(tmp_path):
    ds = _load("bhh_pilot_plant")
    ra = _analyze(ds, tmp_path).results_by_response["y"]
    effects = _effects(ra)
    for term, value in ds["published"]["effects"].items():
        if term.count("*") < 2:
            _close_published(effects[term], value)
            _close_r(effects[term], R[ds["id"]]["effects"][term])


# ---------------------------------------------------------------------------
# Response surfaces
# ---------------------------------------------------------------------------

def test_montgomery_ex11_2_ccd(tmp_path):
    ds = _load("montgomery_ex11_2_ccd")
    ra = _analyze(ds, tmp_path).results_by_response["y"]
    pub, r = ds["published"], R[ds["id"]]
    runs, y, factors = _runs(ds)
    model = fit_rsm(runs, y, ["time", "temp"], factors, "quadratic")
    for term, value in pub["coefficients"].items():
        _close_published(model.coefficients[term], value)
        _close_r(model.coefficients[term], r["coefficients"][term])
    _close_r(model.r_squared, r["r_squared"])
    _close_r(model.adj_r_squared, r["adj_r_squared"])
    _close_r(model.diagnostics.press, r["press"])
    rows = _anova(ra)
    _close_r(rows["Lack of Fit"].ss, r["lack_of_fit"]["ss"])
    assert rows["Lack of Fit"].df == r["lack_of_fit"]["df"]
    _close_r(rows["Lack of Fit"].f_value, r["lack_of_fit"]["f"])
    _close_r(rows["Lack of Fit"].p_value, r["lack_of_fit"]["p"], rel=1e-6)
    _close_r(rows["Pure Error"].ss, r["pure_error"]["ss"])
    # The model sums of squares, grouped as rsm groups them.
    _close_r(rows["time"].ss + rows["temp"].ss, r["anova"]["FO(x1, x2)"]["ss"])
    _close_r(rows["time*temp"].ss, r["anova"]["TWI(x1, x2)"]["ss"])
    _close_r(rows["time^2"].ss + rows["temp^2"].ss, r["anova"]["PQ(x1, x2)"]["ss"])

    sp = ra.stationary_point
    spub, sr = pub["stationary_point"], r["stationary_point"]
    assert sp.nature == spub["nature"]
    assert sp.inside_design_region
    for f in ("time", "temp"):
        _close_published(sp.coded_location[f], spub["coded"][f])
        _close_r(sp.coded_location[f], sr["coded"][f], rel=1e-7)
    _close_published(sp.predicted_value, spub["predicted"])
    _close_r(sp.predicted_value, sr["predicted"], rel=1e-7)
    # doehelper reports the Hessian's eigenvalues, twice the canonical
    # form's lambda_i (docs/validation.md).
    half = sorted(v / 2 for v in sp.eigenvalues)
    for got, p, rr in zip(half, spub["canonical_eigenvalues"], sr["canonical_eigenvalues"]):
        _close_published(got, p)
        _close_r(got, rr, rel=1e-7)
    # The natural location is rounded to the factor's whole-number levels.
    for f in ("time", "temp"):
        assert float(sp.natural_location[f]) == round(spub["natural"][f])
        assert sr["natural"][f] == pytest.approx(spub["natural"][f], abs=0.005)


def test_rsm_chemreact_in_two_blocks(tmp_path):
    ds = _load("rsm_chemreact_blocked")
    ra = _analyze(ds, tmp_path).results_by_response["y"]
    pub, r = ds["published"]["stationary_point"], R[ds["id"]]
    runs, y, factors = _runs(ds)
    model = fit_rsm(runs, y, ["time", "temp"], factors, "quadratic")
    for term in ("time", "temp", "time*temp", "time^2", "temp^2"):
        _close_r(model.coefficients[term], r["coefficients"][term], rel=1e-7)
    # doehelper codes blocks as deviations from their mean, R as the
    # shift from the first block: two blocks differ by twice the former.
    _close_r(-2 * model.coefficients["Block[2]"], -r["coefficients"]["block2"], rel=1e-7)
    rows = _anova(ra)
    _close_r(rows["Lack of Fit"].ss, r["lack_of_fit"]["ss"], rel=1e-7)
    _close_r(rows["Pure Error"].ss, r["pure_error"]["ss"], rel=1e-7)
    sp = ra.stationary_point
    assert sp.nature == pub["nature"]
    for f in ("time", "temp"):
        _close_published(sp.coded_location[f], pub["coded"][f])
        _close_r(sp.coded_location[f], r["stationary_point"]["coded"][f], rel=1e-7)
        assert float(sp.natural_location[f]) == pub["natural"][f]
    half = sorted(v / 2 for v in sp.eigenvalues)
    for got, rr in zip(half, r["stationary_point"]["canonical_eigenvalues"]):
        _close_r(got, rr, rel=1e-7)


# ---------------------------------------------------------------------------
# Mixture
# ---------------------------------------------------------------------------

def test_montgomery_ex11_5_scheffe(tmp_path):
    ds = _load("montgomery_ex11_5_yarn")
    sm = _analyze(ds, tmp_path).results_by_response["y"].scheffe_model
    pub, r = ds["published"]["coefficients"], R[ds["id"]]
    assert sm.model_form == "quadratic"
    terms = {t.label: t for t in sm.terms}
    for term, value in pub.items():
        _close_published(terms[term].coefficient, value)
        _close_r(terms[term].coefficient, r["coefficients"][term])
        _close_r(terms[term].std_error, r["std_errors"][term])
    _close_r(sm.residual_ms, r["residual_ms"])
    _close_r(sm.r_squared, r["r_squared"])


# ---------------------------------------------------------------------------
# Split plot
# ---------------------------------------------------------------------------

def test_montgomery_sec14_4_split_plot(tmp_path):
    ds = _load("montgomery_sec14_4_split_plot")
    ra = _analyze(ds, tmp_path).results_by_response["y"]
    rows = _anova(ra)
    rows["pulp"] = rows["pulp (whole-plot)"]
    # The book prints these to two decimals, some cut rather than rounded
    # (77.555... as 77.55): matched to 0.01.
    for term, row in ds["published"]["anova"].items():
        assert rows[term].df == row["df"]
        _close_published(rows[term].ss, row["ss"], tol=0.01)
    for term, ref in R[ds["id"]]["anova"].items():
        assert rows[term].df == ref["df"]
        _close_r(rows[term].ss, ref["ss"])
        if ref["f"] is not None and term != "Block":
            _close_r(rows[term].f_value, ref["f"])
            _close_r(rows[term].p_value, ref["p"], rel=1e-6)
    # The whole-plot factor's power uses the whole-plot error.
    entry = next(e for e in ra.achieved_power.per_factor if e.factor_name == "pulp")
    assert entry.error_df == 4


# ---------------------------------------------------------------------------
# Power
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("case", R["power"], ids=lambda c: (
    f"k{c['levels']}-n{c['per_level']}-a{c['alpha']}"))
def test_power_against_pwr(case):
    """The least favourable arrangement of k means whose extremes are delta
    apart has Cohen's f = delta / (sigma sqrt(2k)): pwr.anova.test's power
    for that f is the power doehelper reports. Montgomery (Section 3.7.1)
    gives the same non-centrality, Phi^2 = n D^2 / (2 a sigma^2)."""
    k, n = case["levels"], case["per_level"]
    df_error = k * (n - 1)
    got = power_for_factor(k * n, k, df_error, case["delta"], case["sigma"], case["alpha"])
    _close_r(got, case["power"], rel=1e-7)
    if case["t_test_power"] is not None:
        _close_r(got, case["t_test_power"], rel=1e-7)
    mde = mde_for_factor(k * n, k, df_error, case["sigma"], 0.8, case["alpha"])
    # pwr solves for f with uniroot's default tolerance (about 1e-4), so
    # its MDE is the looser figure: doehelper's gives power 0.8 to 1e-6.
    assert mde == pytest.approx(case["mde_80"], rel=1e-4)
    assert power_for_factor(k * n, k, df_error, mde, case["sigma"], case["alpha"]) == (
        pytest.approx(0.8, abs=1e-6))


def test_power_cohen_exercise_8_1():
    """Cohen (1988), Exercise 8.1: four groups of 20, f = 0.28, alpha 0.05."""
    case = R["power"][-1]
    assert (case["levels"], case["per_level"]) == (4, 20)
    got = power_for_factor(80, 4, 76, 0.28 * math.sqrt(8), 1.0, 0.05)
    _close_published(got, 0.51)


# ---------------------------------------------------------------------------
# Alias structure and resolution
# ---------------------------------------------------------------------------

def _wlp(z: np.ndarray) -> list[int]:
    n, k = z.shape
    return [sum(1 for s in combinations(range(k), r)
                if abs(np.prod(z[:, list(s)], axis=1).sum()) == n)
            for r in range(1, 8)]


def _catalogue_cases():
    cases = []
    for k in range(4, 12):
        for res in (3, 4, 5):
            entries = sorted((e for e in R["catalogue"]
                              if e["factors"] == k and e["resolution"] >= res),
                             key=lambda e: e["runs"])
            if entries:
                cases.append((k, res, entries[0]))
    return cases


@pytest.mark.parametrize("k,res,entry", _catalogue_cases(),
                         ids=lambda v: str(v) if not isinstance(v, dict) else v["generators"]
                         if isinstance(v["generators"], str) else " ".join(v["generators"]))
def test_fraction_against_frf2_catalogue(k, res, entry):
    """The smallest fraction of at least the requested resolution has the
    runs, the resolution and the word-length pattern of FrF2's
    minimum-aberration catalogue design."""
    z = _fractional_factorial_matrix(k, res)
    assert len(z) == entry["runs"]
    wlp = _wlp(z)
    shortest = next(i + 1 for i, a in enumerate(wlp) if a)
    assert shortest == entry["resolution"]
    assert wlp == entry["wlp"]


# FrF2's minimum-aberration designs up to 128 runs and 32 factors, written by
# tests/reference/r/ma_catalogue.R (DOE-037).
CATALOGUE = json.loads((HERE / "frf2_catalogue.json").read_text())["catalogue"]


def _wlp_from_columns(z: np.ndarray, lengths: int) -> list[int]:
    """Word-length pattern of a regular fraction, counting words of up to
    *lengths* letters: each factor's column is matched to the product of
    base factors it equals (a bitmask), and a set of factors is a word when
    the bitmasks cancel."""
    n, f = z.shape
    k = n.bit_length() - 1
    masks = np.arange(n)
    products = np.ones((n, n))
    for i in range(k):
        products[:, (masks >> i) & 1 == 1] *= z[:, [i]]
    match = np.abs(products.T @ z) == n
    cols = [int(np.nonzero(match[:, j])[0][0]) for j in range(f)]
    counts = [0] * lengths
    level = {(): 0}
    for size in range(1, lengths + 1):
        nxt = {}
        for combo, acc in level.items():
            for j in range(combo[-1] + 1 if combo else 0, f):
                x = acc ^ cols[j]
                nxt[combo + (j,)] = x
                if x == 0:
                    counts[size - 1] += 1
        level = nxt
    return counts


def _extended_cases():
    cases = []
    for k in range(4, 33):
        for res in (3, 4, 5, 6, 7):
            entries = [e for e in CATALOGUE if e["factors"] == k and e["resolution"] >= res]
            if entries:
                e = min(entries, key=lambda e: e["runs"])
                if e["runs"] >= 64 or k > 11:
                    cases.append((k, res, e))
    return cases


@pytest.mark.parametrize("k,res,entry", _extended_cases(),
                         ids=lambda v: str(v) if not isinstance(v, dict) else f"{v['runs']}runs")
def test_fraction_is_minimum_aberration_to_128_runs(k, res, entry):
    """Beyond DOE-030's 4 to 11 factors: up to 32 factors and 128 runs at
    Resolution III to VII, the fraction has the runs and the word-length
    pattern of FrF2's minimum-aberration design."""
    z = _fractional_factorial_matrix(k, res)
    assert z.shape == (entry["runs"], k)
    lengths = min(len(entry["wlp"]), 7 if k <= 16 else 5)
    assert _wlp_from_columns(z, lengths) == entry["wlp"][:lengths]


def test_plackett_burman_12_partial_aliasing(tmp_path):
    """Each main effect of the 12-run Plackett-Burman design is correlated
    +-1/3 with every two-factor interaction not containing it."""
    from doe.design import generate_design
    from doe.aliasing import compute_alias_structure
    factors = [Factor(chr(65 + i), ["-1", "1"], "continuous") for i in range(11)]
    cfg = DOEConfig(factors=factors, fixed_factors={}, responses=[ResponseVar("y")],
                    block_count=1, test_script="", operation="plackett_burman",
                    processed_directory="", out_directory="", runner=RunnerConfig())
    alias = compute_alias_structure(generate_design(cfg, seed=1))
    assert R["pb12"]["main_effect_correlation"] == pytest.approx(0.0, abs=1e-12)
    for entry in alias.main_effects:
        partners = dict(entry.aliased_with)
        others = [f"{a}*{b}" for a, b in combinations([f.name for f in factors], 2)
                  if entry.effect not in (a, b)]
        assert len(partners) == len(others) == 45
        for p in others:
            assert partners[p] == pytest.approx(R["pb12"]["abs_correlation"])
        assert not any(p in partners for p in (f.name for f in factors))


# ---------------------------------------------------------------------------
# The same numbers through the command line
# ---------------------------------------------------------------------------

def test_cli_analyze_montgomery_ex6_2(tmp_path, monkeypatch, capsys):
    ds = _load("montgomery_ex6_2_filtration")
    out = tmp_path / "results"
    config = {"factors": ds["factors"], "responses": [{"name": "y", "optimize": "maximize"}],
              "settings": {"operation": "full_factorial", "block_count": 1,
                           "test_script": "", "out_directory": str(out)}}
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(config))
    monkeypatch.setattr(sys, "argv", ["doe", "generate", "--config", str(cfg_path),
                                      "--output", str(tmp_path / "run.sh"), "--seed", "3"])
    doe.cli.main()
    lookup = {tuple(row[:4]): row[4] for row in ds["rows"]}
    with open(out / "design_matrix.json") as fh:
        design = json.load(fh)
    for run in design["runs"]:
        key = tuple(run["factor_values"][n] for n in "ABCD")
        (out / f"run_{run['run_id']}.json").write_text(json.dumps({"y": lookup[key]}))
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["doe", "analyze", "--config", str(cfg_path), "--no-plots"])
    doe.cli.main()
    text = capsys.readouterr().out
    anova = text.split("=== ANOVA Table: y ===")[1].split("\n\n")[0]
    printed = {ln.split()[0]: ln.split()[1:] for ln in anova.splitlines()[2:]}
    r = R[ds["id"]]
    for term, ref in r["anova"].items():
        df, ss, ms, *rest = printed["Error" if term == "Residuals" else term.replace(":", "*")]
        assert int(df) == ref["df"]
        assert float(ss) == pytest.approx(ref["ss"], abs=5e-5)
        if ref["f"] is not None:
            assert float(rest[0]) == pytest.approx(ref["f"], abs=5e-4)
            assert float(rest[1]) == pytest.approx(ref["p"], abs=5e-5)
    effects = text.split("=== Main Effects: y ===")[1].split("\n\n")[0]
    for ln in effects.splitlines()[3:]:
        name, effect, se, _pct = ln.split()
        assert float(effect) == pytest.approx(r["effects"][name], abs=5e-5)
        # 2 sqrt(MS_E / 16), the residual on 5 df
        assert float(se) == pytest.approx(2 * math.sqrt(r["anova"]["Residuals"]["ss"] / 5 / 16),
                                          abs=5e-5)
    assert os.path.exists(out / "design_matrix.json")
