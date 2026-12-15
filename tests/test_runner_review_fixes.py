# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-034: the generated runners and record/status/next-batch/simulate/
export-data/archive faults the adversarial review found (F26-F51)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tarfile

import pytest

import doe.cli
from doe.analysis import _coerce_response_value
from doe.archive import archive_session
from doe.codegen import generate_script, generate_test_scaffold
from doe.config import load_config
from doe.design import generate_design
from doe.models import DesignMatrix, ExperimentRun
from doe.runner import emit, env_var_name, parse_factors, write_json_atomic


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _config(tmp_path, factors, out_dir, test_script="", arg_style="double-dash",
            name="x", fixed=None, adaptive=None):
    cfg = {
        "metadata": {"name": name},
        "factors": factors,
        "fixed_factors": fixed or {},
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": "full_factorial", "test_script": test_script,
                     "out_directory": out_dir},
        "runner": {"arg_style": arg_style},
    }
    if adaptive:
        cfg["adaptive"] = adaptive
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg))
    return str(path)


def _script(tmp_path, body, name="t.sh"):
    path = tmp_path / name
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


# Records its argv and the A/B/BATCH_SIZE environment, one line per call,
# then writes {"y": 1} to --out.
_RECORDER = """#!/usr/bin/env bash
log="$(dirname "$0")/argv.log"
# One write per call, so parallel runs do not interleave their lines.
line="$(printf '[%s]' "$@") env:${BATCH_SIZE:-}"
echo "$line" >> "$log"
out=""
while [[ $# -gt 0 ]]; do [[ "$1" == --out ]] && out="$2"; shift; done
echo '{"y": 1}' > "$out"
"""

# Writes a partial result, then fails, while FAIL exists next to it.
_FLAKY = """#!/usr/bin/env bash
out=""
while [[ $# -gt 0 ]]; do [[ "$1" == --out ]] && out="$2"; shift; done
if [[ -e "$(dirname "$0")/FAIL" ]]; then
  printf '{"y": ' > "$out"
  exit 3
fi
echo '{"y": 2}' > "$out"
"""


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


def _interp(fmt):
    return ["bash"] if fmt == "sh" else [sys.executable]


_HOSTILE = ["$(touch {canary}2)", 'b"; touch {canary}3; echo "', "`echo pwned`",
            '5" pipe', "-O2", "a b", "it's"]


