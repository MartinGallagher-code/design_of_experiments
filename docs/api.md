# Public API Reference

This document defines the stable public API for DOE Helper and backward compatibility guarantees.

## Stability Guarantees

### Stable API (Semver Protected)

Functions and classes documented here are part of the public API. Breaking changes are only introduced in major version releases and are announced in the CHANGELOG.

**Stable modules:**
- `doe.config`: Configuration loading and validation
- `doe.design`: Design matrix generation
- `doe.models`: Data structures and result types (`DOEConfig`, `DesignMatrix`, `AnalysisReport`, ...)
- `doe.analysis`: Design analysis and statistics
- `doe.rsm`: Response surface modeling (`fit_rsm`, `optimize_surface`, `steepest_ascent`, and the `RSMModel` that `fit_rsm` returns, which lives in `doe.rsm`, not `doe.models`)
- `doe.report`: The HTML report (`generate_report`)
- `doe.runner`: Helpers for your own test script (`parse_factors`, `emit`); every Python test script that `doe scaffold-test` and `doe init --with-test` write imports them
- `doe.codegen`: Script generation

**Stable CLI commands:**
- All subcommands and their primary options documented in `docs/commands.md`
- Flag names and meanings are stable across MINOR versions

### Internal API (No Guarantees)

Functions and classes prefixed with `_` (underscore) are private/internal and may change without notice:

```python
from doe.analysis import _load_all_results  # PRIVATE - not stable
from doe.design import _full_factorial       # PRIVATE - not stable
```

**How to identify private APIs:**
- Function/class name starts with `_`
- Located in a module not listed above as stable, or not documented

### Undocumented Parameters

Parameters not mentioned in docs or examples are implementation details and may change.

## Core Public APIs

The examples on this page run as one script, in order, from a directory
holding this `config.json` (the test suite runs them exactly so, in
`tests/test_api_docs.py`):

```json
{
  "metadata": {"name": "Reactor yield"},
  "factors": [
    {"name": "temperature", "type": "continuous", "levels": ["100", "200"], "unit": "C"},
    {"name": "pressure", "type": "continuous", "levels": ["1", "5"], "unit": "atm"}
  ],
  "responses": [{"name": "yield", "optimize": "maximize", "unit": "%"}],
  "settings": {"operation": "central_composite", "out_directory": "results"}
}
```

### Configuration

```python
from doe.config import load_config
from doe.models import DOEConfig

# Load and validate a configuration. An unknown key is a warning;
# strict_keys=True makes it an error (ValueError), as the CLI's --strict does.
cfg: DOEConfig = load_config("config.json", strict_keys=True)

# Access configuration properties
print(cfg.factors)           # list[Factor]
print(cfg.responses)         # list[ResponseVar]
print(cfg.operation)         # str (design type)
print(cfg.out_directory)     # str (results path; "" means "results")
```

### Design Generation

```python
from doe.design import generate_design
from doe.models import DesignMatrix

# Generate a design matrix
matrix: DesignMatrix = generate_design(cfg, seed=42)

# Access design properties
print(matrix.runs)           # list[ExperimentRun]
print(matrix.factor_names)   # list[str]
print(matrix.operation)      # str (design type used)
print(matrix.metadata)       # dict (n_runs, n_factors, etc.)
```

### Recording Results

Each run's result is a JSON file, `run_<run_id>.json`, in the results
directory, holding one number per response. Your test script writes it
with `doe.runner.emit` (and reads its factor settings with
`doe.runner.parse_factors`; see the [User Guide](user_guide.md)). Here a
formula stands in for the experiment:

```python
import os

from doe.runner import emit

os.makedirs("results", exist_ok=True)
for run in matrix.runs:
    t = float(run.factor_values["temperature"])
    p = float(run.factor_values["pressure"])
    value = 80 - ((t - 160) / 40) ** 2 - ((p - 3.5) / 2) ** 2 + 0.01 * run.run_id
    emit(os.path.join("results", f"run_{run.run_id}.json"), {"yield": value})
```

### Analysis

```python
from doe.analysis import analyze
from doe.models import AnalysisReport

# Analyze experimental results: the design matrix comes first, then the config
report: AnalysisReport = analyze(matrix, cfg, results_dir="results")

# Access results
for response_name, analysis in report.results_by_response.items():
    print(f"{response_name}:")
    for effect in analysis.effects:
        print(f"  {effect.factor_name}: {effect.main_effect}")
    if analysis.anova_table:
        for row in analysis.anova_table.rows:
            print(f"  {row.source}: SS={row.ss:.3f} p={row.p_value}")
    if analysis.model_adequacy:
        print(f"  R²: {analysis.model_adequacy.r_squared:.3f}")
    if analysis.achieved_power:
        # Post-hoc power from the residual MS; per factor, the power at
        # `delta` and the minimum detectable effect at `target_power`
        # (error_term/error_ms/error_df are set when a factor is tested
        # against another error term, as a split-plot's whole-plot factor is)
        ap = analysis.achieved_power
        print(f"  sigma={ap.sigma:.3f} alpha={ap.alpha} df_error={ap.df_error}")
        for entry in ap.per_factor:
            print(f"  {entry.factor_name}: power={entry.power_at_delta:.2f} "
                  f"MDE={entry.mde_at_target:.3f}")
```

