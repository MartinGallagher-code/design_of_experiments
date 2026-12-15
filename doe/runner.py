# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Helpers for user-authored Python test scripts.

A test script invoked by the generated runner receives factor values
(via CLI args or environment variables, depending on ``runner.arg_style``)
and must write a JSON file at the ``--out`` path containing one numeric
value per response.

This module hides the wiring:

    from doe.runner import parse_factors, emit

    factors, out = parse_factors(["threads", "batch_size"])
    throughput = run_my_test(int(factors["threads"]), int(factors["batch_size"]))
    emit(out, throughput=throughput)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Iterable


_VALID_STYLES = ("double-dash", "env", "positional")


def env_var_name(name: str) -> str:
    """The environment variable a factor named *name* is passed in when
    ``runner.arg_style`` is ``env``: the name in upper case, with each
    character other than a letter, digit or ``_`` replaced by ``_`` (and a
    leading ``_`` if it would start with a digit), so the shell can export it.
    """
    out = "".join(c if c.isalnum() or c == "_" else "_" for c in name).upper()
    if not out or out[0].isdigit():
        out = "_" + out
    return out


def parse_factors(
    factor_names: Iterable[str],
    fixed_factor_names: Iterable[str] = (),
    arg_style: str = "double-dash",
    argv: list[str] | None = None,
) -> tuple[dict[str, str], str]:
    """Parse the runner's invocation and return ``(factor_values, out_path)``.

    Values are returned as strings — cast them yourself (``int(...)``,
    ``float(...)``) so the conversion is visible in the test script.

    Parameters
    ----------
    factor_names
        Names of the experiment factors, in the order they were declared
        in the config.
    fixed_factor_names
        Names of fixed factors (passed to the script but typically constant).
    arg_style
        ``"double-dash"`` (``--name value``; a value may start with ``-``),
        ``"env"`` (environment variables named by :func:`env_var_name`), or
        ``"positional"``.
    argv
        Override ``sys.argv[1:]`` (useful for tests).
    """
    if arg_style not in _VALID_STYLES:
        raise ValueError(
            f"arg_style must be one of {_VALID_STYLES}, got {arg_style!r}"
        )

    factor_names = list(factor_names)
    fixed_factor_names = list(fixed_factor_names)
    argv = sys.argv[1:] if argv is None else list(argv)

    if arg_style == "double-dash":
        parser = argparse.ArgumentParser()
        parser.add_argument("--out", required=True)
        options = {"--out"}
        for name in factor_names + fixed_factor_names:
            parser.add_argument(f"--{name}", required=True, dest=name)
            options.add(f"--{name}")
        ns = parser.parse_args(_join_option_values(argv, options))
        values = {name: getattr(ns, name) for name in factor_names}
        return values, ns.out

    if arg_style == "env":
        parser = argparse.ArgumentParser()
        parser.add_argument("--out", required=True)
        ns, _ = parser.parse_known_args(argv)
        values = {}
        missing = []
        for name in factor_names:
            # A runner older than 0.8.16 used name.upper() as it was.
            for var in (env_var_name(name), name.upper()):
                if var in os.environ:
                    values[name] = os.environ[var]
                    break
            else:
                missing.append(env_var_name(name))
        if missing:
            raise SystemExit(
                f"Missing environment variables for factors: {', '.join(missing)}"
            )
        return values, ns.out

    # positional
    if "--out" not in argv:
        raise SystemExit("missing --out PATH at end of argv")
    cut = argv.index("--out")
    positional = argv[:cut]
    if len(argv) < cut + 2:
        raise SystemExit("missing PATH after --out")
    out_path = argv[cut + 1]
    expected = len(factor_names) + len(fixed_factor_names)
    if len(positional) != expected:
        raise SystemExit(
            f"expected {expected} positional argument(s) "
            f"({', '.join(factor_names + fixed_factor_names)}), "
            f"got {len(positional)}"
        )
    values = {name: positional[i] for i, name in enumerate(factor_names)}
    return values, out_path


def emit(
    out_path: str,
    responses: dict[str, float] | None = None,
    *,
    _expected: Iterable[str] | None = None,
    **kwargs: float,
) -> None:
    """Write the response values as JSON to *out_path*.

    Either pass a dict (useful when response names aren't valid Python
    identifiers) or keyword arguments::

        emit(out_path, throughput=42.0, latency=1.2)
        emit(out_path, {"cpu-util": 0.83, "p99-latency": 12.5})

    If *_expected* is provided, missing or extra response keys raise
    ``ValueError`` so typos are caught before downstream analysis.
    """
    if responses is None:
        responses = kwargs
    elif kwargs:
        raise TypeError("emit(): pass either a responses dict or keyword args, not both")

    if _expected is not None:
        expected = set(_expected)
        got = set(responses)
        missing = expected - got
        extra = got - expected
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"missing: {sorted(missing)}")
            if extra:
                parts.append(f"unexpected: {sorted(extra)}")
            raise ValueError(f"emit() response mismatch ({'; '.join(parts)})")

    coerced: dict[str, float] = {}
    for name, value in responses.items():
        try:
            coerced[name] = float(value)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"emit(): response '{name}'={value!r} is not numeric ({e})"
            ) from None
        if not math.isfinite(coerced[name]):
            raise ValueError(
                f"emit(): response '{name}'={value!r} is not a finite number"
            )

    write_json_atomic(out_path, coerced)


def write_json_atomic(out_path: str, data: object) -> None:
    """Write *data* as JSON to *out_path* all at once: into a temporary file
    in the same directory, then renamed over *out_path*, so an interrupted
    write never leaves a partial file a runner would count as complete.
    """
    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    # A name of its own (not mkstemp's, which would make the file private).
    tmp = f"{out_path}.tmp-{os.getpid()}"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2, allow_nan=False)
        os.replace(tmp, out_path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def _join_option_values(argv: list[str], options: set[str]) -> list[str]:
    """Turn each ``--name value`` of a known option into ``--name=value``,
    so argparse takes a value starting with ``-`` (``-O2``) as the value."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] in options and i + 1 < len(argv):
            out.append(f"{argv[i]}={argv[i + 1]}")
            i += 2
        else:
            out.append(argv[i])
            i += 1
    return out
