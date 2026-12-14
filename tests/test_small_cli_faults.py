# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-023: small CLI faults, one test (or a few) per fault."""

import builtins
import datetime
import errno
import glob
import json
import os
import socket
import socketserver
import subprocess
import sys

import pytest

import doe.cli
import doe.report
from doe.codegen import generate_script
from doe.config import load_config
from doe.design import augment_design, generate_design
from doe.optimize import quadratic_column_count, quadratic_term_count
from doe.serve import serve
from doe.simulate import _claim_session_dir, _resolve_target


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _config(tmp_path, out_dir, factors=None, test_script="", name="config.json",
            extra_settings=None):
    if factors is None:
        factors = [
            {"name": "A", "type": "continuous", "levels": ["1", "2"]},
            {"name": "B", "type": "continuous", "levels": ["10", "20"]},
        ]
    settings = {"operation": "full_factorial", "block_count": 1,
                "test_script": test_script, "out_directory": out_dir}
    settings.update(extra_settings or {})
    cfg = {
        "factors": factors,
        "responses": [{"name": "response", "optimize": "maximize"}],
        "settings": settings,
    }
    path = tmp_path / name
    path.write_text(json.dumps(cfg))
    return str(path)


def _populate(cfg_path, out_dir, value_fn=None):
    cfg = load_config(cfg_path, strict=False)
    matrix = generate_design(cfg)
    os.makedirs(out_dir, exist_ok=True)
    doe.cli._save_matrix(matrix, out_dir)
    for run in matrix.runs:
        a = float(run.factor_values.get("A", 0))
        b = float(run.factor_values.get("B", 0))
        value = value_fn(run) if value_fn else 10.0 + 2.0 * a + 0.5 * b + 0.1 * run.run_id
        with open(os.path.join(out_dir, f"run_{run.run_id}.json"), "w") as f:
            json.dump({"response": value}, f)
    return cfg, matrix


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["doe"] + argv)
    doe.cli.main()


_STUB = """#!/bin/sh
out=""
while [ $# -gt 0 ]; do
  if [ "$1" = "--out" ]; then out="$2"; fi
  shift
done
echo '{"response": 1.0}' > "$out"
"""


def _stub_script(tmp_path):
    path = tmp_path / "stub.sh"
    path.write_text(_STUB)
    path.chmod(0o755)
    return str(path)


# ---------------------------------------------------------------------------
# analyze --no-plots writes no PNG, even with the HTML report
# ---------------------------------------------------------------------------

def test_analyze_no_plots_with_report_writes_no_png(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, out_dir)
    _populate(cfg, out_dir)
    _run(monkeypatch, ["analyze", "--config", cfg, "--results-dir", out_dir, "--no-plots"])
    assert "HTML report" in capsys.readouterr().out
    assert glob.glob(os.path.join(out_dir, "*.png")) == []
    with open(os.path.join(out_dir, "report.html")) as f:
        assert "data:image/png" not in f.read()


def test_report_no_plots_ignores_stale_rsm_png(tmp_path):
    out_dir = str(tmp_path / "results")
    cfg_path = _config(tmp_path, out_dir)
    cfg, matrix = _populate(cfg_path, out_dir)
    # A surface plot left over from an earlier run with plots.
    with open(os.path.join(out_dir, "rsm_response_A_vs_B.png"), "wb") as f:
        f.write(b"\x89PNG stale")
    out = str(tmp_path / "r.html")
    doe.report.generate_report(matrix, cfg, results_dir=out_dir, output_path=out,
                               no_plots=True)
    with open(out) as f:
        assert "data:image/png" not in f.read()


# ---------------------------------------------------------------------------
# The HTML report follows --filter-runs, --cv-folds and --no-rsm
# ---------------------------------------------------------------------------

def test_analyze_passes_filters_to_report(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, out_dir)
    _populate(cfg, out_dir)
    seen = []
    real = doe.report.analyze

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(doe.report, "analyze", spy)
    _run(monkeypatch, ["analyze", "--config", cfg, "--results-dir", out_dir, "--no-plots",
                       "--filter-runs", "2", "--cv-folds", "3", "--no-rsm"])
    assert len(seen) == 1
    assert seen[0]["exclude_run_ids"] == [2]
    assert seen[0]["cv_folds"] == 3
    assert seen[0]["fit_rsm"] is False
    assert seen[0]["no_plots"] is True