### Response Surface Modeling

```python
import json

from doe.rsm import RSMModel, fit_rsm, optimize_surface, steepest_ascent

# run_id → measured value, read back from the result files
responses = {}
for run in matrix.runs:
    with open(os.path.join("results", f"run_{run.run_id}.json")) as fh:
        responses[run.run_id] = float(json.load(fh)["yield"])

# Fit a response surface model
model: RSMModel = fit_rsm(
    runs=matrix.runs,
    responses=responses,
    factor_names=matrix.factor_names,
    factors=cfg.factors,
    model_type="quadratic"
)

# Find the surface optimum
optimum = optimize_surface(
    model=model,
    factor_names=matrix.factor_names,
    factors=cfg.factors,
    direction="maximize"
)
# "accepted": the solver converged, or stopped early at a point that passes
# the same optimality test computed exactly; "converged" is the solver's own
# flag, and "reason" says which, in one sentence.
if optimum["accepted"]:
    print(optimum["optimal_settings"])
    print(optimum["predicted_value"])
print(optimum["reason"])

# Generate steepest ascent path
path = steepest_ascent(
    model=model,
    factor_names=matrix.factor_names,
    factors=cfg.factors,
    direction="maximize",
    n_steps=10
)
for step in path:
    print(f"Step {step['step']}: {step['settings']}")
```

### Report Generation

```python
from doe.report import generate_report

# Generate an interactive HTML report: the design matrix comes first.
# Optional keywords: filter_factors, include_paths, no_plots (draw and
# embed no plots), and exclude_run_ids, fit_rsm, cv_folds and
# detect_knee, which are passed to analyze() as `doe analyze`'s
# --filter-runs, --no-rsm, --cv-folds and --knee set them. It returns
# the path it wrote.
report_path = generate_report(
    matrix,
    cfg,
    results_dir="results",
    output_path="report.html",
    partial=False,
    no_plots=True,
    cv_folds=5,
)
print(report_path)
```

## Command-Line Interface

The CLI is part of the stable public API. Commands and options documented in `docs/commands.md` are stable.

All CLI output should be parseable but is not guaranteed to be machine-readable (may change format between minor versions).

```bash
# Stable commands (semver protected)
doe init --factors N --budget K --goal screening
doe generate --config config.json
doe analyze --config config.json
doe optimize --config config.json
doe report --config config.json
doe next-batch --config config.json
```

## Deprecation Policy

When a feature needs to be removed:

1. **Deprecation announcement** (Minor release): Feature is marked deprecated, warnings logged, documented in CHANGELOG
2. **Supported period** (1+ minor releases): Feature still works but warns users
3. **Removal** (Major release): Feature removed, documented in CHANGELOG with migration path

### Example Deprecation

```python
import warnings

from doe.design import generate_design


def legacy_generate(cfg):
    """Deprecated: use ``doe.design.generate_design()`` instead."""
    warnings.warn(
        "legacy_generate is deprecated, use generate_design() instead",
        DeprecationWarning,
        stacklevel=2
    )
    return generate_design(cfg)
```

## Example: Full Workflow Using Public APIs

The same steps as one script. Step 3 is yours: run the generated runner
script (or record the runs by hand) so that every `run_<id>.json` is in
`results/` before step 4.

```python
import json
import os

from doe.config import load_config
from doe.design import generate_design
from doe.analysis import analyze
from doe.rsm import fit_rsm, optimize_surface
from doe.report import generate_report

# 1. Load configuration
cfg = load_config("config.json")

# 2. Generate design
matrix = generate_design(cfg, seed=42)

# 3. Run experiments (external; results in results/run_<id>.json)
# ... (user runs bash script or Python runner)

# 4. Analyze results
report = analyze(matrix, cfg, results_dir="results")

# 5. Fit model and optimize (if multi-level factors)
responses = {}
for run in matrix.runs:
    with open(os.path.join("results", f"run_{run.run_id}.json")) as fh:
        responses[run.run_id] = float(json.load(fh)["yield"])
model = fit_rsm(
    runs=matrix.runs,
    responses=responses,
    factor_names=matrix.factor_names,
    factors=cfg.factors,
    model_type="quadratic"
)
optimum = optimize_surface(model, matrix.factor_names, cfg.factors)

# 6. Generate report
generate_report(matrix, cfg, results_dir="results", output_path="report.html")
```

## Backward Compatibility

- **Python versions**: Minimum supported version is Python 3.9
- **Dependencies**: Pins are in `pyproject.toml`; transitive versions are semver-compatible
- **Configuration files**: JSON config format is backwards compatible; new keys have defaults

## Questions?

- For feature requests, open an issue on GitHub
- For API questions, see CONTRIBUTING.md
- For security issues, see SECURITY.md
