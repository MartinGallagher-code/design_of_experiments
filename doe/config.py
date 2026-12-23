# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
from __future__ import annotations

import difflib
import json
import math
import os
import sys
from typing import TYPE_CHECKING, Any, cast
from .models import DOEConfig, Factor, ResponseVar, RunnerConfig

if TYPE_CHECKING:
    from .adaptive import AdaptiveConfig

SUPPORTED_OPERATIONS = {
    "full_factorial",
    "plackett_burman",
    "latin_hypercube",
    "central_composite",
    "fractional_factorial",
    "box_behnken",
    "definitive_screening",
    "taguchi",
    "d_optimal",
    "mixture_simplex_lattice",
    "mixture_simplex_centroid",
    "linear_sweep",
    "log_sweep",
    "split_plot",
}

FACTOR_TYPES = ("continuous", "ordinal", "categorical")
FACTOR_DTYPES = ("", "int", "float")
FACTOR_ROLES = ("subplot", "whole_plot")

ADAPTIVE_STRATEGIES = (
    "refine", "explore", "balanced", "model_guided", "bayesian", "multi_objective",
)

# The keys load_config reads, section by section.  Keys beginning with "_"
# are comments and are never checked.  "metadata" and "fixed_factors" are
# free-form, so their keys are not checked either.
_TOP_KEYS = (
    "metadata", "factors", "fixed_factors", "static_settings", "responses",
    "constraints", "settings", "runner", "adaptive",
)
_FACTOR_KEYS = ("name", "levels", "type", "description", "unit", "dtype", "role")
_RESPONSE_KEYS = ("name", "optimize", "unit", "description", "weight", "bounds",
                  "sn_ratio")
_SETTINGS_KEYS = (
    "operation", "block_count", "test_script", "out_directory",
    "processed_directory", "lhs_samples", "sweep_points", "min_resolution",
    "replicate_center", "whole_plot_replicates",
)
_RUNNER_KEYS = ("arg_style",)
_ADAPTIVE_KEYS = (
    "strategy", "batch_size", "stopping_effect_threshold",
    "stopping_power_threshold", "stopping_max_phases", "response_name",
)

# Names other tools use for a key doehelper spells differently.
_KEY_ALIASES = {
    "objective": "optimize",
    "goal": "optimize",
    "fixed": "fixed_factors",
    "design": "settings.operation",
}

# Set by the CLI's --strict flag: unknown keys become errors, not warnings.
STRICT_KEYS = False