def test_report_excludes_filtered_runs_from_optimisation(tmp_path):
    out_dir = str(tmp_path / "results")
    cfg_path = _config(tmp_path, out_dir)
    # Run 3 is an outlier far above the rest.
    cfg, matrix = _populate(cfg_path, out_dir,
                            value_fn=lambda r: 987654.0 if r.run_id == 3 else float(r.run_id))
    out = str(tmp_path / "r.html")
    doe.report.generate_report(matrix, cfg, results_dir=out_dir, output_path=out,
                               no_plots=True, exclude_run_ids=[3])
    with open(out) as f:
        page = f.read()
    assert "run IDs excluded from the analysis: 3." in page
    assert "987654" not in page


# ---------------------------------------------------------------------------
# generate prints the command that runs the script it wrote
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("extra, expected", [
    ([], "Run with: bash {out}"),
    (["--format", "py"], "Run with: python3 {out}"),
    (["--parallel", "4"], "Run with: python3 {out}"),
    (["--executor", "slurm"], "Run with: sbatch {out}"),
])
def test_generate_run_hint(tmp_path, monkeypatch, capsys, extra, expected):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, out_dir)
    out = str(tmp_path / "runner")
    _run(monkeypatch, ["generate", "--config", cfg, "--output", out] + extra)
    assert expected.format(out=out) in capsys.readouterr().out


# ---------------------------------------------------------------------------
# record ends cleanly on EOF
# ---------------------------------------------------------------------------

def _eof(prompt=""):
    raise EOFError


def test_record_all_eof(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, out_dir)
    monkeypatch.setattr(builtins, "input", _eof)
    _run(monkeypatch, ["record", "--config", cfg, "--run", "all"])
    assert "Input ended. Progress saved for completed runs." in capsys.readouterr().out


def test_record_single_eof(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _config(tmp_path, out_dir)
    monkeypatch.setattr(builtins, "input", _eof)
    _run(monkeypatch, ["record", "--config", cfg, "--run", "1"])
    assert "Input ended; run 1 not recorded." in capsys.readouterr().out


# ---------------------------------------------------------------------------
# simulate --func module:function imports from the current directory
# ---------------------------------------------------------------------------

def test_resolve_target_imports_from_cwd(tmp_path, monkeypatch):
    (tmp_path / "doe023_sim_mod.py").write_text("def f(x):\n    return {'response': 1}\n")
    monkeypatch.chdir(tmp_path)
    cleaned = [p for p in sys.path if p not in ("", str(tmp_path))]
    monkeypatch.setattr(sys, "path", list(cleaned))
    monkeypatch.delitem(sys.modules, "doe023_sim_mod", raising=False)
    func = _resolve_target("doe023_sim_mod:f")
    assert func({}) == {"response": 1}
    assert sys.path == cleaned  # the current directory was only added for the import


def test_resolve_target_cwd_already_on_path(tmp_path, monkeypatch):
    (tmp_path / "doe023_sim_mod2.py").write_text("def g(x):\n    return {}\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", [str(tmp_path)] + sys.path)
    monkeypatch.delitem(sys.modules, "doe023_sim_mod2", raising=False)
    _resolve_target("doe023_sim_mod2:g")
    assert sys.path[0] == str(tmp_path)


# ---------------------------------------------------------------------------
# Session directories never collide
# ---------------------------------------------------------------------------

def test_claim_session_dir_never_reuses(tmp_path):
    base = str(tmp_path)
    assert _claim_session_dir(base, "s-20261214-120000") == "s-20261214-120000"
    assert _claim_session_dir(base, "s-20261214-120000") == "s-20261214-120000-2"
    assert _claim_session_dir(base, "s-20261214-120000") == "s-20261214-120000-3"


def test_simulate_twice_in_one_second(tmp_path, monkeypatch):
    from doe import simulate as sim_mod

    class _Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 14, 12, 0, 0)

    monkeypatch.setattr(sim_mod.datetime, "datetime", _Frozen)
    out_dir = str(tmp_path / "results")
    cfg = load_config(_config(tmp_path, out_dir), strict=False)
    matrix = generate_design(cfg)
    first = sim_mod.simulate(matrix, cfg, lambda f: {"response": 1.0}, session_prefix="s")
    second = sim_mod.simulate(matrix, cfg, lambda f: {"response": 2.0}, session_prefix="s")
    assert first != second
    assert second.endswith("s-20261214-120000-2")
    assert len(glob.glob(os.path.join(second, "run_*.json"))) == len(matrix.runs)


