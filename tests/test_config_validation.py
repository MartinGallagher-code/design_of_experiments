# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-020: config.json validation.

Unknown keys warn with a 'did you mean' suggestion (an error with --strict),
factor types are checked, an RSM design refuses categorical factors, an
unknown adaptive strategy or response_name is an error, and every shipped
template loads cleanly.
"""

import json
import sys
from importlib.resources import files as pkg_files

import pytest

import doe.cli
import doe.config
from doe.adaptive import AdaptiveConfig, plan_next_batch
from doe.config import load_config
from doe.models import DesignMatrix, ExperimentRun


def _base():
    return {
        "factors": [
            {"name": "temp", "type": "continuous", "levels": ["10", "20"]},
            {"name": "mode", "type": "categorical", "levels": ["a", "b"]},
        ],
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial"},
    }


def _write(tmp_path, raw):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw))
    return str(path)


def _load(tmp_path, raw, **kw):
    return load_config(_write(tmp_path, raw), strict=False, **kw)


# ---------------------------------------------------------------------------
# Unknown keys
# ---------------------------------------------------------------------------

def _misspell(section, key, value):
    def edit(raw):
        if section == "top":
            raw[key] = value
        elif section == "factor":
            raw["factors"][0][key] = value
        elif section == "response":
            raw["responses"][0][key] = value
        else:
            raw.setdefault(section, {})[key] = value
    return edit


@pytest.mark.parametrize("section,key,value,expected", [
    ("settings", "operaton", "box_behnken",
     "unknown key 'operaton' in settings (did you mean 'operation'?)"),
    ("response", "optimise", "minimize",
     "unknown key 'optimise' in response 'y' (did you mean 'optimize'?)"),
    ("response", "objective", "minimize",
     "unknown key 'objective' in response 'y' (did you mean 'optimize'?)"),
    ("top", "fixed", {"a": "1"},
     "unknown key 'fixed' in top level (did you mean 'fixed_factors'?)"),
    ("top", "design", "box_behnken",
     "unknown key 'design' in top level (did you mean 'settings.operation'?)"),
    ("top", "block_count", 2,
     "unknown key 'block_count' in top level (did you mean 'settings.block_count'?)"),
    ("top", "respones", [],
     "unknown key 'respones' in top level (did you mean 'responses'?)"),
    ("factor", "unti", "C",
     "unknown key 'unti' in factor 'temp' (did you mean 'unit'?)"),
    ("runner", "arg-style", "env",
     "unknown key 'arg-style' in runner (did you mean 'arg_style'?)"),
    ("adaptive", "batchsize", 4,
     "unknown key 'batchsize' in adaptive (did you mean 'batch_size'?)"),
    ("settings", "replicates", 1,
     "unknown key 'replicates' in settings (did you mean 'replicate_center'?)"),
])
def test_unknown_key_warns_with_suggestion(tmp_path, capsys, section, key, value, expected):
    raw = _base()
    _misspell(section, key, value)(raw)
    cfg = _load(tmp_path, raw)
    out = capsys.readouterr().err
    assert f"Warning: {expected}; it is ignored." in out
    # The misspelt key changed nothing: the defaults stand.
    assert cfg.operation == "full_factorial"
    assert cfg.responses[0].optimize == "maximize"


def test_no_suggestion_when_nothing_is_close(tmp_path, capsys):
    raw = _base()
    raw["settings"]["zzzz"] = 1
    _load(tmp_path, raw)
    out = capsys.readouterr().err
    assert "unknown key 'zzzz' in settings; it is ignored." in out
    assert "did you mean" not in out


@pytest.mark.parametrize("section,key,value,expected", [
    ("settings", "operaton", "box_behnken", "did you mean 'operation'"),
    ("response", "optimise", "minimize", "did you mean 'optimize'"),
])
def test_strict_makes_unknown_keys_errors(tmp_path, capsys, section, key, value, expected):
    raw = _base()
    _misspell(section, key, value)(raw)
    with pytest.raises(ValueError, match=r"unknown keys \(--strict\)") as e:
        _load(tmp_path, raw, strict_keys=True)
    assert expected in str(e.value)
    assert capsys.readouterr().err == ""


def test_strict_reports_every_unknown_key(tmp_path):
    raw = _base()
    raw["settings"]["operaton"] = "x"
    raw["runner"] = {"timeout": 60}
    with pytest.raises(ValueError) as e:
        _load(tmp_path, raw, strict_keys=True)
    assert "'operaton'" in str(e.value) and "'timeout'" in str(e.value)


def test_module_default_follows_strict_keys(tmp_path, monkeypatch):
    raw = _base()
    raw["settings"]["operaton"] = "x"
    monkeypatch.setattr(doe.config, "STRICT_KEYS", True)
    with pytest.raises(ValueError, match="unknown keys"):
        _load(tmp_path, raw)
    # An explicit argument wins over the module default.
    _load(tmp_path, raw, strict_keys=False)


def test_comment_and_free_form_keys_are_silent(tmp_path, capsys):
    raw = _base()
    raw["_help"] = "a comment"
    raw["settings"]["_operation_options"] = "a | b"
    raw["factors"][0]["_note"] = "x"
    raw["responses"][0]["_why"] = "x"
    raw["metadata"] = {"name": "n", "author": "anyone", "version": "1"}
    raw["fixed_factors"] = {"stir": "200", "_note": "comment"}
    raw["constraints"] = []
    cfg = _load(tmp_path, raw, strict_keys=True)
    assert capsys.readouterr().err == ""
    # A comment inside fixed_factors is not passed to the test script.
    assert cfg.fixed_factors == {"stir": "200"}


def test_factor_also_fixed_still_warns(tmp_path, capsys):
    raw = _base()
    raw["fixed_factors"] = {"temp": "15"}
    _load(tmp_path, raw)
    assert "appear in both 'factors' and 'fixed_factors': temp" in capsys.readouterr().err


def test_legacy_forms_are_checked_without_labels(tmp_path, capsys):
    raw = _base()
    raw["factors"].append(["speed", "slow", "fast"])
    raw["responses"].append("z")
    raw["static_settings"] = ["--x=1"]
    _load(tmp_path, raw, strict_keys=True)
    assert capsys.readouterr().err == ""


def test_config_must_be_an_object(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("[1, 2]")
    with pytest.raises(ValueError, match="must hold a JSON object, not list"):
        load_config(str(path), strict=False)


# ---------------------------------------------------------------------------
# --strict on the command line
# ---------------------------------------------------------------------------

def _run_cli(monkeypatch, argv):
    monkeypatch.setattr(doe.config, "STRICT_KEYS", False)
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def test_cli_warns_without_strict(tmp_path, monkeypatch, capsys):
    raw = _base()
    raw["settings"]["operaton"] = "box_behnken"
    path = _write(tmp_path, raw)
    _run_cli(monkeypatch, ["info", "--config", path])
    captured = capsys.readouterr()
    assert ("Warning: unknown key 'operaton' in settings (did you mean 'operation'?)"
            in captured.err)
    assert "Warning" not in captured.out
    assert "full_factorial" in captured.out


def test_cli_strict_errors(tmp_path, monkeypatch, capsys):
    raw = _base()
    raw["settings"]["operaton"] = "box_behnken"
    path = _write(tmp_path, raw)
    with pytest.raises(SystemExit) as exc:
        _run_cli(monkeypatch, ["info", "--config", path, "--strict"])
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("Error: config has unknown keys (--strict)")
    assert "Operation" not in captured.out


def test_strict_flag_on_every_config_command(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["doe", "generate", "--help"])
    with pytest.raises(SystemExit):
        doe.cli.main()
    assert "--strict" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Factor types
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ftype", ["continuous", "ordinal", "categorical"])
def test_valid_types(tmp_path, ftype):
    raw = _base()
    raw["factors"][0]["type"] = ftype
    assert _load(tmp_path, raw).factors[0].type == ftype


def test_unknown_type_is_an_error_with_suggestion(tmp_path):
    raw = _base()
    raw["factors"][0]["type"] = "continous"
    with pytest.raises(ValueError, match=r"Factor 'temp' has unknown type 'continous' "
                                         r"\(did you mean 'continuous'\?\)"):
        _load(tmp_path, raw)


def test_numeric_type_is_an_error(tmp_path):
    """'numeric' is what scaffold-config used to write; it acted as categorical."""
    raw = _base()
    raw["factors"][0]["type"] = "numeric"
    with pytest.raises(ValueError, match="unknown type 'numeric'. Choose from: "
                                         "continuous, ordinal, categorical"):
        _load(tmp_path, raw)


@pytest.mark.parametrize("levels", [["10", "20"], [10, 20], [0.5, "1e3"]])
def test_missing_type_on_numeric_levels_is_an_error(tmp_path, levels):
    raw = _base()
    del raw["factors"][0]["type"]
    raw["factors"][0]["levels"] = levels
    with pytest.raises(ValueError, match="Factor 'temp' has numeric levels .* but no 'type'"):
        _load(tmp_path, raw)


# A null level is a type error since DOE-033; an empty label is still a label.
@pytest.mark.parametrize("levels", [["low", "high"], ["1", "fast"], ["", "x"]])
def test_missing_type_on_labels_is_categorical(tmp_path, levels):
    raw = _base()
    del raw["factors"][1]["type"]
    raw["factors"][1]["levels"] = levels
    assert _load(tmp_path, raw).factors[1].type == "categorical"


def test_legacy_list_with_numeric_levels_warns(tmp_path, capsys):
    raw = _base()
    raw["factors"].append(["speed", "1", "2"])
    cfg = _load(tmp_path, raw)
    assert cfg.factors[2].type == "categorical"
    out = capsys.readouterr().err
    assert "Warning: factor 'speed' (list form) has numeric levels" in out


@pytest.mark.parametrize("operation", ["central_composite", "box_behnken"])
def test_rsm_designs_refuse_categorical_numeric_factors(tmp_path, operation):
    """A centre point of 15 between categories '10' and '20' used to be coded
    as a label (+1) by the RSM's string matching."""
    raw = _base()
    raw["settings"]["operation"] = operation
    raw["factors"] = [
        {"name": n, "type": "continuous", "levels": ["0", "1"]} for n in "abc"
    ]
    raw["factors"][0] = {"name": "a", "type": "categorical", "levels": ["10", "20"]}
    with pytest.raises(ValueError, match=f"{operation} needs numeric factors, "
                                         f"but factor 'a' is categorical"):
        _load(tmp_path, raw)
    # Without a type it never gets that far: numeric levels need one.
    del raw["factors"][0]["type"]
    with pytest.raises(ValueError, match="but no 'type'"):
        _load(tmp_path, raw)
    raw["factors"][0]["type"] = "ordinal"
    assert _load(tmp_path, raw).operation == operation


