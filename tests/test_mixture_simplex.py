# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Mixture designs stay on the simplex (shared_tools DOE-013).

``doe optimize`` searches only where every component is >= 0 and the
proportions add to 1, with the Scheffé model; ``doe analyze`` prints no
unconstrained stationary point, ANOVA or achieved power for a mixture; and
``doe predict`` uses the Scheffé model's residual degrees of freedom.
"""

from __future__ import annotations

import json
import sys
from itertools import combinations

import numpy as np
import pytest

import doe.cli
from doe.analysis import analyze
from doe.design import generate_design
from doe.mixture import (
    ScheffeModel, ScheffeTerm, fit_scheffe, optimize_on_simplex, proportions,
    scheffe_form, scheffe_labels,
)
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor, ResponseVar
from doe.optimize import _lattice_steps, _simplex_lattice, recommend
from doe.predict import Predictor


def _components(names, levels=("0", "1")):
    return [Factor(name=n, levels=list(levels), type="continuous") for n in names]


def _model(names, coefficients, form="quadratic"):
    labels = scheffe_labels(list(names), form)
    assert len(labels) == len(coefficients)
    return ScheffeModel(
        response_name="y", model_form=form, component_names=list(names),
        n_observations=10, n_parameters=len(labels), r_squared=1.0,
        adj_r_squared=1.0, residual_ms=0.0,
        terms=[ScheffeTerm(label, float(c)) for label, c in zip(labels, coefficients)],
    )


# ---------------------------------------------------------------------------
# The optimiser, against optima worked out by hand
# ---------------------------------------------------------------------------

def test_two_component_optimum_on_an_edge_is_the_analytic_one():
    # y = 10a + 20b + 40ab with b = 1 - a: y = 20 + 30a - 40a², so dy/da = 0
    # at a = 3/8, where y = 20 + 90/8 - 40·9/64 = 25.625.
    opt = optimize_on_simplex(_model("ab", [10, 20, 40]), _components("ab"))
    assert opt.proportions == pytest.approx([0.375, 0.625])
    assert opt.predicted_value == pytest.approx(25.625)


def test_minimise_finds_the_lowest_vertex():
    opt = optimize_on_simplex(_model("ab", [10, 20, 40]), _components("ab"), "minimize")
    assert opt.proportions == pytest.approx([1.0, 0.0])
    assert opt.predicted_value == pytest.approx(10.0)


def test_three_component_interior_optimum_is_the_centroid():
    # y = Σ x_i + 4 Σ_{i<j} x_i x_j: on the simplex Σ x_i x_j is largest at
    # the centroid, 3 · 1/9, so the maximum is 1 + 4/3 at (1/3, 1/3, 1/3).
    opt = optimize_on_simplex(_model("abc", [1, 1, 1, 4, 4, 4]), _components("abc"))
    assert opt.proportions == pytest.approx([1 / 3] * 3)
    assert opt.predicted_value == pytest.approx(7 / 3)


def test_stationary_point_outside_a_face_is_not_taken():
    # y = 10a + 20b - 4ab: its stationary point along a + b = 1 is at
    # a = 2.25, off the edge; the maximum is the vertex b = 1.
    opt = optimize_on_simplex(_model("ab", [10, 20, -4]), _components("ab"))
    assert opt.proportions == pytest.approx([0.0, 1.0])
    assert opt.predicted_value == pytest.approx(20.0)


def test_linear_model_optimum_is_a_vertex():
    # The linear form is flat along every face, whose systems are singular.
    opt = optimize_on_simplex(_model("abc", [5, 9, 7], "linear"), _components("abc"))
    assert opt.proportions == pytest.approx([0.0, 1.0, 0.0])
    assert opt.predicted_value == pytest.approx(9.0)


def test_percent_components_are_mapped_through_their_levels():
    # Levels 0 and 100: the same blend as the first test, in percent, with
    # coefficients per percent (a fit on the raw values gives those).
    model = _model("ab", [0.10, 0.20, 0.0040])
    opt = optimize_on_simplex(model, _components("ab", ("0", "100")))
    assert opt.proportions == pytest.approx([0.375, 0.625])
    assert opt.settings == pytest.approx({"a": 37.5, "b": 62.5})
    assert opt.predicted_value == pytest.approx(25.625)


def test_optimum_beats_every_point_of_a_fine_lattice():
    rng = np.random.default_rng(13)
    names = "abcd"
    for _ in range(20):
        model = _model(names, rng.normal(0, 10, size=10))
        opt = optimize_on_simplex(model, _components(names))
        p = np.array(opt.proportions)
        assert p.min() >= 0.0 and p.sum() == pytest.approx(1.0)
        beta = np.array([t.coefficient for t in model.terms])
        best = -np.inf
        for steps in _simplex_lattice(4, 20):
            x = np.array(steps) / 20
            row = list(x) + [x[i] * x[j] for i, j in combinations(range(4), 2)]
            best = max(best, float(np.dot(row, beta)))
        assert opt.predicted_value >= best - 1e-9


def test_lattice_helpers():
    assert sorted(_simplex_lattice(3, 2)) == sorted(
        [(2, 0, 0), (0, 2, 0), (0, 0, 2), (1, 1, 0), (1, 0, 1), (0, 1, 1)])
    assert _lattice_steps(2) == 100
    assert _lattice_steps(4) == 47  # C(50, 3) = 19600, C(51, 3) = 20825
    assert scheffe_form(3, 7) == "quadratic"
    assert scheffe_form(3, 6) == "linear"
    assert proportions([25.0, 75.0], _components("ab", ("0", "100"))) == pytest.approx([0.25, 0.75])


@pytest.mark.parametrize("r2, start", [
    (0.95, "Excellent"), (0.8, "Good"), (0.6, "Moderate"), (0.2, "Weak")])
def test_fit_quality_words(r2, start):
    from doe.optimize import model_quality
    assert model_quality(r2).startswith(start)


def test_mixture_quality_reports_scheffe_lack_of_fit():
    # Replicated vertices and midpoint, fitted with the linear form: the
    # midpoint sits far above the line while replicates agree closely, so
    # the lack-of-fit test is significant and the verdict says so (DOE-012's
    # rule applied to the Scheffé model).
    from doe.optimize import model_quality, scheffe_lack_of_fit_p
    points = [("1", "0"), ("1", "0"), ("0", "1"), ("0", "1"),
              ("0.5", "0.5"), ("0.5", "0.5")]
    values = [10.0, 10.1, 20.0, 20.1, 30.0, 30.1]
    runs = [ExperimentRun(i, 1, {"a": a, "b": b}) for i, (a, b) in enumerate(points, 1)]
    responses = dict(enumerate(values, 1))
    model = fit_scheffe(runs, responses, ["a", "b"], model_form="linear")
    assert model is not None
    p = scheffe_lack_of_fit_p(model, runs, responses, ["a", "b"])
    assert p is not None and p < 0.05
    assert model_quality(model.r_squared, p).startswith("Significant lack of fit")
    # No replicates: no test.
    assert scheffe_lack_of_fit_p(model, runs[::2], responses, ["a", "b"]) is None


def test_saturated_fit_lists_its_coefficients():
    runs = [ExperimentRun(i, 1, {"a": a, "b": b})
            for i, (a, b) in enumerate([("1", "0"), ("0", "1")], 1)]
    model = fit_scheffe(runs, {1: 4.0, 2: 6.0}, ["a", "b"], model_form="linear")
    assert model is not None and model.notes
    assert [(t.label, t.coefficient) for t in model.terms] == [
        ("a", pytest.approx(4.0)), ("b", pytest.approx(6.0))]


# ---------------------------------------------------------------------------
# doe analyze
# ---------------------------------------------------------------------------

def _truth(a: float, b: float, c: float) -> float:
    return 10 * a + 20 * b + 30 * c + 40 * a * b - 20 * b * c


def _lattice_matrix(m=4):
    """The {3, m} simplex lattice as a mixture design, with a response from
    ``_truth`` plus a small fixed wobble."""
    runs, results = [], {}
    for i, steps in enumerate(_simplex_lattice(3, m), 1):
        a, b, c = (s / m for s in steps)
        runs.append(ExperimentRun(i, 1, {"a": f"{a:.6g}", "b": f"{b:.6g}", "c": f"{c:.6g}"}))
        results[i] = _truth(a, b, c) + 0.3 * ((-1) ** i) * (i % 3)
    return DesignMatrix(runs=runs, factor_names=["a", "b", "c"],
                        operation="mixture_simplex_lattice"), results


def _cfg(operation="mixture_simplex_lattice", responses=None, levels=("0", "1")):
    return DOEConfig(
        factors=_components("abc", levels), fixed_factors={},
        responses=responses or [ResponseVar(name="y", optimize="maximize")],
        block_count=1, test_script="", operation=operation,
        processed_directory="", out_directory="",
    )


def _write(rdir, results):
    rdir.mkdir(parents=True, exist_ok=True)
    for run_id, data in results.items():
        (rdir / f"run_{run_id}.json").write_text(json.dumps(data))


def test_analyze_mixture_has_no_stationary_point_anova_or_power(tmp_path, capsys):
    matrix, results = _lattice_matrix()
    _write(tmp_path / "r", {k: {"y": v} for k, v in results.items()})
    report = analyze(matrix, _cfg(), results_dir=str(tmp_path / "r"), no_plots=True)
    ra = report.results_by_response["y"]
    assert ra.stationary_point is None
    assert ra.anova_table is None
    assert ra.achieved_power is None
    assert ra.scheffe_model is not None and ra.scheffe_model.model_form == "quadratic"
    doe.cli._print_report(report)
    out = capsys.readouterr().out
    assert "Stationary Point" not in out
    assert "ANOVA Table" not in out
    assert "Achieved Power" not in out
    assert "Scheffé Canonical (quadratic)" in out


def test_analyze_same_runs_as_a_box_still_has_them(tmp_path):
    # The same runs under a non-mixture operation keep the ordinary sections:
    # the change is for mixtures only.
    matrix, results = _lattice_matrix()
    matrix.operation = "latin_hypercube"
    _write(tmp_path / "r", {k: {"y": v} for k, v in results.items()})
    report = analyze(matrix, _cfg("latin_hypercube"), results_dir=str(tmp_path / "r"),
                     no_plots=True)
    ra = report.results_by_response["y"]
    assert ra.stationary_point is not None
    assert ra.anova_table is not None


# ---------------------------------------------------------------------------
# doe optimize
# ---------------------------------------------------------------------------

def test_recommend_mixture_optimum_is_on_the_simplex(tmp_path, capsys):
    matrix, results = _lattice_matrix()
    _write(tmp_path / "r", {k: {"y": v} for k, v in results.items()})
    recommend(matrix, _cfg(), results_dir=str(tmp_path / "r"))
    out = capsys.readouterr().out
    assert "Scheffé model (quadratic" in out
    assert "Mixture optimum" in out
    assert "Surface optimum" not in out and "RSM Model" not in out
    shares = [float(line.split("proportion ")[1].rstrip(")"))
              for line in out.splitlines() if "(proportion " in line]
    assert len(shares) == 3
    assert min(shares) >= 0.0 and sum(shares) == pytest.approx(1.0, abs=1e-3)
    # The fitted model's own optimum, which the truth's is close to: along
    # c = 0, y = 10a + 20(1 - a) + 40a(1 - a) peaks at a = 3/8, y = 25.625,
    # but the c vertex (30) is higher still.
    assert shares[2] == pytest.approx(1.0, abs=0.02)
    assert "Model quality: Excellent fit" in out


def test_recommend_mixture_saturated_and_unfittable(tmp_path, capsys):
    runs = [ExperimentRun(1, 1, {"a": "1", "b": "0", "c": "0"}),
            ExperimentRun(2, 1, {"a": "0", "b": "1", "c": "0"}),
            ExperimentRun(3, 1, {"a": "0", "b": "0", "c": "1"})]
    matrix = DesignMatrix(runs=runs, factor_names=["a", "b", "c"],
                          operation="mixture_simplex_lattice")
    _write(tmp_path / "r", {1: {"y": 1.0}, 2: {"y": 5.0}, 3: {"y": 3.0}})
    recommend(matrix, _cfg(), results_dir=str(tmp_path / "r"))
    out = capsys.readouterr().out
    assert "saturated" in out and "Model quality" not in out
    assert "b = 1   (proportion 1.0000)" in out

    runs[0].factor_values["a"] = "lots"
    recommend(matrix, _cfg(), results_dir=str(tmp_path / "r"))
    assert "No Scheffé model could be fitted" in capsys.readouterr().out


def _two_responses(tmp_path, bounds=None, second="minimize", constant=False):
    matrix, results = _lattice_matrix()
    data = {k: {"y": v, "z": 5.0 if constant else 40.0 - v} for k, v in results.items()}
    _write(tmp_path / "r", data)
    responses = [ResponseVar(name="y", optimize="maximize", unit="g", bounds=bounds),
                 ResponseVar(name="z", optimize=second)]
    return matrix, _cfg(responses=responses)


def test_multi_objective_mixture_searches_the_simplex(tmp_path, capsys):
    from doe.optimize import multi_objective
    matrix, cfg = _two_responses(tmp_path)
    multi_objective(matrix, cfg, results_dir=str(tmp_path / "r"))
    out = capsys.readouterr().out
    assert "MULTI-OBJECTIVE OPTIMIZATION (mixture)" in out
    assert "simplex lattice of step 1/100" in out
    shares = [float(line.split("proportion ")[1].rstrip(")"))
              for line in out.splitlines() if "(proportion " in line]
    assert min(shares) >= 0.0 and sum(shares) == pytest.approx(1.0, abs=1e-3)
    assert "y: R² = " in out and "(Scheffé quadratic)" in out
    assert " g " in out  # the unit


def test_multi_objective_mixture_bounds_and_flat_response(tmp_path, capsys):
    from doe.optimize import multi_objective
    # y's bounds above anything it reaches: every d_y is 0, so D is 0; z is
    # constant, so its auto bounds meet and its d is 1.
    matrix, cfg = _two_responses(tmp_path, bounds=[100.0, 200.0], second="maximize",
                                 constant=True)
    multi_objective(matrix, cfg, results_dir=str(tmp_path / "r"))
    out = capsys.readouterr().out
    assert "Overall desirability: D = 0.0000" in out


def test_multi_objective_mixture_needs_two_fitted_responses(tmp_path, capsys):
    from doe.optimize import multi_objective
    matrix, cfg = _two_responses(tmp_path)
    for run in matrix.runs:
        run.factor_values["a"] = "x"  # no Scheffé fit for either response
    multi_objective(matrix, cfg, results_dir=str(tmp_path / "r"))
    out = capsys.readouterr().out
    assert "no Scheffé model for response 'y'" in out
    assert "Not enough responses with data" in out


def test_multi_objective_mixture_saturated_quality(tmp_path, capsys):
    from doe.optimize import multi_objective
    runs = [ExperimentRun(1, 1, {"a": "1", "b": "0", "c": "0"}),
            ExperimentRun(2, 1, {"a": "0", "b": "1", "c": "0"}),
            ExperimentRun(3, 1, {"a": "0", "b": "0", "c": "1"})]
    matrix = DesignMatrix(runs=runs, factor_names=["a", "b", "c"],
                          operation="mixture_simplex_centroid")
    _write(tmp_path / "r", {1: {"y": 1.0, "z": 3.0}, 2: {"y": 5.0, "z": 2.0},
                            3: {"y": 3.0, "z": 1.0}})
    cfg = _cfg("mixture_simplex_centroid",
               responses=[ResponseVar(name="y"), ResponseVar(name="z", optimize="minimize")])
    multi_objective(matrix, cfg, results_dir=str(tmp_path / "r"))
    assert "y: saturated (Scheffé linear)" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# The command line: optimize --steepest, predict
# ---------------------------------------------------------------------------

def _experiment(tmp_path, levels=("0", "1")):
    """A simplex-centroid config over three components, with results."""
    cfg_dict = {
        "factors": [{"name": n, "type": "continuous", "levels": list(levels)} for n in "abc"],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "mixture_simplex_centroid", "block_count": 1,
                     "test_script": "", "out_directory": str(tmp_path / "results")},
    }
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(cfg_dict))
    cfg = doe.cli.load_config(str(cfg_path))
    matrix = generate_design(cfg, seed=1)
    doe.cli._save_matrix(matrix, str(tmp_path / "results"))
    span = float(levels[1]) - float(levels[0])
    for i, run in enumerate(matrix.runs):
        a, b, c = ((float(run.factor_values[n]) - float(levels[0])) / span for n in "abc")
        value = _truth(a, b, c) + 0.5 * (-1) ** i
        (tmp_path / "results" / f"run_{run.run_id}.json").write_text(json.dumps({"y": value}))
    return str(cfg_path), cfg, matrix


def _cli(monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    try:
        doe.cli.main()
        status = 0
    except SystemExit as exc:
        status = exc.code
    out, err = capsys.readouterr()
    return status, out, err


def test_steepest_is_refused_for_a_mixture(tmp_path, monkeypatch, capsys):
    cfg, _, _ = _experiment(tmp_path)
    status, out, err = _cli(monkeypatch, capsys, ["optimize", "--config", cfg, "--steepest"])
    # A refusal (DOE-029): exit status 1, the reason on stderr.
    assert status == 1, err
    assert "Error: steepest ascent is not defined for a mixture design" in err
    assert "Predicted" not in out


def test_predict_uses_the_scheffe_degrees_of_freedom(tmp_path, monkeypatch, capsys):
    cfg_path, cfg, matrix = _experiment(tmp_path, ("0", "100"))
    # Seven runs, six Scheffé quadratic terms: one residual degree of freedom.
    status, out, err = _cli(monkeypatch, capsys, [
        "predict", "--config", cfg_path, "--at", "a=37.5,b=62.5,c=0",
        "--at", "a=50,b=50,c=50", "--json"])
    assert status == 0, err
    data = json.loads(out)
    assert data["model"] == "Scheffé quadratic"
    assert data["residual_df"] == 1
    assert data["terms"] == ["a", "b", "c", "a*b", "a*c", "b*c"]
    inside, outside = data["points"]
    assert inside["extrapolation"] is False
    assert inside["notes"] == []  # no "takes whole numbers": proportions are never rounded
    assert outside["extrapolation"] is True
    assert "add to 1.5, not 1" in outside["notes"][0]


def test_predictor_matches_the_scheffe_fit(tmp_path):
    _, cfg, matrix = _experiment(tmp_path)
    values = {}
    for run in matrix.runs:
        values[run.run_id] = json.loads(
            (tmp_path / "results" / f"run_{run.run_id}.json").read_text())["y"]
    predictor = Predictor(matrix.runs, values, matrix.factor_names, cfg.factors,
                          operation=cfg.operation)
    model = fit_scheffe(matrix.runs, values, matrix.factor_names, model_form="quadratic")
    assert model is not None
    assert predictor.residual_df == model.n_observations - model.n_parameters
    assert predictor.residual_sd ** 2 == pytest.approx(model.residual_ms)
    p = predictor.predict({"a": 0.2, "b": 0.3, "c": 0.5}, 0.95)
    expected = sum(t.coefficient * v for t, v in zip(
        model.terms, [0.2, 0.3, 0.5, 0.06, 0.1, 0.15]))
    assert p.predicted == pytest.approx(expected)


# ---------------------------------------------------------------------------
# doe report (HTML)
# ---------------------------------------------------------------------------

def test_html_report_shows_the_scheffe_model_and_simplex_optimum(tmp_path):
    from doe.report import generate_report
    matrix, results = _lattice_matrix()
    _write(tmp_path / "r", {k: {"y": v} for k, v in results.items()})
    cfg = _cfg()
    cfg.processed_directory = str(tmp_path / "r")
    # A surface plot left by an older run is not picked up for a mixture.
    (tmp_path / "r" / "rsm_y_a_vs_b.png").write_bytes(b"\x89PNG stale")
    out = generate_report(matrix, cfg, results_dir=str(tmp_path / "r"),
                          output_path=str(tmp_path / "report.html"))
    page = (tmp_path / "report.html").read_text()
    assert out == str(tmp_path / "report.html")
    section = page[page.index('id="optimization-'):]
    assert "Scheff&eacute; Model (quadratic, R&sup2; = " in section
    assert "Mixture Optimum" in section and "(proportion " in section
    assert "RSM Model" not in section and "Factor Importance" not in section
    assert "Excellent fit" in section
    assert "a vs b" not in page  # no RSM surface image
    # analyze drew no surface plot of its own for the mixture
    assert sorted(p.name for p in (tmp_path / "r").glob("rsm_*.png")) == ["rsm_y_a_vs_b.png"]


def test_html_report_mixture_records(tmp_path):
    from doe.report import _build_optimization, _run_optimization
    runs = [ExperimentRun(1, 1, {"a": "1", "b": "0", "c": "0"}),
            ExperimentRun(2, 1, {"a": "0", "b": "1", "c": "0"}),
            ExperimentRun(3, 1, {"a": "0", "b": "0", "c": "1"})]
    matrix = DesignMatrix(runs=runs, factor_names=["a", "b", "c"],
                          operation="mixture_simplex_lattice")
    _write(tmp_path / "r", {1: {"y": 1.0}, 2: {"y": 5.0}, 3: {"y": 3.0}})
    cfg = _cfg()
    (rec,) = _run_optimization(matrix, cfg, str(tmp_path / "r"))
    mix = rec["mixture"]
    assert mix is not None and mix["fitted"] and mix["saturated"]
    assert mix["proportions"] == pytest.approx({"a": 0.0, "b": 1.0, "c": 0.0})
    assert mix["quality"] == ""
    page = _build_optimization([rec], cfg)
    assert "saturated: no run is left to judge the fit" in page
    assert "fit —" not in page

    runs[0].factor_values["a"] = "lots"
    (rec,) = _run_optimization(matrix, cfg, str(tmp_path / "r"))
    assert rec["mixture"] is not None and not rec["mixture"]["fitted"]
    assert "No Scheff&eacute; model could be fitted" in _build_optimization([rec], cfg)


def test_non_mixture_report_record_has_no_mixture_part(tmp_path):
    from doe.report import _run_optimization
    matrix, results = _lattice_matrix()
    matrix.operation = "latin_hypercube"
    _write(tmp_path / "r", {k: {"y": v} for k, v in results.items()})
    (rec,) = _run_optimization(matrix, _cfg("latin_hypercube"), str(tmp_path / "r"))
    assert rec["mixture"] is None and "linear_coeffs" in rec
