# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Fuzz config.json and the command line: never a traceback (DOE-033).

Two fuzzers, both seeded and so repeatable:

* **Config fuzz.** Each case starts from a shipped template (one per design
  operation) and applies one to three structured mutations: a key removed,
  a value of the wrong type, empty factors or responses, a factor with a
  huge number of levels, unicode or duplicate names, odd constraints, an
  unknown operation, a config that is not an object or not JSON at all.
  Each mutated config goes through ``info``, ``generate --dry-run`` and
  ``generate``, and when that succeeds, synthetic results are written and
  ``status``, ``analyze``, ``optimize``, ``export-data`` and ``power`` run.
* **CLI fuzz.** Every option of every subcommand (read from the real
  parser, so a new option is fuzzed without a change here) is given each of
  a list of bad values, one option at a time, on top of a valid command;
  each required option is also left out in turn.

A command may succeed (0), fail with a message (1, a line starting
``Error:`` on stderr) or reject its usage (2, argparse's ``usage:``), and
nothing else: an exception escaping ``main()``, or a failing status with
no message, fails the case.

``DOE_FUZZ_CASES`` sets how many config cases run (default 120), and the
normal suite runs every CLI case without a bad value plus every
``DOE_FUZZ_CLI_EVERY``-th of the rest (default 8). The ``end-to-end`` CI job
runs 1000 config cases and every CLI case (``DOE_FUZZ_CLI_EVERY=1``).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import random
import signal
import shutil
from importlib.resources import files as pkg_files
from typing import Any

import pytest

from tests.end_to_end import has_error_line, run_doe

N_CONFIG_CASES = int(os.environ.get("DOE_FUZZ_CASES", "120"))
CLI_EVERY = int(os.environ.get("DOE_FUZZ_CLI_EVERY", "8"))

#: A template for each design operation the fuzzer starts from.
BASES = [
    "01_reactor_optimization",          # box_behnken
    "02_webapp_ab_testing",             # full_factorial
    "03_ml_hyperparameter_screening",   # fractional_factorial
    "04_database_performance_tuning",   # plackett_burman, constraints
    "05_material_formulation",          # latin_hypercube
    "06_distillation_column",           # central_composite
    "301_laser_cutting_parameters",     # definitive_screening
    "302_ceramic_glaze_firing",         # taguchi
    "303_pharmaceutical_tablet",        # d_optimal
    "304_concrete_admixture_blend",     # mixture_simplex_lattice
    "305_essential_oil_blend",          # mixture_simplex_centroid
]

#: Values of every JSON type, and some awkward ones of the right type.
WEIRD: list[Any] = [
    None, True, False, 0, -1, 1.5, 10 ** 9, -(10 ** 9), "", "x", " ",
    "température", "名前", "\U0001F600", "1e309", "NaN", "-0", [], [1, 2],
    ["a"], {}, {"a": 1}, [[]], [None],
]

NAMES = ["température", "名前", "a b", "a-b", "", " ", "1x", "x;rm -rf /",
         "\U0001F600", "class", "__import__", "a" * 300, "A", "a.b", "a=b",
         "a,b", "--out"]

CONSTRAINTS: list[Any] = [
    "", " ", "x >", "1 +", "__import__('os').system('true')", "open('x')",
    "nosuchfactor < 3", "1 > 2", "True", "1/0 > 0", "a" * 1000, 42, None,
    [], {}, {"expr": "x"}, "lambda: 1", "[i for i in range(10**9)]",
    "2 ** 2 ** 2 ** 2 ** 2 > 0", "'s' * 10**10 == ''",
]

OPERATIONS = [
    "full_factorial", "plackett_burman", "latin_hypercube",
    "central_composite", "fractional_factorial", "box_behnken",
    "definitive_screening", "taguchi", "d_optimal",
    "mixture_simplex_lattice", "mixture_simplex_centroid", "linear_sweep",
    "log_sweep", "split_plot", "nonsense", "", "FULL_FACTORIAL",
]

#: Seconds one command may take before the case counts as a hang.
TIMEOUT = 120


def _base(name: str) -> dict[str, Any]:
    path = pkg_files("doe").joinpath("use_cases", name, "config.json")
    return json.loads(path.read_text())


def _paths(cfg: dict[str, Any]) -> list[tuple[Any, Any]]:
    """Every (container, key) pair in the config, for set and delete."""
    out: list[tuple[Any, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                out.append((node, k))
                walk(v)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                out.append((node, i))
                walk(v)

    walk(cfg)
    return out


def _factors(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    f = cfg.get("factors")
    return [x for x in f if isinstance(x, dict)] if isinstance(f, list) else []


def _mutate(cfg: Any, rng: random.Random) -> Any:
    """Apply one structured mutation to *cfg* (a dict) and return it."""
    kind = rng.choice([
        "drop", "drop", "wrong_type", "wrong_type", "wrong_type",
        "empty_factors", "empty_responses", "huge_levels", "many_factors",
        "factor_name", "response_name", "duplicate", "constraint",
        "operation", "levels_mixed", "settings_number", "one_level",
    ])
    if not isinstance(cfg, dict):
        return cfg
    paths = _paths(cfg)
    factors = _factors(cfg)
    settings = cfg.get("settings") if isinstance(cfg.get("settings"), dict) else None
    if kind == "drop" and paths:
        node, key = rng.choice(paths)
        if isinstance(node, dict):
            del node[key]
        else:
            node.pop(key)
    elif kind == "wrong_type" and paths:
        node, key = rng.choice(paths)
        node[key] = copy.deepcopy(rng.choice(WEIRD))
    elif kind == "empty_factors":
        cfg["factors"] = []
    elif kind == "empty_responses":
        cfg["responses"] = []
    elif kind == "huge_levels" and factors:
        f = rng.choice(factors)
        n = rng.choice([50, 1000, 100_000])
        f["levels"] = [str(i) for i in range(n)]
    elif kind == "many_factors":
        n = rng.choice([12, 30, 64])
        cfg["factors"] = [{"name": f"f{i}", "levels": ["0", "1"]}
                          for i in range(n)]
    elif kind == "factor_name" and factors:
        rng.choice(factors)["name"] = rng.choice(NAMES)
    elif kind == "response_name" and isinstance(cfg.get("responses"), list) \
            and cfg["responses"] and isinstance(cfg["responses"][0], dict):
        rng.choice([r for r in cfg["responses"] if isinstance(r, dict)])["name"] = \
            rng.choice(NAMES)
    elif kind == "duplicate" and factors:
        cfg["factors"].append(copy.deepcopy(rng.choice(factors)))
    elif kind == "constraint":
        names = [f.get("name") for f in factors if isinstance(f.get("name"), str)]
        pool = CONSTRAINTS + ([f"{names[0]} < -1e9", f"{names[0]} > 0",
                               f"{names[0]} == 'x'"] if names else [])
        cfg["constraints"] = [copy.deepcopy(rng.choice(pool))
                              for _ in range(rng.randint(1, 3))]
    elif kind == "operation" and settings is not None:
        settings["operation"] = rng.choice(OPERATIONS)
    elif kind == "levels_mixed" and factors:
        rng.choice(factors)["levels"] = rng.choice([
            ["1", "abc"], ["5", "5"], ["-inf", "inf"], ["1e309", "0"],
            ["nan", "1"], [1, 2], [True, False], [None, 1], ["", ""],
            ["10", "1"], ["0.0", "1e-300"], [[1], [2]],
        ])
    elif kind == "settings_number" and settings is not None:
        key = rng.choice(["block_count", "lhs_samples", "sweep_points",
                          "min_resolution", "replicate_center",
                          "whole_plot_replicates"])
        settings[key] = rng.choice([0, -1, 1, 2, 7, 10 ** 6, 2.5, "3", "x",
                                    None, [], True])
    elif kind == "one_level" and factors:
        rng.choice(factors)["levels"] = rng.choice([["1"], [], "12", None])
    return cfg


def config_case(index: int) -> tuple[str, Any]:
    """Case *index*: (description, config object or raw text)."""
    rng = random.Random(index)
    base = BASES[index % len(BASES)]
    if index % 37 == 36:
        raw: Any = rng.choice(["", "{", "[]", "null", "3", '"x"', "{}",
                               '{"factors": {}}', "﻿{}", "{'a': 1}"])
        return f"{base} raw {raw!r}", raw
    cfg = _base(base)
    n = rng.randint(1, 3)
    for _ in range(n):
        cfg = _mutate(cfg, rng)
    return f"{base} x{n}", cfg


class _Hang(Exception):
    pass


def _alarm(signum: int, frame: Any) -> None:
    raise _Hang()


def run_checked(argv: list[str]) -> tuple[int, str, str]:
    """Run doe in-process under a timeout; fail the test on a traceback,
    a hang, or an exit status other than 0/1/2 or without its message."""
    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(TIMEOUT)
    try:
        status, out, err = run_doe(argv)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    where = f"doe {' '.join(argv)!r}"
    if "_Hang" in err:
        pytest.fail(f"{where} took more than {TIMEOUT} s")
    assert "Traceback (most recent call last)" not in out + err, \
        f"{where} raised:\n{err[-3000:]}"
    assert status in (0, 1, 2), f"{where} exited {status}:\n{err[-2000:]}"
    if status == 1:
        assert has_error_line(err), f"{where} exited 1 with no 'Error:' line:\n{err}"
    if status == 2:
        assert "usage:" in err or has_error_line(err), \
            f"{where} exited 2 with no usage message:\n{err}"
    return status, out, err


def _write_results(root: str) -> None:
    """Synthetic results for every run of the design generate saved."""
    with open(os.path.join(root, "config.json")) as f:
        cfg = json.load(f)
    names = [r["name"] for r in cfg.get("responses", [])
             if isinstance(r, dict) and isinstance(r.get("name"), str)]
    rng = random.Random(0)
    for dirpath, _, files in os.walk(root):
        if "design_matrix.json" not in files:
            continue
        with open(os.path.join(dirpath, "design_matrix.json")) as f:
            matrix = json.load(f)
        for run in matrix["runs"]:
            with open(os.path.join(dirpath, f"run_{run['run_id']}.json"), "w") as f:
                json.dump({n: rng.uniform(0, 100) for n in names}, f)


@pytest.mark.parametrize("index", range(N_CONFIG_CASES))
def test_config_fuzz(index: int, tmp_path, monkeypatch) -> None:
    desc, cfg = config_case(index)
    monkeypatch.chdir(tmp_path)
    with open("config.json", "w", encoding="utf-8") as f:
        f.write(cfg if isinstance(cfg, str) else json.dumps(cfg, ensure_ascii=False))
    c = ["--config", "config.json"]
    run_checked(["info", *c])
    run_checked(["generate", *c, "--dry-run", "--seed", "1"])
    status, _, _ = run_checked(["generate", *c, "--seed", "1", "--output", "run.sh"])
    if status != 0:
        return
    _write_results(str(tmp_path))
    run_checked(["status", *c])
    run_checked(["analyze", *c, "--no-plots", "--no-report"])
    run_checked(["optimize", *c])
    run_checked(["export-data", *c, "--output", "data.csv"])
    run_checked(["power", *c])


# --------------------------------------------------------------------- CLI

#: Bad values given, one at a time, to each option that takes a value.
BAD_VALUES = ["", "abc", "-1", "0", "99999999999", "1e309", "nan", "-inf",
              "ü名", "/nonexistent/dir/x", ".", "--config", "a=b,c", "1:2:3"]

#: A valid value for each option that needs one on the baseline command.
VALID = {
    "--config": ["config.json"], "--func": ["synth.py:run"],
    "--params": ["k:0:1"], "--baseline": ["results"],
    "--candidate": ["results"], "--sessions": ["results"],
    "--session": ["results"], "--output": ["out.file"],
    "--type": ["center_points"], "--run": ["1"], "--at": ["temperature=175"],
    "--factors": ["3"], "--budget": ["16"], "--template": ["reactor_optimization"],
}

#: Commands left out: serve would start a server and block.
SKIP_COMMANDS = {"serve"}


def _capture_parser() -> argparse.ArgumentParser:
    """The parser doe.cli.main() builds, caught as it starts parsing."""
    from doe.cli import main

    captured: list[argparse.ArgumentParser] = []

    def grab(self: argparse.ArgumentParser, *a: Any, **k: Any) -> None:
        captured.append(self)
        raise _Hang()

    orig = argparse.ArgumentParser.parse_args
    argparse.ArgumentParser.parse_args = grab  # type: ignore[method-assign]
    try:
        main()
    except _Hang:
        pass
    finally:
        argparse.ArgumentParser.parse_args = orig  # type: ignore[method-assign]
    return captured[0]


def _subcommands() -> dict[str, argparse.ArgumentParser]:
    parser = _capture_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("no subcommands")  # pragma: no cover


def cli_cases() -> list[tuple[str, list[str]]]:
    """(id, argv) for every option-and-bad-value pair and missing option."""
    cases: list[tuple[str, list[str]]] = [
        ("bare", []), ("unknown", ["nosuchcommand"]), ("version", ["--version"]),
    ]
    for name, sub in sorted(_subcommands().items()):
        if name in SKIP_COMMANDS:
            continue
        required = [a for a in sub._actions if a.required and a.option_strings]
        groups = [g for g in sub._mutually_exclusive_groups if g.required]
        base: list[str] = [name]
        for a in required:
            base += [a.option_strings[0], *VALID[a.option_strings[0]]]
        for g in groups:
            opt = g._group_actions[0].option_strings[0]
            base += [opt, *VALID[opt]]
        cases.append((f"{name} valid", base))
        for a in required:
            opt = a.option_strings[0]
            i = base.index(opt)
            cases.append((f"{name} without {opt}",
                          base[:i] + base[i + 1 + len(VALID[opt]):]))
        for a in sub._actions:
            if not a.option_strings or a.nargs == 0 or a.option_strings[0] == "-h":
                continue
            opt = a.option_strings[0]
            for bad in BAD_VALUES:
                argv = list(base)
                if opt in argv:
                    i = argv.index(opt)
                    argv[i + 1:i + 1 + len(VALID[opt])] = [bad]
                else:
                    argv += [opt, bad]
                cases.append((f"{name} {opt}={bad!r}", argv))
    return cases


@pytest.fixture(scope="module")
def cli_workspace(tmp_path_factory) -> str:
    """A reactor template with a design, results and a synthetic simulator."""
    root = tmp_path_factory.mktemp("cli")
    cwd = os.getcwd()
    os.chdir(root)
    try:
        run_doe(["init", "--template", "reactor_optimization"])
    finally:
        os.chdir(cwd)
    work = os.path.join(root, "reactor_optimization")
    os.chdir(work)
    try:
        assert run_doe(["generate", "--config", "config.json", "--seed", "1"])[0] == 0
    finally:
        os.chdir(cwd)
    _write_results(work)
    with open(os.path.join(work, "synth.py"), "w") as f:
        f.write("def run(factors, **params):\n"
                "    return {'yield': 1.0, 'purity': 2.0, 'cost': 3.0}\n")
    return work


_ALL_CLI_CASES = cli_cases()
_CLI_CASES = [c for i, c in enumerate(_ALL_CLI_CASES)
              if "=" not in c[0] or i % CLI_EVERY == 0]


@pytest.mark.parametrize("argv", [c[1] for c in _CLI_CASES],
                         ids=[c[0] for c in _CLI_CASES])
def test_cli_fuzz(argv: list[str], cli_workspace: str, tmp_path, monkeypatch) -> None:
    # Each case works on its own copy, so one case's writes can't upset the next.
    work = tmp_path / "w"
    shutil.copytree(cli_workspace, work, symlinks=True)
    monkeypatch.chdir(work)
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    run_checked(argv)


def test_fuzz_counts() -> None:
    """The fuzzers cover what they claim (and say how much, with -s)."""
    commands = set(_subcommands()) - SKIP_COMMANDS
    covered = {argv[0] for _, argv in _CLI_CASES if argv and argv[0] in commands}
    assert covered == commands
    print(f"\n{N_CONFIG_CASES} config cases, {len(_CLI_CASES)} of "
          f"{len(_ALL_CLI_CASES)} CLI cases")