def load_config(
    path: str, strict: bool = True, strict_keys: bool | None = None,
) -> DOEConfig:
    """Read, check and return the config at *path*.

    *strict* warns when ``test_script`` does not exist.  *strict_keys* makes
    an unknown key an error instead of a warning; ``None`` uses
    ``STRICT_KEYS``, which the CLI's ``--strict`` flag sets.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"Config file not found: '{path}'")
    with open(path) as f:
        try:
            raw = json.load(f)
        except json.JSONDecodeError as e:
            raise json.JSONDecodeError(
                f"Invalid JSON in '{path}': {e.msg}", e.doc, e.pos
            ) from None

    if not isinstance(raw, dict):
        raise ValueError(f"'{path}' must hold a JSON object, not {type(raw).__name__}")
    _check_types(raw)
    _check_unknown_keys(raw, STRICT_KEYS if strict_keys is None else strict_keys)

    factors = _parse_factors(raw.get("factors", []))
    fixed_factors = _parse_fixed_factors(raw)
    responses = _parse_responses(raw.get("responses", []))
    settings = raw.get("settings", {})
    metadata = raw.get("metadata", {})
    runner = _parse_runner(raw.get("runner", {}))

    adaptive = _parse_adaptive(raw.get("adaptive", None))

    cfg = DOEConfig(
        factors=factors,
        fixed_factors=fixed_factors,
        responses=responses,
        block_count=settings.get("block_count", 1),
        test_script=settings.get("test_script", ""),
        operation=settings.get("operation", "full_factorial"),
        processed_directory=settings.get("processed_directory", ""),
        out_directory=settings.get("out_directory", ""),
        lhs_samples=settings.get("lhs_samples", 0),
        sweep_points=settings.get("sweep_points", 0),
        min_resolution=int(settings.get("min_resolution", 0)),
        replicate_center=int(settings.get("replicate_center", 0)),
        whole_plot_replicates=max(1, int(settings.get("whole_plot_replicates", 1))),
        constraints=list(raw.get("constraints", []) or []),
        metadata=metadata,
        runner=runner,
        adaptive=adaptive,
    )

    _validate_config(cfg, strict=strict)
    return cfg


_JSON_TYPE = {
    dict: "an object", list: "a list", str: "a string", int: "a whole number",
    float: "a number", bool: "true or false", type(None): "null",
}


def _what(value: object) -> str:
    return f"{_JSON_TYPE.get(type(value), type(value).__name__)} ({json.dumps(value)[:60]})"


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_scalar(value: object) -> bool:
    return isinstance(value, (str, int, float, bool))


def _need(ok: bool, where: str, wanted: str, value: object) -> None:
    """Refuse a value of the wrong JSON type: names the type it has."""
    if not ok:
        raise ValueError(f"{where} must be {wanted}, not {_what(value)}")


def _need_value(ok: bool, where: str, wanted: str, value: object) -> None:
    """Refuse a value of the right type that is out of range: names the
    value alone ("must be 0 or more, not -3"), not its type, which is the
    one asked for."""
    if not ok:
        raise ValueError(f"{where} must be {wanted}, not {json.dumps(value)[:60]}")


def _check_types(raw: dict[str, Any]) -> None:
    """Reject a config whose sections or values have the wrong JSON type.

    Each used to reach the parser and fail there with a traceback (a
    TypeError or AttributeError) instead of a message (DOE-033).
    """
    for key in ("metadata", "settings", "runner", "fixed_factors"):
        if key in raw:
            _need(isinstance(raw[key], dict), f"'{key}'", "an object", raw[key])
    for key in ("factors", "responses", "static_settings"):
        if key in raw:
            _need(isinstance(raw[key], list), f"'{key}'", "a list", raw[key])
    if raw.get("constraints") is not None:
        _need(isinstance(raw["constraints"], list), "'constraints'", "a list",
              raw["constraints"])
        for c in raw["constraints"]:
            _need(isinstance(c, str), "each constraint", "a string expression", c)
    for s in raw.get("static_settings", []):
        _need(isinstance(s, str), "each static_settings entry", "a string", s)
    for k, v in raw.get("fixed_factors", {}).items():
        if not k.startswith("_"):
            _need(_is_scalar(v), f"fixed_factors '{k}'", "a string or number", v)

    for i, item in enumerate(raw.get("factors", [])):
        where = f"factor {i + 1}"
        if isinstance(item, list):
            _need(bool(item) and isinstance(item[0], str) and item[0] != "",
                  f"{where}'s first entry (its name)", "a non-empty string",
                  item[0] if item else item)
            for lv in item[1:]:
                _need(_is_scalar(lv), f"each level of factor '{item[0]}'",
                      "a string or number", lv)
            continue
        _need(isinstance(item, dict), where, "an object", item)
        name = item.get("name")
        _need(isinstance(name, str) and name != "", f"{where}'s 'name'",
              "a non-empty string", name)
        where = f"factor '{name}'"
        levels = item.get("levels", [])
        _need(isinstance(levels, list), f"{where}'s 'levels'", "a list", levels)
        for lv in levels:
            _need(_is_scalar(lv), f"each level of {where}", "a string or number", lv)
        for key in ("type", "description", "unit", "dtype", "role"):
            if key in item:
                _need(isinstance(item[key], str), f"{where}'s '{key}'",
                      "a string", item[key])

    for i, item in enumerate(raw.get("responses", [])):
        where = f"response {i + 1}"
        if isinstance(item, str):
            continue
        _need(isinstance(item, dict), where, "an object or a name", item)
        name = item.get("name")
        _need(isinstance(name, str) and name != "", f"{where}'s 'name'",
              "a non-empty string", name)
        where = f"response '{name}'"
        for key in ("optimize", "unit", "description", "sn_ratio"):
            if key in item:
                _need(isinstance(item[key], str), f"{where}'s '{key}'",
                      "a string", item[key])
        # Derringer-Suich desirabilities and their weighted geometric mean
        # lie in [0, 1] only with weights above 0 and low below high: a
        # negative weight made D exceed 1 and recommended the worst setting
        # (DOE-034 F30).
        if "weight" in item:
            _need(_is_number(item["weight"]), f"{where}'s 'weight'", "a number",
                  item["weight"])
            _need_value(item["weight"] > 0, f"{where}'s 'weight'", "a number above 0",
                  item["weight"])
        bounds = item.get("bounds")
        if bounds is not None:
            _need(isinstance(bounds, list) and len(bounds) == 2
                  and all(_is_number(b) for b in bounds),
                  f"{where}'s 'bounds'", "a list of two numbers [low, high]",
                  bounds)
            _need_value(bounds[0] < bounds[1], f"{where}'s 'bounds'",
                  "[low, high] with low below high", bounds)

    settings = raw.get("settings", {})
    for key in ("operation", "test_script", "out_directory", "processed_directory"):
        if key in settings:
            _need(isinstance(settings[key], str), f"settings.{key}", "a string",
                  settings[key])
    for key in ("block_count", "lhs_samples", "sweep_points", "min_resolution",
                "replicate_center", "whole_plot_replicates"):
        if key in settings:
            _need(_is_int(settings[key]), f"settings.{key}", "a whole number",
                  settings[key])
            _need_value(settings[key] >= 0, f"settings.{key}", "0 or more",
                  settings[key])
    runner = raw.get("runner", {})
    if "arg_style" in runner:
        _need(isinstance(runner["arg_style"], str), "runner.arg_style", "a string",
              runner["arg_style"])

    adaptive = raw.get("adaptive")
    if adaptive is None:
        return
    _need(isinstance(adaptive, dict), "'adaptive'", "an object or null", adaptive)
    if "strategy" in adaptive:
        _need(isinstance(adaptive["strategy"], str), "adaptive.strategy",
              "a string", adaptive["strategy"])
    if adaptive.get("response_name") is not None:
        _need(isinstance(adaptive["response_name"], str), "adaptive.response_name",
              "a string", adaptive["response_name"])
    for key in ("batch_size", "stopping_max_phases"):
        if key in adaptive:
            _need(_is_int(adaptive[key]), f"adaptive.{key}", "a whole number",
                  adaptive[key])
            _need_value(adaptive[key] >= 1, f"adaptive.{key}", "1 or more",
                        adaptive[key])
    for key in ("stopping_effect_threshold", "stopping_power_threshold"):
        if key in adaptive:
            _need(_is_number(adaptive[key]), f"adaptive.{key}", "a number",
                  adaptive[key])


def _parse_factors(raw: list[Any]) -> list[Factor]:
    factors: list[Factor] = []
    for item in raw:
        if isinstance(item, dict):
            name = item.get("name")
            levels = item.get("levels", [])
            if not name or len(levels) < 2:
                raise ValueError(f"Factor must have a name and at least 2 levels: {item}")
            factors.append(Factor(
                name=name,
                levels=[str(l) for l in levels],
                type=_factor_type(name, item, levels),
                description=item.get("description", ""),
                unit=item.get("unit", ""),
                dtype=_factor_choice(name, item, "dtype", FACTOR_DTYPES, ""),
                role=_factor_choice(name, item, "role", FACTOR_ROLES, "subplot"),
            ))
        elif isinstance(item, list):
            # legacy array format: ["name", "val1", "val2", ...]
            if not item or len(item) < 2:
                raise ValueError(f"Factor must have a name and at least one level: {item}")
            # Strings, as the object form makes them: a JSON number crashed
            # every command that prints or passes on a level (DOE-042).
            factors.append(Factor(name=item[0], levels=[str(lv) for lv in item[1:]]))
            try:
                [float(lv) for lv in item[1:]]
            except (TypeError, ValueError):
                continue
            print(
                f"Warning: factor '{item[0]}' (list form) has numeric levels and "
                f"is taken as categorical. Use the object form with "
                f"\"type\": \"continuous\" for a numeric range.",
                file=sys.stderr,
            )
        else:
            raise ValueError(f"Unexpected factor format: {item}")
    return factors


def _factor_type(name: str, item: dict[str, Any], levels: list[Any]) -> str:
    """Return the factor's checked ``type``.

    A factor whose levels are all numbers must say what they are: a numeric
    range (continuous), ordered steps (ordinal) or labels (categorical).
    Without a type it used to be taken as categorical, silently.
    """
    if "type" not in item:
        try:
            [float(lv) for lv in levels]
        except (TypeError, ValueError):
            return "categorical"
        raise ValueError(
            f"Factor '{name}' has numeric levels {levels} but no 'type'. "
            f"Set \"type\" to one of {', '.join(FACTOR_TYPES)} "
            f"(continuous for a numeric range)."
        )
    ftype = item["type"]
    if ftype not in FACTOR_TYPES:
        hint = _suggest(str(ftype), FACTOR_TYPES)
        raise ValueError(
            f"Factor '{name}' has unknown type '{ftype}'"
            + (f" (did you mean '{hint}'?)" if hint else "")
            + f". Choose from: {', '.join(FACTOR_TYPES)}."
        )
    if ftype == "continuous":
        # A continuous factor is a numeric range. Text levels used to be
        # coded as if they were numbers, and optimize then recommended a
        # coded value such as -1 for a factor whose settings are words
        # (DOE-034 F28). Ordinal levels may be ordered labels.
        # NaN and infinity are no ends for a range.
        try:
            numeric = all(math.isfinite(float(lv)) for lv in levels)
        except (TypeError, ValueError):
            numeric = False
        if not numeric:
            raise ValueError(
                f"Factor '{name}' is continuous (a numeric range) but its "
                f"levels {[str(lv) for lv in levels]} are not all numbers. "
                f"Use \"type\": \"categorical\" (or \"ordinal\" for ordered "
                f"labels), or give numeric levels."
            )
    return str(ftype)


def _factor_choice(
    name: str, item: dict[str, Any], key: str, allowed: tuple[str, ...],
    default: str,
) -> str:
    """Return the factor's *key* (``dtype`` or ``role``), checked.

    An unknown value used to be accepted silently: a ``dtype`` of
    ``"integer"`` was taken as ``"float"``, and a ``role`` of ``"wholeplot"``
    as a subplot (DOE-034 F29). Case and surrounding spaces are ignored, as
    ``is_whole_number`` always ignored them for ``dtype``.
    """
    value = str(item.get(key, default))
    if value.strip().lower() in allowed:
        return value.strip().lower()
    hint = _suggest(value.strip().lower(), tuple(a for a in allowed if a))
    raise ValueError(
        f"Factor '{name}' has unknown {key} '{value}'"
        + (f" (did you mean '{hint}'?)" if hint else "")
        + f". Choose from: {', '.join(a or chr(34) * 2 for a in allowed)}."
    )


def _suggest(key: str, known: tuple[str, ...]) -> str | None:
    """Return the known key closest to *key*, or None."""
    close = difflib.get_close_matches(key, known, n=1, cutoff=0.6)
    return close[0] if close else None


def _unknown_in(
    section: object, known: tuple[str, ...], where: str,
) -> list[str]:
    """Describe each key of *section* that is not in *known*."""
    if not isinstance(section, dict):
        return []
    found: list[str] = []
    for key in section:
        if key.startswith("_") or key in known:
            continue
        hint = _KEY_ALIASES.get(key) or _suggest(key, known)
        if hint is None and where == "top level" and key in _SETTINGS_KEYS:
            hint = f"settings.{key}"
        found.append(
            f"unknown key '{key}' in {where}"
            + (f" (did you mean '{hint}'?)" if hint else "")
        )
    return found


def _check_unknown_keys(raw: dict[str, Any], strict: bool) -> None:
    """Warn about (or, when *strict*, reject) keys load_config never reads.

    A misspelt key used to be dropped silently and its default used:
    'operaton' ran a full factorial, 'optimise' maximised a response.
    """
    problems = _unknown_in(raw, _TOP_KEYS, "top level")
    for i, f in enumerate(raw.get("factors") or []):
        label = f.get("name", i) if isinstance(f, dict) else i
        problems += _unknown_in(f, _FACTOR_KEYS, f"factor '{label}'")
    for i, r in enumerate(raw.get("responses") or []):
        label = r.get("name", i) if isinstance(r, dict) else i
        problems += _unknown_in(r, _RESPONSE_KEYS, f"response '{label}'")
    problems += _unknown_in(raw.get("settings"), _SETTINGS_KEYS, "settings")
    problems += _unknown_in(raw.get("runner"), _RUNNER_KEYS, "runner")
    problems += _unknown_in(raw.get("adaptive"), _ADAPTIVE_KEYS, "adaptive")
    if not problems:
        return
    if strict:
        raise ValueError(
            "config has unknown keys (--strict): " + "; ".join(problems)
        )
    for p in problems:
        print(f"Warning: {p}; it is ignored.", file=sys.stderr)


def _parse_fixed_factors(raw: dict[str, Any]) -> dict[str, str]:
    if "fixed_factors" in raw:
        return {k: str(v) for k, v in raw["fixed_factors"].items()
                if not k.startswith("_")}
    # Legacy: convert static_settings list of "--key=value" strings
    result: dict[str, str] = {}
    for s in raw.get("static_settings", []):
        s = s.strip()
        if s.startswith("--"):
            s = s[2:]
        if "=" in s:
            k, v = s.split("=", 1)
            result[k] = v
    return result


def _parse_responses(raw: list[Any]) -> list[ResponseVar]:
    if not raw:
        return [ResponseVar(name="response")]
    responses: list[ResponseVar] = []
    for item in raw:
        if isinstance(item, dict):
            name = item.get("name")
            if not name:
                raise ValueError(f"Response must have a name: {item}")
            responses.append(ResponseVar(
                name=name,
                optimize=item.get("optimize", "maximize"),
                unit=item.get("unit", ""),
                description=item.get("description", ""),
                weight=float(item.get("weight", 1.0)),
                bounds=item.get("bounds"),
                sn_ratio=item.get("sn_ratio"),
            ))
        elif isinstance(item, str):
            responses.append(ResponseVar(name=item))
        else:
            raise ValueError(f"Unexpected response format: {item}")
    return responses


def _parse_runner(raw: dict[str, Any]) -> RunnerConfig:
    # A "result_file" key (doehelper 0.7.0 and earlier wrote one) is not a
    # known key, so it draws the unknown-key warning and is ignored: results
    # are always run_<id>.json.
    return RunnerConfig(
        arg_style=raw.get("arg_style", "double-dash"),
    )


def _parse_adaptive(raw: dict[str, Any] | None) -> object:
    """Parse optional adaptive experimentation settings."""
    if raw is None:
        return None
    from doe.adaptive import AdaptiveConfig
    return AdaptiveConfig(
        strategy=raw.get("strategy", "refine"),
        batch_size=raw.get("batch_size", 4),
        stopping_effect_threshold=float(raw.get("stopping_effect_threshold", 0.0)),
        stopping_power_threshold=float(raw.get("stopping_power_threshold", 0.0)),
        stopping_max_phases=int(raw.get("stopping_max_phases", 10)),
        response_name=raw.get("response_name"),
    )


def _is_sweep_factor(f: Factor) -> bool:
    """Return True if this factor should be expanded by a sweep operation.

    A factor is swept when it has exactly 2 levels that can be interpreted
    as a numeric (min, max) range.  Categorical factors are never swept —
    their levels are discrete choices.  Factors with >2 levels or
    non-numeric levels are kept as-is (passed through to the full factorial
    cross).
    """
    if f.type == "categorical":
        return False
    if len(f.levels) != 2:
        return False
    try:
        float(f.levels[0])
        float(f.levels[1])
        return True
    except ValueError:
        return False


def check_adaptive(acfg: AdaptiveConfig, response_names: list[str]) -> None:
    """Reject an unknown adaptive strategy or a response_name that names no
    response.  Each used to fall back silently: to ``balanced`` and to the
    first response."""
    if acfg.strategy not in ADAPTIVE_STRATEGIES:
        hint = _suggest(str(acfg.strategy), ADAPTIVE_STRATEGIES)
        raise ValueError(
            f"adaptive.strategy '{acfg.strategy}' is invalid"
            + (f" (did you mean '{hint}'?)" if hint else "")
            + f". Choose from: {', '.join(ADAPTIVE_STRATEGIES)}"
        )
    if acfg.response_name is not None and acfg.response_name not in response_names:
        raise ValueError(
            f"adaptive.response_name '{acfg.response_name}' is not a response. "
            f"Choose from: {', '.join(response_names)}"
        )


def _validate_config(cfg: DOEConfig, strict: bool = True) -> None:
    if cfg.operation not in SUPPORTED_OPERATIONS:
        raise ValueError(
            f"Unsupported operation '{cfg.operation}'. "
            f"Choose from: {sorted(SUPPORTED_OPERATIONS)}"
        )

    if not cfg.factors:
        raise ValueError("At least one factor is required.")

    names = [f.name for f in cfg.factors]
    if len(names) != len(set(names)):
        raise ValueError(f"Factor names must be unique, got: {names}")

    if cfg.block_count < 1:
        raise ValueError(f"block_count must be >= 1, got {cfg.block_count}")

    if cfg.operation == "split_plot":
        whole_plot_factors = [f for f in cfg.factors if f.role == "whole_plot"]
        subplot_factors = [f for f in cfg.factors if f.role != "whole_plot"]
        if len(whole_plot_factors) != 1:
            raise ValueError(
                f"split_plot requires exactly one factor with role='whole_plot', "
                f"got {len(whole_plot_factors)}: "
                f"{[f.name for f in whole_plot_factors]}"
            )
        if not subplot_factors:
            raise ValueError(
                "split_plot requires at least one subplot factor "
                "(role='subplot' or unset)."
            )

    if cfg.operation == "plackett_burman":
        for f in cfg.factors:
            if len(f.levels) != 2:
                raise ValueError(
                    f"Plackett-Burman requires exactly 2 levels per factor, "
                    f"but factor '{f.name}' has {len(f.levels)}: {f.levels}"
                )

    if cfg.operation == "fractional_factorial":
        for f in cfg.factors:
            if len(f.levels) != 2:
                raise ValueError(
                    f"Fractional factorial requires exactly 2 levels per factor, "
                    f"but factor '{f.name}' has {len(f.levels)}: {f.levels}"
                )

    if cfg.operation == "box_behnken":
        if len(cfg.factors) < 3:
            raise ValueError(
                f"Box-Behnken requires at least 3 factors, "
                f"but only {len(cfg.factors)} were provided."
            )
        for f in cfg.factors:
            if len(f.levels) != 2:
                raise ValueError(
                    f"Box-Behnken requires exactly 2 levels (low, high) per factor, "
                    f"but factor '{f.name}' has {len(f.levels)}: {f.levels}"
                )
            try:
                float(f.levels[0])
                float(f.levels[1])
            except ValueError:
                raise ValueError(
                    f"Box-Behnken requires numeric levels, "
                    f"but factor '{f.name}' has non-numeric levels: {f.levels}"
                )

    if cfg.operation == "central_composite":
        if len(cfg.factors) < 2:
            raise ValueError(
                f"Central composite requires at least 2 factors, "
                f"but only {len(cfg.factors)} were provided."
            )
        for f in cfg.factors:
            if len(f.levels) not in (2, 3):
                raise ValueError(
                    f"Central composite requires 2 levels (low, high) or 3 levels "
                    f"(low, center, high) per factor, "
                    f"but factor '{f.name}' has {len(f.levels)}: {f.levels}"
                )
            try:
                numeric = [float(lv) for lv in f.levels]
            except ValueError:
                raise ValueError(
                    f"Central composite requires numeric levels, "
                    f"but factor '{f.name}' has non-numeric levels: {f.levels}"
                )
            if len(numeric) == 3:
                lo, mid, hi = numeric
                if not (min(lo, hi) <= mid <= max(lo, hi)):
                    raise ValueError(
                        f"Central composite center level must lie between low and high, "
                        f"but factor '{f.name}' has levels: {f.levels}"
                    )

    if cfg.operation in ("central_composite", "box_behnken"):
        # Centre and star points lie between the levels, which only means
        # something on a numeric axis; a categorical factor's levels are
        # labels, and a centre value such as "15" would be coded as a label.
        for f in cfg.factors:
            if f.type == "categorical":
                raise ValueError(
                    f"{cfg.operation} needs numeric factors, but factor '{f.name}' "
                    f"is categorical (levels {f.levels}). Give it "
                    f"\"type\": \"continuous\" (or \"ordinal\")."
                )

    if cfg.operation == "definitive_screening":
        if len(cfg.factors) < 3:
            raise ValueError(
                f"Definitive Screening Design requires at least 3 factors, "
                f"but only {len(cfg.factors)} were provided."
            )
        for f in cfg.factors:
            if len(f.levels) != 2:
                raise ValueError(
                    f"Definitive Screening Design requires exactly 2 levels (low, high) per factor, "
                    f"but factor '{f.name}' has {len(f.levels)}: {f.levels}"
                )
            if f.type == "categorical":
                continue  # held at one of its two levels, which may be words
            try:
                float(f.levels[0])
                float(f.levels[1])
            except ValueError:
                raise ValueError(
                    f"Definitive Screening Design requires numeric levels, unless "
                    f"the factor's type is categorical, "
                    f"but factor '{f.name}' has non-numeric levels: {f.levels}"
                )

    if cfg.operation == "linear_sweep":
        for f in cfg.factors:
            if not _is_sweep_factor(f):
                continue  # non-numeric or >2 levels pass through as-is
            try:
                float(f.levels[0])
                float(f.levels[1])
            except ValueError:
                raise ValueError(
                    f"linear_sweep requires numeric levels for 2-level factors, "
                    f"but factor '{f.name}' has non-numeric levels: {f.levels}"
                )

    if cfg.operation == "log_sweep":
        for f in cfg.factors:
            if not _is_sweep_factor(f):
                continue  # non-numeric or >2 levels pass through as-is
            try:
                low = float(f.levels[0])
                high = float(f.levels[1])
                if low <= 0 or high <= 0:
                    raise ValueError(
                        f"log_sweep requires positive levels, "
                        f"but factor '{f.name}' has levels: {f.levels}"
                    )
            except ValueError as e:
                if "log_sweep requires positive" in str(e):
                    raise
                raise ValueError(
                    f"log_sweep requires numeric positive levels, "
                    f"but factor '{f.name}' has non-numeric levels: {f.levels}"
                )

    response_names = [r.name for r in cfg.responses]
    if len(response_names) != len(set(response_names)):
        raise ValueError(f"Response names must be unique, got: {response_names}")

    valid_optimize = {"maximize", "minimize"}
    for r in cfg.responses:
        if r.optimize not in valid_optimize:
            raise ValueError(
                f"Response '{r.name}' has invalid optimize='{r.optimize}'. "
                f"Choose from: {sorted(valid_optimize)}"
            )

    from .taguchi import SN_CHOICES
    for r in cfg.responses:
        if r.sn_ratio is not None and r.sn_ratio not in SN_CHOICES:
            raise ValueError(
                f"Response '{r.name}' has invalid sn_ratio='{r.sn_ratio}'. "
                f"Choose from: {', '.join(SN_CHOICES)}"
            )

    if cfg.adaptive is not None:
        check_adaptive(cast("AdaptiveConfig", cfg.adaptive), response_names)

    valid_arg_styles = {"double-dash", "env", "positional"}
    if cfg.runner.arg_style not in valid_arg_styles:
        raise ValueError(
            f"runner.arg_style '{cfg.runner.arg_style}' is invalid. "
            f"Choose from: {sorted(valid_arg_styles)}"
        )

    if strict and cfg.test_script and not os.path.exists(cfg.test_script):
        print(
            f"Warning: test_script '{cfg.test_script}' does not exist. "
            "The generated script may not run correctly.",
            file=sys.stderr,
        )

    overlap = sorted(set(f.name for f in cfg.factors) & set(cfg.fixed_factors))
    if overlap:
        print(
            f"Warning: name(s) appear in both 'factors' and 'fixed_factors': "
            f"{', '.join(overlap)}. The runner will pass each value twice and "
            f"the design's variation will be overridden by the fixed value. "
            f"Remove from one section.",
            file=sys.stderr,
        )