def _taken_names(prefix):
    """The session names for this second and the next two, so a runner
    started now finds its timestamp's directory already taken."""
    now = datetime.datetime.now()
    return [f"{prefix}-{(now + datetime.timedelta(seconds=s)).strftime('%Y%m%d-%H%M%S')}"
            for s in range(3)]


@pytest.mark.parametrize("extra", [{"format": "sh"}, {"format": "py"},
                                   {"format": "py", "parallel_workers": 2}])
def test_runner_session_skips_taken_directory(tmp_path, extra):
    out_dir = str(tmp_path / "results")
    cfg = load_config(_config(tmp_path, out_dir, test_script=_stub_script(tmp_path)),
                      strict=False)
    matrix = generate_design(cfg)
    os.makedirs(out_dir)
    taken = _taken_names("s")
    for name in taken:
        os.makedirs(os.path.join(out_dir, name))
        with open(os.path.join(out_dir, name, "run_1.json"), "w") as f:
            f.write('{"response": 0}')
    runner = str(tmp_path / "runner")
    generate_script(matrix, cfg, runner, session_prefix="s", **extra)
    interp = "bash" if extra["format"] == "sh" else sys.executable
    subprocess.run([interp, runner], check=True, capture_output=True)
    new = [d for d in os.listdir(out_dir) if d not in taken and d != "latest"]
    assert len(new) == 1 and new[0].endswith("-2")
    assert len(glob.glob(os.path.join(out_dir, new[0], "run_*.json"))) == len(matrix.runs)
    assert os.readlink(os.path.join(out_dir, "latest")) == new[0]


# ---------------------------------------------------------------------------
# Slurm sessions: one directory per submission
# ---------------------------------------------------------------------------

def _slurm_runner(tmp_path):
    out_dir = str(tmp_path / "results")
    cfg = load_config(_config(tmp_path, out_dir, test_script=_stub_script(tmp_path)),
                      strict=False)
    matrix = generate_design(cfg)
    os.makedirs(out_dir)
    doe.cli._save_matrix(matrix, out_dir)
    runner = str(tmp_path / "submit.sh")
    body = generate_script(matrix, cfg, runner, executor="slurm", session_prefix="exp")
    return out_dir, matrix, runner, body


def _task(runner, task_id, **env):
    full = {k: v for k, v in os.environ.items() if not k.startswith("SLURM")}
    full.pop("DOE_SESSION_DIR", None)
    full.update(env, SLURM_ARRAY_TASK_ID=str(task_id))
    subprocess.run(["bash", runner], check=True, capture_output=True, env=full)


def test_slurm_tasks_share_one_session(tmp_path):
    out_dir, matrix, runner, body = _slurm_runner(tmp_path)
    assert "exports SESSION_DIR" not in body
    for run in matrix.runs:
        _task(runner, run.run_id, SLURM_ARRAY_JOB_ID="4242", SLURM_JOB_ID="9999")
    sessions = [d for d in os.listdir(out_dir)
                if os.path.isdir(os.path.join(out_dir, d)) and d != "latest"]
    assert sessions == ["exp-job4242"]
    session = os.path.join(out_dir, "exp-job4242")
    assert len(glob.glob(os.path.join(session, "run_*.json"))) == len(matrix.runs)
    assert os.path.isfile(os.path.join(session, "design_matrix.json"))
    assert os.readlink(os.path.join(out_dir, "latest")) == "exp-job4242"


def test_slurm_doe_session_dir_override(tmp_path):
    out_dir, matrix, runner, _ = _slurm_runner(tmp_path)
    shared = str(tmp_path / "shared")
    _task(runner, 1, SLURM_ARRAY_JOB_ID="1", DOE_SESSION_DIR=shared)
    assert os.path.isfile(os.path.join(shared, "run_1.json"))