# ---------------------------------------------------------------------------
# F27 / F41: every config value is passed to the shell literally
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fmt, workers", [("sh", 1), ("py", 1), ("py", 2)])
def test_runner_passes_hostile_values_literally(tmp_path, fmt, workers):
    project = tmp_path / 'my "proj"'
    project.mkdir()
    canary = str(tmp_path / "pwned")
    levels = [v.format(canary=canary) for v in _HOSTILE]
    out_dir = str(project / f"res$(touch {canary}4)")
    cfg = load_config(_config(project, [{"name": "A", "type": "categorical",
                                         "levels": levels}],
                              out_dir, test_script=_script(project, _RECORDER),
                              name=f"x\ntouch {canary}1 \"\"\" \\N"),
                      strict=False)
    matrix = generate_design(cfg, seed=1)
    runner = str(project / "runner")
    body = generate_script(matrix, cfg, runner, format=fmt,
                           parallel_workers=workers)
    assert f"\ntouch {canary}1" not in body  # the name stays on its comment line
    proc = subprocess.run(_interp(fmt) + [runner], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not any(os.path.exists(f"{canary}{i}") for i in range(1, 5))
    lines = (project / "argv.log").read_text().splitlines()
    got = sorted(line.split("][")[1] for line in lines)
    assert got == sorted(levels)
    assert all(f"/res$(touch {canary}4)/run_" in line for line in lines)


def test_slurm_runner_passes_values_literally(tmp_path):
    canary = str(tmp_path / "pwned")
    level = f"$(touch {canary})"
    cfg = load_config(_config(tmp_path, [{"name": "A", "type": "categorical",
                                          "levels": [level, "`echo x`"]}],
                              str(tmp_path / 'r"es'), test_script=_script(tmp_path, _RECORDER),
                              name="n\ntouch nope"),
                      strict=False)
    matrix = generate_design(cfg, seed=1)
    runner = str(tmp_path / "submit.sh")
    body = generate_script(matrix, cfg, runner, executor="slurm",
                           session_prefix="p'q",
                           slurm_options={"partition": "a\nb"})
    assert "#SBATCH --partition=a b" in body and "\ntouch nope" not in body
    env = {k: v for k, v in os.environ.items() if not k.startswith("SLURM")}
    for run in matrix.runs:
        env.update(SLURM_ARRAY_TASK_ID=str(run.run_id), SLURM_ARRAY_JOB_ID="7")
        subprocess.run(["bash", runner], check=True, capture_output=True, env=env)
    assert not os.path.exists(canary)
    log = (tmp_path / "argv.log").read_text()
    assert f"[{level}]" in log and "[`echo x`]" in log
    assert os.path.isdir(tmp_path / 'r"es' / "p'q-job7")


# ---------------------------------------------------------------------------
# F34 / F43: env names the shell can export, the same in every runner
# ---------------------------------------------------------------------------

def test_env_var_name():
    assert env_var_name("batch-size") == "BATCH_SIZE"
    assert env_var_name("a.b") == "A_B"
    assert env_var_name("1x") == "_1X"


@pytest.mark.parametrize("fmt", ["sh", "py"])
def test_env_runner_exports_hyphenated_factor(tmp_path, fmt):
    cfg = load_config(_config(tmp_path, [{"name": "batch-size", "type": "categorical",
                                          "levels": ["5", "9"]}],
                              str(tmp_path / "res"), test_script=_script(tmp_path, _RECORDER),
                              arg_style="env"),
                      strict=False)
    runner = str(tmp_path / "runner")
    generate_script(generate_design(cfg, seed=1), cfg, runner, format=fmt)
    proc = subprocess.run(_interp(fmt) + [runner], capture_output=True, text=True)
    assert proc.returncode == 0 and "not a valid identifier" not in proc.stderr
    log = (tmp_path / "argv.log").read_text()
    assert " env:5" in log and " env:9" in log


def test_env_names_that_collide_are_refused(tmp_path):
    cfg = load_config(_config(tmp_path, [{"name": "a-b", "type": "categorical",
                                          "levels": ["x1", "x2"]},
                                         {"name": "a_b", "type": "categorical",
                                          "levels": ["y1", "y2"]}],
                              str(tmp_path / "res"), arg_style="env"),
                      strict=False)
    with pytest.raises(ValueError, match="'a-b' and 'a_b'.*A_B"):
        generate_script(generate_design(cfg, seed=1), cfg, str(tmp_path / "r.sh"))
    with pytest.raises(ValueError, match="A_B"):
        generate_test_scaffold(cfg, str(tmp_path / "t.py"))
    # Other arg styles pass names as they are, so they do not clash.
    cfg.runner.arg_style = "double-dash"
    generate_script(generate_design(cfg, seed=1), cfg, str(tmp_path / "r.sh"))


def test_parse_factors_env_reads_sanitised_name(monkeypatch):
    monkeypatch.setenv("BATCH_SIZE", "5")
    assert parse_factors(["batch-size"], arg_style="env",
                         argv=["--out", "o.json"]) == ({"batch-size": "5"}, "o.json")
    # A runner from before 0.8.16 exported the name as it was.
    monkeypatch.delenv("BATCH_SIZE")
    monkeypatch.setenv("BATCH-SIZE", "7")
    assert parse_factors(["batch-size"], arg_style="env",
                         argv=["--out", "o.json"])[0] == {"batch-size": "7"}
    monkeypatch.delenv("BATCH-SIZE")
    with pytest.raises(SystemExit, match="BATCH_SIZE"):
        parse_factors(["batch-size"], arg_style="env", argv=["--out", "o.json"])


def test_scaffold_sh_env_reads_sanitised_name(tmp_path):
    cfg = load_config(_config(tmp_path, [{"name": "batch-size", "type": "categorical",
                                          "levels": ["5", "9"]}],
                              str(tmp_path / "res"), arg_style="env"), strict=False)
    body = generate_test_scaffold(cfg, str(tmp_path / "t.sh"), language="sh")
    assert 'BATCH_SIZE="${BATCH_SIZE}"' in body


# ---------------------------------------------------------------------------
# F44: a double-dash value may start with '-'
# ---------------------------------------------------------------------------

def test_parse_factors_value_starting_with_dash():
    values, out = parse_factors(["opt", "n"], argv=["--opt", "-O2", "--n", "-1",
                                                   "--out", "o.json"])
    assert values == {"opt": "-O2", "n": "-1"} and out == "o.json"
    assert parse_factors(["opt"], argv=["--opt=-O3", "--out", "o"])[0] == {"opt": "-O3"}


# ---------------------------------------------------------------------------
# F42: a failed run's partial file is moved aside; status does not count it
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fmt, workers", [("sh", 1), ("py", 1), ("py", 2)])
def test_failed_run_is_retried(tmp_path, fmt, workers):
    out_dir = tmp_path / "res"
    cfg = load_config(_config(tmp_path, [{"name": "A", "type": "categorical",
                                          "levels": ["p", "q"]}],
                              str(out_dir), test_script=_script(tmp_path, _FLAKY)),
                      strict=False)
    runner = str(tmp_path / "runner")
    generate_script(generate_design(cfg, seed=1), cfg, runner, format=fmt,
                    parallel_workers=workers)
    (tmp_path / "FAIL").write_text("")
    proc = subprocess.run(_interp(fmt) + [runner], capture_output=True, text=True)
    assert proc.returncode == 1
    assert "partial result" in proc.stdout + proc.stderr
    assert not (out_dir / "run_1.json").exists()
    assert (out_dir / "run_1.json.failed").read_text() == '{"y": '
    (tmp_path / "FAIL").unlink()
    proc = subprocess.run(_interp(fmt) + [runner], capture_output=True, text=True)
    assert proc.returncode == 0 and "already complete" not in proc.stdout
    assert json.loads((out_dir / "run_1.json").read_text()) == {"y": 2}


def test_slurm_failed_run_is_moved_aside(tmp_path):
    out_dir = tmp_path / "res"
    cfg = load_config(_config(tmp_path, [{"name": "A", "type": "categorical",
                                          "levels": ["p", "q"]}],
                              str(out_dir), test_script=_script(tmp_path, _FLAKY)),
                      strict=False)
    runner = str(tmp_path / "submit.sh")
    generate_script(generate_design(cfg, seed=1), cfg, runner, executor="slurm")
    (tmp_path / "FAIL").write_text("")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SLURM")}
    env["SLURM_ARRAY_TASK_ID"] = "1"
    proc = subprocess.run(["bash", runner], capture_output=True, text=True, env=env)
    assert proc.returncode == 1 and "ERROR: Run 1 failed" in proc.stderr
    assert (out_dir / "run_1.json.failed").exists() and not (out_dir / "run_1.json").exists()


def _status_setup(tmp_path):
    out_dir = tmp_path / "res"
    cfg_path = _config(tmp_path, [{"name": "A", "type": "categorical",
                                   "levels": ["p", "q"]}], str(out_dir))
    cfg = load_config(cfg_path, strict=False)
    matrix = generate_design(cfg, seed=1)
    doe.cli._save_matrix(matrix, str(out_dir))
    return cfg_path, out_dir


@pytest.mark.parametrize("bad", ['{"y": ', "[1, 2]", "dir"])
def test_status_does_not_count_unreadable_result(tmp_path, monkeypatch, capsys, bad):
    cfg_path, out_dir = _status_setup(tmp_path)
    (out_dir / "run_1.json").write_text('{"y": 1}')
    if bad == "dir":
        (out_dir / "run_2.json").mkdir()
    else:
        (out_dir / "run_2.json").write_text(bad)
    _run(monkeypatch, ["status", "--config", cfg_path])
    out, err = capsys.readouterr()
    assert "Progress: 1/2 complete" in out and "All runs complete" not in out
    assert "unreadable result files for runs 2" in err


def test_emit_writes_atomically(tmp_path, monkeypatch):
    out = tmp_path / "sub" / "run_1.json"
    emit(str(out), y=1.5)
    assert json.loads(out.read_text()) == {"y": 1.5}
    assert os.listdir(out.parent) == ["run_1.json"]

    def _boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(json, "dump", _boom)
    with pytest.raises(KeyboardInterrupt):
        write_json_atomic(str(out), {"y": 2})
    # The old result is intact and no temporary file is left.
    assert json.loads(out.read_text()) == {"y": 1.5}
    assert os.listdir(out.parent) == ["run_1.json"]


def test_write_json_atomic_unwritable_directory(tmp_path):
    (tmp_path / "f").write_text("")
    with pytest.raises(OSError):
        write_json_atomic(str(tmp_path / "f" / "run_1.json"), {"y": 1})


def test_write_json_atomic_in_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_json_atomic("run_1.json", {"y": 1})
    assert json.loads((tmp_path / "run_1.json").read_text()) == {"y": 1}


# ---------------------------------------------------------------------------
# F26 / F40: next-batch reads and writes one matrix; new runs get new IDs
# ---------------------------------------------------------------------------

_SIM = "def f(x):\n    return {'y': 3 * float(x['A']) - 2 * float(x['B'])}\n"


def _ids_and_settings(path):
    return [(r["run_id"], r["factor_values"])
            for r in json.loads(path.read_text())["runs"]]


def test_next_batch_after_session_gives_fresh_ids(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sim.py").write_text(_SIM)
    cfg_path = _config(tmp_path, [{"name": "A", "type": "continuous", "levels": ["0", "10"]},
                                  {"name": "B", "type": "continuous", "levels": ["0", "10"]}],
                       "res", adaptive={"strategy": "explore", "batch_size": 2})
    _run(monkeypatch, ["generate", "--config", cfg_path, "--seed", "1"])
    _run(monkeypatch, ["simulate", "--config", cfg_path, "--func", "sim.py:f",
                       "--session", "s1"])
    _run(monkeypatch, ["next-batch", "--config", cfg_path, "--seed", "2"])
    first = _ids_and_settings(tmp_path / "res" / "latest" / "design_matrix.json")
    assert [i for i, _ in first] == [1, 2, 3, 4, 5, 6]
    assert _ids_and_settings(tmp_path / "res" / "design_matrix.json") == first
    # The runner writes where next-batch read: the latest session.
    body = (tmp_path / "run_next_batch.sh").read_text()
    assert os.path.realpath(tmp_path / "res" / "latest") in body
    for rid in (5, 6):
        (tmp_path / "res" / "latest" / f"run_{rid}.json").write_text(json.dumps({"y": rid * 20}))
    _run(monkeypatch, ["next-batch", "--config", cfg_path, "--seed", "3"])
    second = _ids_and_settings(tmp_path / "res" / "latest" / "design_matrix.json")
    assert second[:6] == first  # runs 5 and 6 keep the settings they were measured at
    assert [i for i, _ in second] == [1, 2, 3, 4, 5, 6, 7, 8]
    out = capsys.readouterr().out
    assert "Design matrix updated: 8 total runs" in out


def test_next_batch_merges_base_matrix_into_session(tmp_path, monkeypatch, capsys):
    """A base matrix ahead of the session copy (the 0.8.15 layout) is merged
    in, so the IDs it used are not handed out again."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sim.py").write_text(_SIM)
    cfg_path = _config(tmp_path, [{"name": "A", "type": "continuous", "levels": ["0", "10"]},
                                  {"name": "B", "type": "continuous", "levels": ["0", "10"]}],
                       "res", adaptive={"strategy": "explore", "batch_size": 2})
    _run(monkeypatch, ["generate", "--config", cfg_path, "--seed", "1"])
    _run(monkeypatch, ["simulate", "--config", cfg_path, "--func", "sim.py:f",
                       "--session", "s1"])
    base = doe.cli._load_matrix("res")
    base.runs.append(ExperimentRun(run_id=5, block_id=1, factor_values={"A": "5", "B": "6"}))
    doe.cli._save_matrix(base, "res")
    _run(monkeypatch, ["next-batch", "--config", cfg_path, "--seed", "2",
                       "--format", "py"])
    ids = [i for i, _ in _ids_and_settings(tmp_path / "res" / "latest" / "design_matrix.json")]
    assert ids == [1, 2, 3, 4, 5, 6, 7]
    assert (tmp_path / "run_next_batch.py").exists()  # F45: a .py name for --format py


def test_union_matrix_refuses_conflicting_settings():
    def _m(value):
        return DesignMatrix(runs=[ExperimentRun(run_id=5, block_id=1,
                                                factor_values={"A": value})],
                            factor_names=["A"], operation="full_factorial")
    assert len(doe.cli._union_matrix(_m("1"), _m("1"), "a", "b").runs) == 1
    with pytest.raises(doe.cli.CommandError, match="run 5 has different settings"):
        doe.cli._union_matrix(_m("1"), _m("2"), "a", "b")


# ---------------------------------------------------------------------------
# F45: a Python runner gets a .py name
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("extra, name", [([], "run_experiments.sh"),
                                         (["--parallel", "2"], "run_experiments.py"),
                                         (["--format", "py"], "run_experiments.py"),
                                         (["--executor", "slurm", "--format", "py"],
                                          "run_experiments.sh")])
def test_generate_default_output_name(tmp_path, monkeypatch, capsys, extra, name):
    monkeypatch.chdir(tmp_path)
    cfg_path = _config(tmp_path, [{"name": "A", "type": "categorical",
                                   "levels": ["p", "q"]}], "res")
    _run(monkeypatch, ["generate", "--config", cfg_path, "--seed", "1"] + extra)
    assert (tmp_path / name).exists()
    assert f"-> {name}" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# F46 / F48: record replaces a corrupt file and refuses NaN / inf
# ---------------------------------------------------------------------------

def test_record_overwrites_corrupt_result(tmp_path, monkeypatch, capsys):
    cfg_path, out_dir = _status_setup(tmp_path)
    (out_dir / "run_1.json").write_text('{"y": ')
    answers = iter(["y", "nan", "inf", "7"])
    monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
    _run(monkeypatch, ["record", "--config", cfg_path, "--run", "1"])
    out = capsys.readouterr().out
    assert "result file" in out and "is corrupt" in out
    assert "'nan' is not a finite number" in out and "'inf' is not a finite number" in out
    assert json.loads((out_dir / "run_1.json").read_text()) == {"y": 7.0}


def test_emit_refuses_non_finite(tmp_path):
    with pytest.raises(ValueError, match="not a finite number"):
        emit(str(tmp_path / "o.json"), y=float("nan"))
    assert not (tmp_path / "o.json").exists()


@pytest.mark.parametrize("raw", [float("nan"), "inf", "-Infinity"])
def test_analysis_refuses_non_finite_response(raw):
    with pytest.raises(ValueError, match="finite number"):
        _coerce_response_value({"y": raw}, "y", 4, "res")
    with pytest.raises(ValueError, match="finite number"):
        _coerce_response_value({"y": "abc"}, "y", 4, "res")


# ---------------------------------------------------------------------------
# F47 / F48: simulate exits 1 when a run raised, and refuses NaN
# ---------------------------------------------------------------------------

def test_simulate_exits_1_when_a_run_raises(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cfg_path, _ = _status_setup(tmp_path)
    (tmp_path / "sim.py").write_text(
        "def f(x):\n    if x['A'] == 'q':\n        raise RuntimeError('boom')\n"
        "    return {'y': 1.0}\n")
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["simulate", "--config", cfg_path, "--func", "sim.py:f"])
    assert exc.value.code == 1
    out, err = capsys.readouterr()
    assert "failed 1" in out and "Error: the simulator raised for 1 run(s)" in err


def test_simulate_refuses_non_finite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg_path, out_dir = _status_setup(tmp_path)
    (tmp_path / "sim.py").write_text("def f(x):\n    return {'y': float('nan')}\n")
    with pytest.raises(SystemExit):
        _run(monkeypatch, ["simulate", "--config", cfg_path, "--func", "sim.py:f"])
    assert not list(out_dir.glob("run_*.json"))


# ---------------------------------------------------------------------------
# F49: export-data names a result file without the response
# ---------------------------------------------------------------------------

def test_export_data_warns_on_missing_response(tmp_path, monkeypatch, capsys):
    cfg_path, out_dir = _status_setup(tmp_path)
    (out_dir / "run_1.json").write_text('{"y": 3}')
    (out_dir / "run_2.json").write_text('{"Y": 3}')
    _run(monkeypatch, ["export-data", "--config", cfg_path])
    err = capsys.readouterr().err
    assert "response 'y' missing in result files for run IDs: 2" in err


# ---------------------------------------------------------------------------
# F50: a Python runner reports a script it cannot execute as a failed run
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("make", ["noexec", "missing"])
def test_python_runner_reports_unexecutable_script(tmp_path, workers, make):
    script = tmp_path / "bench.sh"
    if make == "noexec":
        script.write_text("#!/bin/sh\n")
    out_dir = tmp_path / "res"
    out_dir.mkdir()
    cfg = load_config(_config(tmp_path, [{"name": "A", "type": "categorical",
                                          "levels": ["p", "q"]}],
                              str(out_dir), test_script=str(script)), strict=False)
    runner = str(tmp_path / "runner.py")
    generate_script(generate_design(cfg, seed=1), cfg, runner, format="py",
                    parallel_workers=workers)
    proc = subprocess.run([sys.executable, runner], capture_output=True, text=True)
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    assert "2 run(s) failed" in proc.stdout + proc.stderr


def test_python_runner_moves_partial_aside_on_oserror(tmp_path, monkeypatch):
    """A script that cannot start leaves no file; one left by an earlier
    attempt that the skip check missed (a dangling link) is moved aside."""
    out_dir = tmp_path / "res"
    out_dir.mkdir()
    cfg = load_config(_config(tmp_path, [{"name": "A", "type": "categorical",
                                          "levels": ["p", "q"]}],
                              str(out_dir), test_script=str(tmp_path / "nope")),
                      strict=False)
    os.symlink(str(tmp_path / "gone"), str(out_dir / "run_1.json"))
    for workers in (1, 2):
        runner = str(tmp_path / f"runner{workers}.py")
        generate_script(generate_design(cfg, seed=1), cfg, runner, format="py",
                        parallel_workers=workers)
        proc = subprocess.run([sys.executable, runner], capture_output=True, text=True)
        assert proc.returncode == 1
        assert "partial result" in proc.stdout + proc.stderr
        assert os.path.islink(out_dir / "run_1.json.failed")
        os.rename(out_dir / "run_1.json.failed", out_dir / "run_1.json")


# ---------------------------------------------------------------------------
# F51: archive keeps every extra with the same file name
# ---------------------------------------------------------------------------

def test_archive_keeps_extras_with_one_name(tmp_path, capsys):
    session = tmp_path / "sess"
    session.mkdir()
    (session / "run_1.json").write_text('{"y": 1}')
    extras = []
    for i, text in enumerate(["one", "two", "three"], 1):
        d = tmp_path / f"e{i}"
        d.mkdir()
        (d / "report.html").write_text(text)
        extras.append(str(d / "report.html"))
    out = str(tmp_path / "a.tgz")
    manifest = archive_session(str(session), out, extras=extras)
    names = [f["arcname"] for f in manifest["files"]]
    assert names == ["session/run_1.json", "extras/report.html",
                     "extras/2/report.html", "extras/3/report.html"]
    with tarfile.open(out) as tar:
        got = {m.name: tar.extractfile(m).read() for m in tar.getmembers()
               if m.name.startswith("extras/")}
    assert got == {"extras/report.html": b"one", "extras/2/report.html": b"two",
                   "extras/3/report.html": b"three"}
    assert "stored as 'extras/2/report.html'" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Also known: the missing-results advice gives the design's --seed
# ---------------------------------------------------------------------------

def test_missing_results_advice_gives_seed(tmp_path, monkeypatch, capsys):
    cfg_path, out_dir = _status_setup(tmp_path)
    (out_dir / "run_1.json").write_text('{"y": 1}')
    with pytest.raises(SystemExit):
        _run(monkeypatch, ["analyze", "--config", cfg_path, "--no-plots", "--no-report"])
    err = capsys.readouterr().err
    assert "--seed 1 --output" in err and "has no seed" not in err


def test_missing_results_advice_without_seed(tmp_path, monkeypatch, capsys):
    cfg_path, out_dir = _status_setup(tmp_path)
    matrix = doe.cli._load_matrix(str(out_dir))
    matrix.metadata["seed"] = None
    doe.cli._save_matrix(matrix, str(out_dir))
    (out_dir / "run_1.json").write_text('{"y": 1}')
    with pytest.raises(SystemExit):
        _run(monkeypatch, ["analyze", "--config", cfg_path, "--no-plots", "--no-report"])
    err = capsys.readouterr().err
    generate_line = [line for line in err.splitlines() if "doe generate" in line][0]
    assert "has no seed" in err and "--seed" not in generate_line
