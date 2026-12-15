# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Take every shipped use case template through the whole doe workflow.

For each template under ``doe/use_cases`` this runs, in a fresh directory:

    doe init --template NAME
    doe info
    doe generate --format sh / --format py / --parallel 2 / --executor slurm
    (one of the four ways of getting results, in rotation over the templates:
     the bash runner, the Python runner, the parallel runner -- each calling
     the template's own sim.sh -- or 'doe simulate' with synthetic results)
    doe status, analyze, optimize (and --multi, --steepest), report,
    power, export-data (csv and tsv), export-worksheet (csv and markdown),
    archive

and checks that every command exits 0 and that nothing printed a traceback.
Every runner script is syntax-checked too (``bash -n`` / ``py_compile``).

The commands run in-process (``doe.cli.main`` with ``sys.argv`` set), each
template in its own worker process, which is much faster than a subprocess
per command. Run it as a script:

    python tests/end_to_end.py              # every template
    python tests/end_to_end.py -j 4         # four templates at a time
    python tests/end_to_end.py reactor_optimization coffee_brewing

``tests/test_end_to_end.py`` runs a sample of templates in the normal suite
and all of them when ``DOE_E2E_ALL=1`` is set (the ``end-to-end`` CI job).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import py_compile
import subprocess  # nosec B404 - runs the generated runner scripts
import sys
import tempfile
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from importlib.resources import files as pkg_files

#: How results are produced, in rotation over the templates.
RESULT_MODES = ("sh", "py", "parallel", "simulate")

_SYNTH = '''\
"""Synthetic results for 'doe simulate' (written by tests/end_to_end.py)."""
import hashlib
import itertools

RESPONSES = {responses!r}
_CALLS = itertools.count()


def run(factors):
    total = 0.0
    for name, value in sorted(factors.items()):
        try:
            total += float(value)
        except ValueError:
            total += int(hashlib.sha256(value.encode()).hexdigest()[:4], 16) % 7
    # The call count makes repeated settings differ, so there is pure error.
    key = (repr(sorted(factors.items())) + str(next(_CALLS))).encode()
    noise = int(hashlib.sha256(key).hexdigest()[:8], 16) / 0xFFFFFFFF
    return {{r: round(10.0 + (i + 1) * total * 0.01 + noise, 6)
             for i, r in enumerate(RESPONSES)}}
'''


@dataclass
class TemplateResult:
    """What happened to one template."""

    name: str
    mode: str
    commands: int = 0
    failures: list[str] = field(default_factory=list)


def template_names() -> list[str]:
    """Every shipped template's short name, in directory order."""
    names = []
    root = pkg_files("doe").joinpath("use_cases")
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.joinpath("config.json").is_file():
            continue
        head, _, tail = entry.name.partition("_")
        names.append(tail if tail and head.isdigit() else entry.name)
    return names


def run_doe(argv: list[str]) -> tuple[int, str, str]:
    """Run ``doe ARGV`` in-process; return (exit status, stdout, stderr).

    An exception that escapes ``main()`` is what a user sees as a
    traceback: it is returned as status -1 with the traceback as stderr.
    """
    from doe.cli import main

    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    sys.argv = ["doe", *argv]
    status = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            main()
    except SystemExit as e:
        code = e.code
        status = code if isinstance(code, int) else (0 if code is None else 1)
    except BaseException:  # noqa: BLE001 - any escape is the failure we look for
        status = -1
        err.write(traceback.format_exc())
    finally:
        sys.argv = old_argv
        import matplotlib.pyplot as plt
        plt.close("all")
    return status, out.getvalue(), err.getvalue()


def has_error_line(err: str) -> bool:
    """True when stderr holds a line starting ``Error:`` (a clean failure)."""
    return any(line.startswith("Error:") for line in err.splitlines())


def _check(result: TemplateResult, argv: list[str], expect: int = 0,
           refusal_ok: bool = False) -> str:
    """Run one command and record a failure if it exits wrongly or tracebacks.

    *refusal_ok* also accepts exit 1 with an ``Error:`` message: a command
    that refuses for a stated reason (power on a saturated design, say).
    """
    status, out, err = run_doe(argv)
    result.commands += 1
    ok = {expect, 1} if refusal_ok else {expect}
    clean = (status == 0 or has_error_line(err)) \
        and "Traceback (most recent call last)" not in out + err
    if status not in ok or not clean:
        tail = (err or out).strip().splitlines()[-12:]
        result.failures.append(
            f"doe {' '.join(argv)} -> exit {status} (expected {expect})\n    "
            + "\n    ".join(tail))
    return out


def _shell(result: TemplateResult, cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)  # nosec B603
    result.commands += 1
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-8:]
        result.failures.append(f"{' '.join(cmd)} -> exit {proc.returncode}\n    "
                               + "\n    ".join(tail))