# ---------------------------------------------------------------------------
# next-batch: --partial is a no-op (hidden), --batch-size 0 is refused
# ---------------------------------------------------------------------------

def _nb_config(tmp_path, out_dir):
    factors = [
        {"name": "A", "type": "continuous", "levels": ["1", "5"]},
        {"name": "B", "type": "continuous", "levels": ["2", "8"]},
    ]
    return _config(tmp_path, out_dir, factors=factors,
                   extra_settings={"operation": "central_composite"})


def test_next_batch_partial_note(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _nb_config(tmp_path, out_dir)
    _populate(cfg, out_dir)
    _run(monkeypatch, ["next-batch", "--config", cfg, "--results-dir", out_dir,
                       "--partial", "--output", str(tmp_path / "nb.sh")])
    captured = capsys.readouterr()
    assert "--partial has no effect" in captured.err


def test_next_batch_partial_hidden_from_help(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        _run(monkeypatch, ["next-batch", "--help"])
    assert "--partial" not in capsys.readouterr().out


def test_next_batch_batch_size_zero(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _nb_config(tmp_path, out_dir)
    _populate(cfg, out_dir)
    # DOE-016: an error exits with status 1, the message on stderr.
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["next-batch", "--config", cfg, "--results-dir", out_dir,
                           "--batch-size", "0", "--output", str(tmp_path / "nb.sh")])
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "Error: --batch-size must be at least 1, got 0." in captured.err
    assert "Error" not in captured.out
    assert not os.path.exists(tmp_path / "nb.sh")


def test_next_batch_batch_size_one(tmp_path, monkeypatch, capsys):
    out_dir = str(tmp_path / "results")
    cfg = _nb_config(tmp_path, out_dir)
    _populate(cfg, out_dir)
    _run(monkeypatch, ["next-batch", "--config", cfg, "--results-dir", out_dir,
                       "--batch-size", "1", "--output", str(tmp_path / "nb.sh")])
    assert "generated 1 new runs" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# serve on a port in use
# ---------------------------------------------------------------------------

def test_serve_port_in_use(tmp_path, monkeypatch, capsys):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        with pytest.raises(ValueError, match=f"port {port} on 127.0.0.1 is already in use"):
            serve(str(tmp_path), host="127.0.0.1", port=port)
        with pytest.raises(SystemExit) as exc:
            _run(monkeypatch, ["serve", "--root", str(tmp_path), "--port", str(port)])
        assert exc.value.code == 1
        captured = capsys.readouterr()
        assert (f"Error: port {port} on 127.0.0.1 is already in use; "
                "pick another with --port") in captured.err
        assert "Traceback" not in captured.err
    finally:
        sock.close()


def test_serve_other_bind_error(tmp_path, monkeypatch):
    def boom(self, *a, **k):
        raise OSError(errno.EADDRNOTAVAIL, "Can't assign requested address")

    monkeypatch.setattr(socketserver.TCPServer, "__init__", boom)
    with pytest.raises(ValueError, match="cannot listen on 10.9.9.9:8000"):
        serve(str(tmp_path), host="10.9.9.9", port=8000)


# ---------------------------------------------------------------------------
# init --with-test names the command that wrote test.py
# ---------------------------------------------------------------------------

def test_init_with_test_docstring(tmp_path, monkeypatch, capsys):
    out = tmp_path / "exp"
    _run(monkeypatch, ["init", "--factors", "2", "--budget", "8", "--with-test",
                       "--output-dir", str(out)])
    text = (out / "test.py").read_text()
    assert "Generated by `doe init --with-test`." in text
    assert "scaffold-test" not in text


def test_scaffold_test_docstring_unchanged(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, str(tmp_path / "results"))
    out = tmp_path / "t.sh"
    _run(monkeypatch, ["scaffold-test", "--config", cfg, "--language", "sh",
                       "--output", str(out)])
    assert "Generated by `doe scaffold-test`." in out.read_text()


# ---------------------------------------------------------------------------
# --knee writes a plot
# ---------------------------------------------------------------------------

def _knee_setup(tmp_path):
    out_dir = str(tmp_path / "results")
    factors = [{"name": "threads", "type": "ordinal", "unit": "threads",
                "levels": ["1", "2", "4", "8", "16", "32", "64"]}]
    cfg = _config(tmp_path, out_dir, factors=factors)
    curve = {"1": 10, "2": 20, "4": 38, "8": 42, "16": 43, "32": 43.5, "64": 43.8}
    _populate(cfg, out_dir, value_fn=lambda r: curve[r.factor_values["threads"]])
    return cfg, out_dir


def test_knee_writes_plot(tmp_path, monkeypatch, capsys):
    cfg, out_dir = _knee_setup(tmp_path)
    _run(monkeypatch, ["analyze", "--config", cfg, "--results-dir", out_dir,
                       "--knee", "--no-report", "--no-rsm"])
    path = os.path.join(out_dir, "knee_response_threads.png")
    assert os.path.isfile(path)
    assert f"Knee-point plot (threads -> response): {path}" in capsys.readouterr().out


def test_knee_no_plots_writes_none(tmp_path, monkeypatch, capsys):
    cfg, out_dir = _knee_setup(tmp_path)
    _run(monkeypatch, ["analyze", "--config", cfg, "--results-dir", out_dir,
                       "--knee", "--no-report", "--no-rsm", "--no-plots"])
    assert "knee at" in capsys.readouterr().out
    assert glob.glob(os.path.join(out_dir, "knee_*.png")) == []


# ---------------------------------------------------------------------------
# Technical Notes: warning on stderr, augment n_blocks, quadratic column count
# ---------------------------------------------------------------------------

def test_missing_matrix_warning_goes_to_stderr(tmp_path, monkeypatch, capsys):
    cfg = _config(tmp_path, str(tmp_path / "results"))
    _run(monkeypatch, ["export-worksheet", "--config", cfg])
    captured = capsys.readouterr()
    assert "Warning: design_matrix.json not found" in captured.err
    assert "Warning" not in captured.out
    assert captured.out.splitlines()[0].startswith("Run")


@pytest.mark.parametrize("kind", ["fold_over", "center_points", "d_optimal"])
def test_augment_n_blocks(tmp_path, kind):
    cfg = load_config(_config(tmp_path, str(tmp_path / "results")), strict=False)
    matrix = generate_design(cfg)
    augmented = augment_design(matrix, cfg, augment_type=kind)
    assert augmented.metadata["n_blocks"] == 2
    assert {r.block_id for r in augmented.runs} == {1, 2}


def test_quadratic_column_count_matches_terms(tmp_path):
    factors = [
        {"name": "A", "type": "continuous", "levels": ["1", "5"]},
        {"name": "B", "type": "continuous", "levels": ["2", "8"]},
        {"name": "C", "type": "continuous", "levels": ["0", "1"]},
    ]
    cfg = load_config(_config(tmp_path, str(tmp_path / "r"), factors=factors), strict=False)
    matrix = generate_design(cfg)
    assert quadratic_column_count(matrix.runs, matrix.factor_names, cfg.factors) \
        == quadratic_term_count(3) == 10


# ---------------------------------------------------------------------------
# The no-results message names the directory that was searched (from DOE-018)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["analyze", "report"])
def test_no_results_names_searched_dir(tmp_path, monkeypatch, capsys, command):
    cfg = _config(tmp_path, str(tmp_path / "results"))
    other = str(tmp_path / "elsewhere")
    os.makedirs(other)
    extra = ["--no-plots", "--no-report"] if command == "analyze" else [
        "--output", str(tmp_path / "r.html")]
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, [command, "--config", cfg, "--results-dir", other] + extra)
    assert exc.value.code == 1
    assert f"No results found in '{other}/'." in capsys.readouterr().err


def test_no_results_names_latest_session(tmp_path, monkeypatch, capsys):
    out_dir = tmp_path / "results"
    (out_dir / "s-1").mkdir(parents=True)
    os.symlink("s-1", out_dir / "latest")
    cfg = _config(tmp_path, str(out_dir))
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, ["analyze", "--config", cfg, "--no-plots", "--no-report"])
    assert exc.value.code == 1
    assert f"No results found in '{out_dir / 'latest'}/'." in capsys.readouterr().err
