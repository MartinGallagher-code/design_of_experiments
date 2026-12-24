# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-043 (the Slurm log directory) and DOE-044 (gaps in ``doe info``, the
HTML report and the help texts)."""

import json
import os
import re
import sys

import pytest

import doe.cli
from doe.codegen import _blank_config_template, _sbatch_path, generate_script
from doe.config import load_config
from doe.design import generate_design
from doe.report import generate_report


def _config(tmp_path, factors, operation="full_factorial", **settings):
    cfg = {
        "factors": factors,
        "responses": [{"name": "y<1>", "optimize": "maximize"}],
        "settings": {"operation": operation, "test_script": "./t.sh",
                     "out_directory": str(tmp_path / "out"), **settings},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return str(path)


def _two_level(n):
    return [{"name": f"F{i}", "type": "continuous", "levels": ["1", "2"]}
            for i in range(1, n + 1)]


def _doe(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["doe", *argv])
    doe.cli.main()


def _flat(text):
    return " ".join(text.split())


# --- DOE-043: the Slurm log directory ----------------------------------------

def _sbatch_argument(text):
    """One argument of an #SBATCH line, read as sbatch's get_argument does:
    quotes group, a backslash takes the next character as it is, and an
    unquoted space or # ends it."""
    out, quote, i = "", "", 0
    while i < len(text) and (quote or not text[i].isspace()):
        c = text[i]
        if c == "\\":
            i += 1
            out += text[i]
        elif quote:
            if c == quote:
                quote = ""
            else:
                out += c
        elif c in "\"'":
            quote = c
        elif c == "#":
            break
        else:
            out += c
        i += 1
    assert not quote
    return out


def _log_file(body, option, job="77", task="3"):
    """The file Slurm opens for *option*, its pattern expanded."""
    value = re.search(rf"^#SBATCH (--{option}=.*)$", body, re.M).group(1)
    pattern = _sbatch_argument(value).split("=", 1)[1]
    fields = {"%": "%", "A": job, "a": task}
    return re.sub("%(.)", lambda m: fields[m.group(1)], pattern)


@pytest.mark.parametrize("folder", [".", "jobs/new", "my jobs #1", "100%A 'x' \"y\""])
def test_slurm_logs_can_be_opened_before_the_script_runs(
        tmp_path, monkeypatch, folder):
    config = _config(tmp_path, _two_level(2))
    monkeypatch.chdir(tmp_path)
    script = os.path.join(folder, "run.sh")
    _doe(monkeypatch, "generate", "--config", config, "--executor", "slurm",
         "--output", script)
    logs = tmp_path / folder / "slurm-logs"
    assert logs.is_dir()
    body = (tmp_path / script).read_text()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)   # submitted from another directory
    for option, name in (("output", "run_77_3.out"), ("error", "run_77_3.err")):
        path = _log_file(body, option)
        with open(path, "w"):   # as Slurm does: no mkdir first
            pass
        assert (logs / name).exists()


def test_slurm_log_dir_option(tmp_path, monkeypatch):
    cfg = load_config(_config(tmp_path, _two_level(2)), strict=False)
    monkeypatch.chdir(tmp_path)
    body = generate_script(generate_design(cfg, seed=1), cfg, "run.sh",
                           executor="slurm", slurm_options={"log_dir": "a/logs"})
    assert (tmp_path / "a" / "logs").is_dir()
    assert not (tmp_path / "slurm-logs").exists()
    assert _log_file(body, "output") == str(
        (tmp_path / "a" / "logs").resolve() / "run_77_3.out")


def test_no_slurm_logs_for_other_runners_or_a_dry_run(tmp_path, monkeypatch):
    config = _config(tmp_path, _two_level(2))
    monkeypatch.chdir(tmp_path)
    _doe(monkeypatch, "generate", "--config", config)
    _doe(monkeypatch, "generate", "--config", config, "--executor", "slurm", "--dry-run")
    assert not (tmp_path / "slurm-logs").exists()


def test_sbatch_path_quotes_only_when_needed():
    assert _sbatch_path("/a/b-c_d.e", "run_%A.out") == "/a/b-c_d.e/run_%A.out"
    assert _sbatch_path("/a b", "run_%A.out") == '"/a b/run_%A.out"'


# --- DOE-044: doe info's aliases for Plackett-Burman --------------------------

def test_info_prints_plackett_burman_aliases(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path, _two_level(5), "plackett_burman")
    _doe(monkeypatch, "info", "--config", config, "--seed", "1")
    out = capsys.readouterr().out
    assert "=== Alias Structure: Plackett Burman ===" in out
    assert re.search(r"^  F1 +F2\*F3, F4\*F5$", out, re.M)
    assert out.index("Alias Structure") < out.index("run_id") < out.index("D-efficiency")


def test_info_prints_partial_aliases(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path, _two_level(9), "plackett_burman")
    _doe(monkeypatch, "info", "--config", config, "--seed", "1")
    assert re.search(r"^  F1 +F2\*F3 \(0\.33\)", capsys.readouterr().out, re.M)


def test_info_plackett_burman_without_an_alias_structure(tmp_path, monkeypatch, capsys):
    # Centre runs give each factor a third level: no two-level aliases, and
    # doe analyze prints none either.
    config = _config(tmp_path, _two_level(5), "plackett_burman", replicate_center=2)
    _doe(monkeypatch, "info", "--config", config, "--seed", "1")
    out = capsys.readouterr().out
    assert "Alias Structure" not in out
    assert "run_id" in out