def run_template(name: str, workdir: str, mode: str = "sh",
                 plots: bool = False) -> TemplateResult:
    """Take template *name* through the workflow inside *workdir*."""
    result = TemplateResult(name, mode)
    start = os.getcwd()
    try:
        os.chdir(workdir)
        _check(result, ["init", "--template", name])
        if result.failures:
            return result
        os.chdir(name)
        with open("config.json") as f:
            cfg = json.load(f)
        responses = [r["name"] for r in cfg.get("responses", [])]

        _check(result, ["info", "--config", "config.json"])
        _check(result, ["generate", "--config", "config.json", "--dry-run",
                        "--seed", "7"])
        # Every runner format, each syntax-checked.
        runners = {
            "sh": ["--format", "sh", "--output", "run.sh"],
            "py": ["--format", "py", "--output", "run.py"],
            "parallel": ["--parallel", "2", "--output", "run_parallel.py"],
            "slurm": ["--executor", "slurm", "--output", "run.slurm"],
        }
        for argv in runners.values():
            _check(result, ["generate", "--config", "config.json", "--seed", "7",
                            *argv])
        _shell(result, ["bash", "-n", "run.sh"])
        _shell(result, ["bash", "-n", "run.slurm"])
        for script in ("run.py", "run_parallel.py"):
            try:
                py_compile.compile(script, doraise=True)
            except py_compile.PyCompileError as e:
                result.failures.append(f"py_compile {script}: {e}")

        # Results, by the template's turn in the rotation.
        if mode == "sh":
            _shell(result, ["bash", "run.sh"])
        elif mode == "py":
            _shell(result, [sys.executable, "run.py"])
        elif mode == "parallel":
            _shell(result, [sys.executable, "run_parallel.py"])
        else:
            with open("synth.py", "w") as f:
                f.write(_SYNTH.format(responses=responses))
            _check(result, ["simulate", "--config", "config.json",
                            "--func", "synth.py:run", "--seed", "7"])

        cfgp = ["--config", "config.json"]
        _check(result, ["status", *cfgp])
        analyze = ["analyze", *cfgp]
        if not plots:
            analyze.append("--no-plots")
        _check(result, analyze)
        _check(result, ["optimize", *cfgp])
        # Steepest ascent has no meaning in a simplex: a clean refusal.
        mixture = cfg.get("settings", {}).get("operation", "").startswith("mixture")
        _check(result, ["optimize", *cfgp, "--steepest"],
               expect=1 if mixture else 0)
        if len(responses) > 1:
            _check(result, ["optimize", *cfgp, "--multi"])
        if plots:
            _check(result, ["report", *cfgp, "--output", "report.html"])
        # Power refuses, with its reason, a design with no error degrees
        # of freedom or a zero pure-error sigma.
        _check(result, ["power", *cfgp], refusal_ok=True)
        for fmt in ("csv", "tsv"):
            _check(result, ["export-data", *cfgp, "--format", fmt,
                            "--output", f"data.{fmt}"])
        for fmt in ("csv", "markdown"):
            _check(result, ["export-worksheet", *cfgp, "--format", fmt,
                            "--output", f"worksheet.{fmt}"])
        out_dir = cfg.get("settings", {}).get("out_directory") or "results"
        _check(result, ["archive", "--session", out_dir, "--output",
                        "archive.tar.gz", *cfgp])
    except Exception:  # noqa: BLE001 - report, don't stop the whole run
        result.failures.append("harness error:\n" + traceback.format_exc())
    finally:
        os.chdir(start)
    return result


def _run_one(job: tuple[str, str, bool]) -> TemplateResult:
    name, mode, plots = job
    os.environ.setdefault("MPLBACKEND", "Agg")
    with tempfile.TemporaryDirectory(prefix="doe-e2e-") as tmp:
        return run_template(name, tmp, mode, plots)


def jobs_for(names: list[str], plots_every: int = 10) -> list[tuple[str, str, bool]]:
    """Pair each template with its result mode (rotation by position among
    all templates, so a name keeps its mode however it is selected) and
    whether it builds plots and the HTML report (every *plots_every*-th)."""
    order = {n: i for i, n in enumerate(template_names())}
    return [(n, RESULT_MODES[order[n] % len(RESULT_MODES)],
             order[n] % plots_every == 0) for n in names]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("templates", nargs="*",
                        help="template names (default: every template)")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1,
                        help="templates to run at once (default: CPU count)")
    args = parser.parse_args(argv)
    names = args.templates or template_names()
    os.environ.setdefault("MPLBACKEND", "Agg")
    failed = commands = 0
    with ProcessPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for res in pool.map(_run_one, jobs_for(names)):
            commands += res.commands
            mark = "ok  " if not res.failures else "FAIL"
            print(f"{mark} {res.name} ({res.mode}, {res.commands} commands)",
                  flush=True)
            for f in res.failures:
                print("     " + f, flush=True)
            failed += bool(res.failures)
    print(f"\n{len(names)} templates, {commands} commands, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
