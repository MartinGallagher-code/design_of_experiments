# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The doe command's exit status (DOE-016).

0 when a command succeeds, 1 when it fails or refuses (with ``Error: ...`` on
stderr, not stdout), 2 for a usage error that argparse reports. Each case runs
the real command in a child process, so what is checked is the status a shell
or a CI job sees.
"""

import json
import os
import subprocess
import sys

import pytest


def _doe(cwd, *argv):
    """Run ``doe ARGV...`` in *cwd*; return (status, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, "-c", "from doe.cli import main; main()", *argv],
        cwd=cwd, capture_output=True, text=True, timeout=120,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _config(tmp_path, name="config.json", operation="full_factorial", factors=None):
    factors = factors or [
        {"name": "A", "type": "continuous", "levels": ["1", "2"]},
        {"name": "B", "type": "continuous", "levels": ["10", "20"]},
    ]
    cfg = {
        "factors": factors,
        "responses": [{"name": "y", "optimize": "maximize"}],
        "settings": {"operation": operation, "block_count": 1, "test_script": "",
                     "out_directory": str(tmp_path / "results")},
    }
    path = tmp_path / name
    path.write_text(json.dumps(cfg))
    return str(path)


def _assert_fails(result, message):
    status, out, err = result
    assert status == 1, (status, out, err)
    assert "Error" not in out
    assert message in err


def test_success_exits_zero(tmp_path):
    status, out, err = _doe(tmp_path, "info", "--config", _config(tmp_path))
    assert status == 0
    assert "Operation : full_factorial" in out
    assert err == ""


def test_usage_error_exits_two(tmp_path):
    status, out, err = _doe(tmp_path, "info")
    assert status == 2
    assert "the following arguments are required: --config" in err


def test_no_command_exits_one(tmp_path):
    status, out, _ = _doe(tmp_path)
    assert status == 1
    assert "usage" in out.lower()


# --- each exception main() catches ---------------------------------------

def test_missing_config_file(tmp_path):
    _assert_fails(_doe(tmp_path, "info", "--config", "missing.json"),
                  "Error: Config file not found: 'missing.json'")


def test_invalid_json(tmp_path):
    (tmp_path / "bad.json").write_text("{ not json")
    _assert_fails(_doe(tmp_path, "info", "--config", "bad.json"),
                  "Error: invalid JSON in config file:")


def test_value_error_unknown_operation(tmp_path):
    cfg = _config(tmp_path, operation="not_an_operation")
    _assert_fails(_doe(tmp_path, "info", "--config", cfg), "Error: ")


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs a POSIX user that file modes apply to")
def test_permission_error(tmp_path):
    cfg = _config(tmp_path)
    os.chmod(cfg, 0)
    try:
        _assert_fails(_doe(tmp_path, "info", "--config", cfg),
                      "Error: [Errno 13] Permission denied")
    finally:
        os.chmod(cfg, 0o600)


def test_box_behnken_refusal(tmp_path):
    cfg = _config(tmp_path, operation="box_behnken")
    _assert_fails(_doe(tmp_path, "generate", "--config", cfg),
                  "Error: Box-Behnken requires at least 3 factors")


def test_trend_needs_two_sessions(tmp_path):
    cfg = _config(tmp_path)
    _assert_fails(_doe(tmp_path, "trend", "--config", cfg, "--sessions", "s1"),
                  "Error: trend_sessions requires at least two session directories.")


# --- refusals --------------------------------------------------------------

def test_scaffold_config_refuses_overwrite(tmp_path):
    (tmp_path / "config.json").write_text("{}")
    _assert_fails(_doe(tmp_path, "scaffold-config", "--output", "config.json"),
                  "Error: 'config.json' already exists.")
    assert (tmp_path / "config.json").read_text() == "{}"


def test_scaffold_test_refuses_overwrite(tmp_path):
    cfg = _config(tmp_path)
    (tmp_path / "test.py").write_text("# mine\n")
    _assert_fails(_doe(tmp_path, "scaffold-test", "--config", cfg),
                  "Error: 'test.py' already exists.")


def test_init_refuses_overwrite(tmp_path):
    (tmp_path / "config.json").write_text("{}")
    _assert_fails(_doe(tmp_path, "init", "--factors", "2", "--budget", "8"),
                  "already exists; refusing to overwrite.")


def test_init_unknown_template(tmp_path):
    _assert_fails(_doe(tmp_path, "init", "--template", "no_such_template_xyz"),
                  "Error: unknown template 'no_such_template_xyz'.")


def test_analyze_unknown_factor(tmp_path):
    cfg = _config(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    for run_id in range(1, 5):
        (results / f"run_{run_id}.json").write_text(json.dumps({"y": float(run_id)}))
    _assert_fails(_doe(tmp_path, "analyze", "--config", cfg, "--no-plots",
                       "--no-report", "--factor", "Z"),
                  "Error: Unknown factor(s): Z.")


def test_analyze_without_results(tmp_path):
    cfg = _config(tmp_path)
    status, out, err = _doe(tmp_path, "analyze", "--config", cfg, "--no-plots", "--no-report")
    assert status == 1
    assert "No results found" in err and "No results found" not in out


def test_record_bad_run(tmp_path):
    cfg = _config(tmp_path)
    _assert_fails(_doe(tmp_path, "record", "--config", cfg, "--run", "abc"),
                  "Error: --run must be a number or 'all', got 'abc'")


def test_optimize_unknown_response(tmp_path):
    cfg = _config(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    for run_id in range(1, 5):
        (results / f"run_{run_id}.json").write_text(json.dumps({"y": float(run_id)}))
    _assert_fails(_doe(tmp_path, "optimize", "--config", cfg, "--response", "nope"),
                  "Error: response 'nope' not found in config.")