# ---------------------------------------------------------------------------
# adaptive
# ---------------------------------------------------------------------------

def test_unknown_adaptive_strategy_is_an_error(tmp_path):
    raw = _base()
    raw["adaptive"] = {"strategy": "bayes"}
    with pytest.raises(ValueError, match=r"adaptive.strategy 'bayes' is invalid "
                                         r"\(did you mean 'bayesian'\?\)"):
        _load(tmp_path, raw)
    raw["adaptive"] = {"strategy": "zzz"}
    with pytest.raises(ValueError, match=r"'zzz' is invalid. Choose from: refine"):
        _load(tmp_path, raw)


def test_unknown_adaptive_response_name_is_an_error(tmp_path):
    raw = _base()
    raw["adaptive"] = {"strategy": "refine", "response_name": "yeild"}
    with pytest.raises(ValueError, match="adaptive.response_name 'yeild' is not a "
                                         "response. Choose from: y"):
        _load(tmp_path, raw)
    raw["adaptive"]["response_name"] = "y"
    assert _load(tmp_path, raw).adaptive.response_name == "y"


@pytest.mark.parametrize("acfg,match", [
    (AdaptiveConfig(strategy="balance"), "did you mean 'balanced'"),
    (AdaptiveConfig(response_name="nope"), "'nope' is not a response"),
])
def test_plan_next_batch_rejects_bad_adaptive(tmp_path, acfg, match):
    cfg = _load(tmp_path, _base())
    matrix = DesignMatrix(
        runs=[ExperimentRun(run_id=1, block_id=1,
                            factor_values={"temp": "10", "mode": "a"})],
        factor_names=["temp", "mode"], operation="full_factorial",
    )
    with pytest.raises(ValueError, match=match):
        plan_next_batch(matrix, cfg, acfg, results_dir=str(tmp_path))


# ---------------------------------------------------------------------------
# Shipped templates
# ---------------------------------------------------------------------------

_TEMPLATES = sorted(
    p.name for p in pkg_files("doe").joinpath("use_cases").iterdir()
    if p.joinpath("config.json").is_file()
)


@pytest.mark.parametrize("name", _TEMPLATES)
def test_every_template_loads_with_no_warnings(name, capsys):
    path = pkg_files("doe").joinpath("use_cases", name, "config.json")
    load_config(str(path), strict=False, strict_keys=True)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("name,minimised", [
    ("12_job_scheduler_packing", set()),
    ("13_compiler_flags", {"exec_time", "binary_size"}),
    ("14_cache_blocking", {"cache_miss_rate"}),
    ("15_distributed_training", set()),
])
def test_templates_12_to_15_use_real_keys(name, minimised):
    path = pkg_files("doe").joinpath("use_cases", name, "config.json")
    cfg = load_config(str(path), strict=False, strict_keys=True)
    assert {r.name for r in cfg.responses if r.optimize == "minimize"} == minimised
    assert len(cfg.fixed_factors) == 2
    raw = json.loads(path.read_text())
    assert raw["settings"]["operation"] == cfg.operation