# --- DOE-044: ordinal trends and knee points in the HTML report ---------------

DOSE = {"name": "dose<x>", "type": "ordinal", "levels": ["1", "2", "3", "4", "5", "6"]}
TWO = {"name": "B", "type": "continuous", "levels": ["1", "2"]}


def _saturating(tmp_path, monkeypatch):
    """A response that rises to dose 3 and is flat after it."""
    config = _config(tmp_path, [DOSE, TWO])
    monkeypatch.chdir(tmp_path)
    _doe(monkeypatch, "generate", "--config", config, "--seed", "1")
    with open(tmp_path / "out" / "design_matrix.json") as f:
        runs = json.load(f)["runs"]
    for r in runs:
        dose, b = (float(r["factor_values"][n]) for n in ("dose<x>", "B"))
        y = 10 * min(dose, 3) + b + 0.1 * (r["run_id"] % 3)
        (tmp_path / "out" / f"run_{r['run_id']}.json").write_text(json.dumps({"y<1>": y}))
    return config


def _section(page, title):
    return page.split(f"<h3>{title}</h3>", 1)[1].split("<h3>", 1)[0]


def _cells(section):
    return re.findall(r"<td[^>]*>(.*?)</td>", section)


def test_report_shows_the_trends_and_knees_analyze_prints(tmp_path, monkeypatch, capsys):
    config = _saturating(tmp_path, monkeypatch)
    capsys.readouterr()
    _doe(monkeypatch, "analyze", "--config", config, "--knee")
    out = capsys.readouterr().out
    page = (tmp_path / "out" / "report.html").read_text(encoding="utf-8")

    printed = out.split("=== Ordinal Trends", 1)[1].splitlines()[3].split()
    assert len(printed) == 7 and printed[0] == "dose<x>"
    assert _cells(_section(page, "Ordinal Trends")) == ["dose&lt;x&gt;"] + printed[1:]

    knee = _section(page, "Knee Points")
    m = re.search(r"dose<x> -> y<1>: knee at (\S+) \(95% CI: \[(\S+), (\S+)\]\), "
                  r"R²=(\S+), slopes: (\S+) -> (\S+)", out)
    at, low, high, r2, before, after = m.groups()
    assert _cells(knee) == ["dose&lt;x&gt;", at, f"{low} &ndash; {high}", r2, before, after]
    assert 'alt="Knee-point plot: dose&lt;x&gt; -&gt; y&lt;1&gt;"' in knee
    assert knee.count("data:image/png;base64,") >= 1


def test_report_without_knee_or_plots(tmp_path, monkeypatch):
    config = _saturating(tmp_path, monkeypatch)
    page = tmp_path / "out" / "report.html"
    _doe(monkeypatch, "analyze", "--config", config, "--no-plots")
    assert "Knee Points" not in page.read_text(encoding="utf-8")
    _doe(monkeypatch, "analyze", "--config", config, "--no-plots", "--knee")
    text = page.read_text(encoding="utf-8")
    assert "<h3>Knee Points</h3>" in text
    assert "Knee-point plot" not in text


def test_report_trends_without_an_error_term(tmp_path, monkeypatch):
    # One factor, one run a level: no residual df to test against, so
    # the F and p cells are dashes, as in the ANOVA table.
    config = _config(tmp_path, [{**DOSE, "levels": ["1", "2", "3"]}])
    monkeypatch.chdir(tmp_path)
    cfg = load_config(config, strict=False)
    matrix = generate_design(cfg, seed=1)
    (tmp_path / "out").mkdir()
    for r in matrix.runs:
        y = float(r.factor_values["dose<x>"]) ** 2
        (tmp_path / "out" / f"run_{r.run_id}.json").write_text(json.dumps({"y<1>": y}))
    generate_report(matrix, cfg, output_path=str(tmp_path / "r.html"), no_plots=True)
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    cells = _cells(_section(page, "Ordinal Trends"))
    assert cells[3:5] == ["&mdash;", "&mdash;"]


def test_report_has_no_trends_section_without_ordinal_factors(tmp_path, monkeypatch):
    config = _config(tmp_path, _two_level(2))
    monkeypatch.chdir(tmp_path)
    cfg = load_config(config, strict=False)
    matrix = generate_design(cfg, seed=1)
    (tmp_path / "out").mkdir()
    for r in matrix.runs:
        (tmp_path / "out" / f"run_{r.run_id}.json").write_text(
            json.dumps({"y<1>": r.run_id}))
    generate_report(matrix, cfg, output_path=str(tmp_path / "r.html"), no_plots=True)
    assert "Ordinal Trends" not in (tmp_path / "r.html").read_text(encoding="utf-8")


# --- DOE-044: the help texts --------------------------------------------------

def _help(monkeypatch, capsys, command):
    with pytest.raises(SystemExit):
        _doe(monkeypatch, command, "--help")
    return _flat(capsys.readouterr().out)


@pytest.mark.parametrize("command", ["analyze", "report"])
def test_no_rsm_help_names_cross_validation(monkeypatch, capsys, command):
    text = _help(monkeypatch, capsys, command).replace("- ", "-")
    assert "Model Adequacy, Stationary Point and Cross-Validation sections" in text


def test_parallel_help_says_the_runner_is_python(monkeypatch, capsys):
    text = _help(monkeypatch, capsys, "generate")
    assert "N above 1 always writes a Python runner, whatever --format says" in text


def test_block_count_note_says_the_design_is_repeated():
    note = _blank_config_template()["settings"]["_help"]
    assert "block_count: repeat the whole design in each of N blocks" in note
