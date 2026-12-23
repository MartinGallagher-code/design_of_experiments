# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Drive the design from a Python function instead of an external script.

Bypasses the generated bash/python runner: imports the user-supplied
function, calls it once per design run with that run's factor values,
and writes the returned response dict to ``run_<id>.json`` — same on-disk
shape ``analyze`` already consumes.

Use cases:
* unit-testing the analysis pipeline against a known synthetic surface
* running pure-Python simulations where shelling out to a runner is
  unnecessary overhead
* iterating on the test_script logic interactively (the user can keep
  the function in their REPL and call ``simulate`` repeatedly)
"""

from __future__ import annotations

import datetime
import importlib
import importlib.util
import math
import os
import shutil
import sys
from typing import Any
from collections.abc import Callable

from .models import DesignMatrix, DOEConfig
from .runner import write_json_atomic


def simulate(
    matrix: DesignMatrix,
    cfg: DOEConfig,
    func: Callable[[dict[str, str]], dict[str, float]] | str,
    output_dir: str | None = None,
    session_prefix: str | None = None,
    overwrite: bool = False,
    fail_on_error: bool = False,
) -> str:
    """Evaluate ``func`` once per run and persist the JSON result files.

    Parameters
    ----------
    matrix
        The design matrix.
    cfg
        The loaded config; used for ``out_directory`` and ``responses``.
    func
        Either an importable target like ``"my_module:simulate"`` /
        ``"path/to/file.py:simulate"`` or a callable directly. The target
        receives a ``dict[str, str]`` of factor values and must return a
        ``dict[str, float]`` keyed by response name.
    output_dir
        Override the destination directory. Defaults to
        ``cfg.out_directory``.
    session_prefix
        If provided, behaves like ``--session`` on ``doe generate``: a
        ``<base>/<PREFIX>-<TIMESTAMP>/`` directory is created (or
        ``<base>/<TIMESTAMP>/`` when *session_prefix* is the empty
        string) and ``<base>/latest`` is repointed.
    overwrite
        Re-evaluate runs whose result file already exists.
    fail_on_error
        After the summary, raise ``ValueError`` naming the runs whose
        simulator call raised (``doe simulate`` does, so it exits 1).
    """
    if isinstance(func, str):
        func_callable = _resolve_target(func)
    else:
        func_callable = func

    base_out = output_dir or cfg.out_directory or "results"
    os.makedirs(base_out, exist_ok=True)
    session_dir = base_out
    if session_prefix is not None:
        timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        session_name = _claim_session_dir(
            base_out, f"{session_prefix}-{timestamp}" if session_prefix else timestamp,
        )
        session_dir = os.path.join(base_out, session_name)
        _update_latest_symlink(base_out, session_name)
        # Copy the design matrix into the session dir so doe analyze finds it.
        matrix_src = os.path.join(base_out, "design_matrix.json")
        if os.path.isfile(matrix_src):
            shutil.copy2(matrix_src, os.path.join(session_dir, "design_matrix.json"))

    response_names = {r.name for r in cfg.responses}
    n_done = 0
    n_skipped = 0
    n_failed: list[int] = []
    n_kept: list[int] = []  # failed runs whose earlier result is still there

    for run in matrix.runs:
        out_path = os.path.join(session_dir, f"run_{run.run_id}.json")
        if os.path.exists(out_path) and not overwrite:
            n_skipped += 1
            continue
        try:
            result = func_callable(dict(run.factor_values))
        except Exception as e:
            print(f"  Run {run.run_id} raised: {e}", file=sys.stderr)
            n_failed.append(run.run_id)
            if os.path.exists(out_path):
                n_kept.append(run.run_id)
            continue
        if not isinstance(result, dict):
            raise ValueError(
                f"Simulator returned {type(result).__name__} for run "
                f"{run.run_id}; expected dict[str, float] of responses."
            )
        # Coerce to floats; surface a helpful error with the offending key.
        coerced: dict[str, float] = {}
        for key, value in result.items():
            try:
                coerced[key] = float(value)
            except (TypeError, ValueError):
                raise ValueError(
                    f"Run {run.run_id}: response '{key}'={value!r} is not numeric."
                ) from None
            if not math.isfinite(coerced[key]):
                raise ValueError(
                    f"Run {run.run_id}: response '{key}'={value!r} is not a "
                    f"finite number."
                )
        if response_names:
            missing = response_names - set(coerced)
            if missing:
                raise ValueError(
                    f"Run {run.run_id}: simulator did not return: {sorted(missing)}"
                )
        write_json_atomic(out_path, coerced)
        n_done += 1

    print(f"Simulated {n_done} run(s); skipped {n_skipped} already-complete; "
          f"failed {len(n_failed)}{f' ({n_failed})' if n_failed else ''}.")
    if n_kept:
        print(f"Warning: the earlier results of run(s) {n_kept} are still in "
              f"'{session_dir}'; they are not from this simulation.", file=sys.stderr)
    print(f"Results in: {session_dir}")
    if fail_on_error and n_failed:
        raise ValueError(f"the simulator raised for {len(n_failed)} run(s): "
                         f"{n_failed}.")
    return session_dir


def _resolve_target(target: str) -> Callable[..., Any]:
    """Resolve ``module:function`` or ``path/to/file.py:function``.

    Module form is loaded via ``importlib.import_module``, from the current
    directory first and then the user's PYTHONPATH, as ``python -m`` would;
    file-path form via spec-from-file so ad-hoc scripts work without
    sys.path tweaking.

    A target that cannot be resolved is a ValueError, which the CLI prints
    as an ``Error:`` line: a module that does not import, a name it lacks,
    or a name that is not a function each used to be a traceback (DOE-033).
    """
    if ":" not in target:
        raise ValueError(
            f"Simulator target must be 'module:function' or 'path.py:function', "
            f"got {target!r}."
        )
    module_part, _, func_name = target.rpartition(":")
    if module_part.endswith(".py") or "/" in module_part or os.sep in module_part:
        if not os.path.isfile(module_part):
            raise FileNotFoundError(
                f"Simulator file not found: '{module_part}'"
            )
        spec = importlib.util.spec_from_file_location("__doe_simulator__", module_part)
        if spec is None or spec.loader is None:
            raise ValueError(f"Could not load simulator from '{module_part}'")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    else:
        # The doe console script's sys.path starts with its own bin
        # directory, not the current one, so put the current directory
        # first for the import (and only for it).
        cwd = os.getcwd()
        added = cwd not in sys.path
        if added:
            sys.path.insert(0, cwd)
        try:
            module = importlib.import_module(module_part)
        except ImportError as e:
            raise ValueError(
                f"Could not import simulator module '{module_part}': {e}"
            ) from None
        finally:
            if added:
                sys.path.remove(cwd)

    if not hasattr(module, func_name):
        raise ValueError(
            f"Simulator module has no '{func_name}' attribute."
        )
    func: Callable[..., Any] = getattr(module, func_name)
    if not callable(func):
        raise ValueError(f"Simulator target '{target}' is not callable.")
    return func


def _claim_session_dir(base_out: str, base_name: str) -> str:
    """Create a session directory no earlier run has and return its name.

    *base_name* when it is free, else ``<base_name>-2``, ``-3``, ... so two
    runs stamped in the same second never share (and skip) a directory.
    """
    name = base_name
    n = 1
    while True:
        try:
            os.mkdir(os.path.join(base_out, name))
            return name
        except FileExistsError:
            n += 1
            name = f"{base_name}-{n}"


def _update_latest_symlink(base_out: str, session_name: str) -> None:
    latest = os.path.join(base_out, "latest")
    try:
        if os.path.islink(latest):
            os.unlink(latest)
        elif os.path.lexists(latest):
            print(
                f"Warning: {latest} exists and is not a symlink; not updating.",
                file=sys.stderr,
            )
            return
        os.symlink(session_name, latest)
    except OSError as e:
        print(f"Warning: could not update {latest}: {e}", file=sys.stderr)
