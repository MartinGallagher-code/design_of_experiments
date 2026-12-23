# Design of Experiments (DOE) Helper Tool

[![Website](https://img.shields.io/badge/web-doehelper.com-steelblue?logo=firefox&logoColor=white)](https://doehelper.com)
[![CI](https://github.com/MartinGallagher-code/design_of_experiments/actions/workflows/ci.yml/badge.svg)](https://github.com/MartinGallagher-code/design_of_experiments/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/MartinGallagher-code/design_of_experiments/graph/badge.svg)](https://codecov.io/gh/MartinGallagher-code/design_of_experiments)
[![PyPI version](https://img.shields.io/pypi/v/doehelper?logo=pypi&logoColor=white)](https://pypi.org/project/doehelper/)
[![Python versions](https://img.shields.io/pypi/pyversions/doehelper?logo=python&logoColor=white)](https://pypi.org/project/doehelper/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](https://www.gnu.org/licenses/gpl-3.0.html)
[![REUSE status](https://api.reuse.software/badge/github.com/MartinGallagher-code/design_of_experiments)](https://api.reuse.software/info/github.com/MartinGallagher-code/design_of_experiments)

A Python CLI tool that automates the creation and analysis of experimental designs. It generates reproducible design matrices, creates executable runner scripts, and analyzes results using classical DOE techniques including ANOVA, response surface modeling, and multi-objective optimization.

The project includes **220 worked use cases** spanning HPC, cloud infrastructure, networking, food science, agriculture, manufacturing, sports, and many more domains — each with a full configuration, a simulator (`sim.sh`) that produces results for it, and an analysis walkthrough; `01_reactor_optimization` also ships a set of simulated results. Browse them in [`doe/use_cases/`](https://github.com/MartinGallagher-code/design_of_experiments/tree/main/doe/use_cases).

## Installation

Project website: [doehelper.com](https://doehelper.com).

The package is published on PyPI at [pypi.org/project/doehelper](https://pypi.org/project/doehelper/) — install the latest release with:

```bash
pip install doehelper
```

The source lives on GitHub at [github.com/MartinGallagher-code/design_of_experiments](https://github.com/MartinGallagher-code/design_of_experiments). You can [download a release archive](https://github.com/MartinGallagher-code/design_of_experiments/releases) (`.zip`/`.tar.gz`) from the releases page, or clone the repository for development:

```bash
git clone https://github.com/MartinGallagher-code/design_of_experiments.git
cd design_of_experiments
pip install -e ".[dev]"
```

### Dependencies

| Package | Purpose |
|---------|---------|
| `pyDOE3` (1.5.0 or later) | Plackett-Burman, Latin Hypercube, Central Composite, Taguchi, fractional factorial designs |
| `numpy` | Array operations for design generation and RSM |
| `matplotlib` | Pareto, main effects, diagnostic, and response surface plots |
| `scipy` | Confidence intervals, ANOVA F-tests, surface optimization, power analysis |
| `Jinja2` | Runner script template rendering |
| `pandas` | Data manipulation |

> Full-factorial designs use only the Python standard library. `pyDOE3` is lazily imported only when needed.

## Quick Start

The five-step workflow:

```bash
# 1. Bootstrap a config + a starter test.py from your situation.
doe init --factors 3 --budget 30 --goal response_surface --with-test

# 2. Edit the placeholder factor / response names and the TODO block in test.py.

# 3. Generate the runner script (with optional sessions + parallelism).
doe generate --config config.json --session baseline --parallel 4

# 4. Run the experiments (a --parallel runner is a Python script;
#    `doe generate` prints the command that runs it).
python3 run_experiments.py

# 5. Analyse — produces a console report plus self-contained HTML.
doe analyze --config config.json
```

Other things you can do once you have results:

```bash
# Recommend a design without committing to it
doe suggest --factors 7 --budget 12 --goal screening

# Iterate with Bayesian optimisation on a GP surrogate
doe next-batch --config config.json     # uses cfg.adaptive.strategy
bash run_next_batch.sh

# Browse sessions on localhost
doe serve --root results/

# Variance-based sensitivity over the fitted surrogate
doe sensitivity --config config.json --n-samples 1024 --csv sobol.csv

# Bundle a session for sharing or filing with a regulator
doe archive --session results/baseline --output baseline.tar.gz \
            --config config.json --extra results/report.html

# Compare two sessions, or trend-fit across N sessions
doe compare --config config.json --baseline results/v1 --candidate results/latest --html compare.html
doe trend   --config config.json --sessions results/v1 results/v2 results/v3 --html trend.html

# Calibrate a parametric simulator against observed data
doe calibrate --config config.json --func sim.py:simulate \
              --params slope:-5:5 intercept:-2:2 --observed results/baseline
```

Or extract one of the built-in use-case templates:

```bash
doe init --list
doe init --template reactor_optimization
```

For the full step-by-step tour see **[docs/user_guide.md](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/user_guide.md)**.

## Documentation

**Getting Started**:
- **[User guide](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/user_guide.md)** — five-step workflow tour from first config to a finished report.
- **[Quick start](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/README.md#quick-start)** — first experiment in 5 minutes.

**Reference**:
- **[Command reference](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/commands.md)** — one-line-per-subcommand cheat sheet.
- **[Config reference](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/config.md)** — every recognised JSON key, default, and constraint.
- **[Public API](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/api.md)** — stable APIs, backward compatibility guarantees, deprecation policy.

**Advanced**:
- **[Adaptive strategies](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/strategies.md)** — when to pick `refine` / `bayesian` / `multi_objective` etc.
- **[Release process](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/RELEASE.md)** — how to cut a release.

## Features

### Bootstrap & scaffolding
- **`doe init --factors N --budget K --goal screening|response_surface|optimization`** writes a working starter `config.json` (with `--with-test` it also scaffolds `test.py`).
- **`doe suggest`** explains the design choice for any factor count + budget.
- **`doe scaffold-config`** drops an annotated `config.json` with `_<key>_options` showing the alternatives; **`doe scaffold-test`** writes a test-script stub matching the configured `arg_style`.
- **`doe init --template <name>`** extracts one of the built-in use-case templates into a new `<name>/` directory.

### Design generation
- 14 design strategies: full-factorial, fractional factorial (with `--resolution N` to bump run count until the requested resolution is achievable), Plackett-Burman, Latin Hypercube, central composite, Box-Behnken, definitive screening, Taguchi, D-optimal (with interior-point candidate set), mixture simplex-lattice / centroid, linear / log sweep, **split-plot** with role-based whole-plot / subplot factors.
- **Constraints**: keep every proposed run (`generate`, `next-batch`, `augment`, `optimize`) inside Python expressions like `"x + y <= 1"`, which may name fixed factors, parsed with an AST allow-list.
- **Blocking & centre-point replication**: `block_count`, `replicate_center N` per block.
- **Whole-number factors**: a factor with `"dtype": "int"`, or whole-number levels and no `dtype`, gets whole numbers everywhere doe computes a value: design middles, Latin hypercube samples, optima and next-batch points. `"dtype": "float"` keeps it continuous.
- **Runner backends**: bash (`--format sh`), Python (`--format py`), parallel thread-pool (`--parallel N`), Slurm sbatch array (`--executor slurm` with full `--slurm-{partition,time,cpus-per-task,mem,max-concurrent}` plumbing).
- **Sessions**: `--session [PREFIX]` writes each runner invocation to its own `<out>/<PREFIX>-<TIMESTAMP>/` (`-2`, `-3`, ... when that name is taken; one `<PREFIX>-job<ID>/` per Slurm submission) and updates `<out>/latest`.

### Running
- **`doe simulate --func module:fn`** drives the design directly from a Python function — no shell.
- **`doe record --run N`** enters results interactively.
- **`doe status`** shows progress.

### Analysis
- **ANOVA**: sequential sums of squares that add up for any design; five error paths chosen automatically (pooled / replicates with lack of fit / Lenth's method for saturated designs / split-plot two-error / blocked).
- **Main effects**, two-factor interactions, ordinal trend decomposition (linear + quadratic for >2-level factors).
- **Model adequacy**: PRESS / predicted R², Shapiro-Wilk normality, Durbin-Watson, run-order drift, leverage and Cook's distance with the `F(0.5, p, n-p)` cutoff.
- **Stationary point** classification from Hessian eigenvalues — maximum / minimum / saddle / stationary_ridge / rising_ridge / falling_ridge with the indeterminate axis surfaced.
- **Achieved power** from the actual residual MS — per-factor power and minimum detectable effect.
- **Cross-validation**: k-fold predicted-vs-actual with RMSE / MAE / R²<sub>cv</sub>.
- **Alias structure** for fractional-factorial / Plackett-Burman.
- **Scheffé canonical form** for mixture designs, which `doe optimize` searches on the simplex (components ≥ 0, adding to 1) and `doe predict` predicts from.
- **Knee-point detection** for saturating curves.
- **Sobol sensitivity** (`doe sensitivity`) — first-order and total-order indices on the fitted RSM via Saltelli sampling.

### Optimisation & iteration
- **`doe optimize`** — true surface optimum (L-BFGS-B with multi-start), multi-objective desirability, steepest ascent / descent.
- **`doe predict`** — the fitted model's value at settings you name or over a two-factor grid, with a prediction or confidence interval and an extrapolation flag, as a table or full-precision JSON.
- **`doe next-batch`** — six adaptive strategies: `refine`, `explore`, `balanced`, `model_guided` (RSM optimum + max-leverage), `bayesian` (numpy-only Gaussian process + Expected Improvement, q-EI via constant-liar fantasising, mixed numeric + one-hot categorical encoder, heteroscedastic noise from replicate scatter), `multi_objective` (per-response GPs + random Tchebycheff scalarisation).
- **`doe calibrate`** fits free parameters in a parametric simulator to observed data.

### Comparing & reporting
- **`doe compare --baseline DIR --candidate DIR`** — paired-run delta + Cohen's d, per-factor effect delta with sign-flip flag, intercept-shift vs slope-shift decomposition, embedded delta dotplot.
- **`doe trend --sessions DIR1 DIR2 …`** — multi-session regression with per-session means and per-step intercept / slope drift; embedded line plot.
- **`doe report`** — self-contained interactive HTML with sticky table-of-contents and embedded plots.
- **`doe archive`** — bundles a session into a tarball with a SHA-256 manifest.
- **`doe serve --root results/`** — stdlib HTTP localhost browser for sessions.

### Power & quality
- **`doe power`** — prospective power analysis (`--sigma`, `--delta`) plus the post-hoc achieved-power block in every `doe analyze`.
- **D-efficiency / A-efficiency / G-efficiency** metrics in `doe info`.

## Configuration

The tool is driven by a JSON configuration file. Here is a full example:

```json
{
    "metadata": {
        "name": "example experiment",
        "description": "3-factor 2-level full factorial example"
    },
    "factors": [
        {"name": "temperature", "levels": ["low", "high"], "type": "categorical"},
        {"name": "pressure",    "levels": ["low", "high"], "type": "categorical"},
        {"name": "catalyst",    "levels": ["A", "B"],      "type": "categorical"}
    ],
    "fixed_factors": {
        "duration": "60"
    },
    "responses": [
        {"name": "yield", "optimize": "maximize", "unit": "%", "description": "Product yield", "weight": 1.5},
        {"name": "cost",  "optimize": "minimize", "unit": "USD", "description": "Production cost", "weight": 1.0}
    ],
    "runner": {
        "arg_style": "double-dash"
    },
    "settings": {
        "block_count": 1,
        "test_script": "my_test_script.sh",
        "operation": "full_factorial",
        "processed_directory": "results/analysis",
        "out_directory": "results"
    }
}
```

### Configuration Reference

#### `metadata` (optional)
| Field | Description |
|-------|-------------|
| `name` | Experiment plan name |
| `description` | Human-readable description |

#### `factors` (required)
Each factor can be specified as a dict or a legacy array:

**Dict format** (recommended):
```json
{"name": "temperature", "levels": ["100", "200"], "type": "continuous", "unit": "°C", "description": "Reactor temperature"}
```

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes | Unique factor name |
| `levels` | Yes | At least 2 levels |
| `type` | When the levels are numbers | `continuous`, `ordinal`, or `categorical`; without it, numeric levels are an error and other levels are `categorical` |
| `unit` | No | Unit of measurement |
| `description` | No | Human-readable description |

**Legacy array format**: `["factor_name", "level1", "level2", ...]` (always categorical)

A key the loader does not know (say `operaton` or `optimise`) is reported
with a "did you mean" suggestion and ignored; add `--strict` to any command
that takes `--config` to make it an error. Keys beginning with `_` are
comments.

#### `fixed_factors` (optional)
Key-value pairs passed to every run unchanged:
```json
{"duration": "60", "warmup-time": "3"}
```

#### `responses` (optional)
If omitted, defaults to a single response named `"response"`.

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes | Response variable name (must match keys in result JSON) |
| `optimize` | No | `maximize` (default) or `minimize` |
| `unit` | No | Unit of measurement |
| `description` | No | Human-readable description |
| `weight` | No | Weight for multi-objective optimization, above 0 (default: 1.0) |
| `bounds` | No | `[low, high]` bounds for desirability function, low below high |
| `sn_ratio` | No | Taguchi signal-to-noise ratio for `doe analyze`: `smaller_the_better`, `larger_the_better`, `nominal_the_best` or `none` (default: from `optimize` on a `taguchi` design, none on others) |

#### `runner` (optional)
| Field | Default | Description |
|-------|---------|-------------|
| `arg_style` | `double-dash` | How factors are passed to the test script: `double-dash` (`--name value`), `env` (environment variables), or `positional` |

#### `settings` (required)
| Field | Default | Description |
|-------|---------|-------------|
| `operation` | `full_factorial` | Design type (see below) |
| `test_script` | | Path to the test script to execute per run |
| `block_count` | `1` | Number of blocks (replicates) |
| `out_directory` | `results` | Directory for per-run result JSON files |
| `processed_directory` | the results directory | Directory for the analysis plots and `report.html` |
| `lhs_samples` | `0` (auto) | Number of LHS samples; `0` = `max(10, 2 * n_factors)`. Also used as `n_runs` for D-optimal designs. |

`sweep_points`, `min_resolution`, `replicate_center` and `whole_plot_replicates` are in the full key list, [docs/config.md](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/docs/config.md).

## Supported Design Operations

| Operation | Description | Requirements |
|-----------|-------------|--------------|
| `full_factorial` | All combinations of factor levels | Any number of levels per factor |
| `fractional_factorial` | Resolution III fractional factorial | Exactly 2 levels per factor |
| `plackett_burman` | 2-level screening design | Exactly 2 levels per factor |
| `latin_hypercube` | Space-filling design for continuous factors | Any factor types; continuous factors are interpolated |
| `central_composite` | Response surface methodology (CCD) | Exactly 2 numeric levels per factor |
| `box_behnken` | 3-level response surface design | At least 3 factors, exactly 2 numeric levels each |
| `definitive_screening` | Modern 3-level screening design (Jones-Nachtsheim) built from a conference matrix: 2k+1 runs for an even k, 2k+3 for an odd k; main effects orthogonal to each other and to squares and 2FIs. A categorical factor has no middle, so it is kept at its two levels, and the centre run becomes two (one more run) | At least 3 factors, exactly 2 levels each: numeric, unless the factor is categorical |
| `taguchi` | Orthogonal array design; `doe analyze` adds Taguchi signal-to-noise ratios (smaller-, larger- or nominal-the-best, `sn_ratio`) and their response table to the main effects and ANOVA | Any factor types |
| `d_optimal` | Algorithmically optimized design (Fedorov exchange) | Any factor types; set `lhs_samples` for desired run count |
| `mixture_simplex_lattice` | Simplex-lattice for mixture/formulation experiments | Components that sum to 1 |
| `mixture_simplex_centroid` | Simplex-centroid for mixture/formulation experiments | Components that sum to 1 |

## CLI Reference

### `init` — Create a new experiment from a built-in template
```
doe init [--template NAME] [--list] [--output-dir DIR]
```

| Flag | Description |
|------|-------------|
| `--list` | List all available built-in templates |
| `--template` | Template name (e.g. `reactor_optimization`, `coffee_brewing`) |
| `--output-dir` | Where to create the template's directory (default: `.`): `doe init --template NAME --output-dir D` writes `D/NAME/` (with `--factors`, `config.json` goes straight into `D`) |

### `generate` — Create design and runner script
```
doe generate --config FILE [--output FILE] [--format sh|py] [--seed N] [--dry-run]
```

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--output` | Output script path (default: `run_experiments.sh`) |
| `--format` | Script format: `sh` or `py` (default: `sh`) |
| `--seed` | Random seed: the same seed gives the same design and run order, a Latin hypercube's sample points included |
| `--dry-run` | Print design matrix without writing files |

### `analyze` — Analyze experiment results
```
doe analyze --config FILE [--results-dir DIR] [--no-plots] [--csv DIR] [--partial]
```

Computes main effects, interaction effects, ANOVA table, and generates plots including Pareto charts, main effects plots, normal/half-normal probability plots, model diagnostic panels, and 3D response surface plots.

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--results-dir` | Override `out_directory` from config; `report.html` is then written there, beside the results |
| `--no-plots` | Skip generating plot images |
| `--csv` | Export every analysis table (main effects, ANOVA, interactions, summary statistics, ordinal trends, Lenth's method, model adequacy, achieved power, cross-validation, stationary point, alias structure) to CSV files in the specified directory |
| `--partial` | Analyze only completed runs, skip missing results |

### `info` — Display design summary
```
doe info --config FILE [--seed N]
```

`--seed N` makes the run order (and a Latin hypercube's points) repeatable: it shows the design `doe generate --seed N` builds. Without it they change on every call.

Shows design matrix, factor details, alias structure (for fractional factorial and Plackett-Burman designs), and design evaluation metrics (D-efficiency, A-efficiency, G-efficiency).

### `optimize` — Recommend optimal factor settings
```
doe optimize --config FILE [--results-dir DIR] [--response NAME] [--multi] [--steepest] [--partial]
```

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--results-dir` | Override `out_directory` from config |
| `--response` | Optimize for a specific response (default: all); with `--steepest`, show only that response's path |
| `--multi` | Multi-objective optimization using Derringer-Suich desirability functions (combines every response, so `--response` does not apply; it is ignored with a note) |
| `--steepest` | Show steepest ascent (for a response to maximise) or descent (to minimise) pathway for sequential experimentation |
| `--partial` | Analyze only completed runs |

### `predict` — The model's value at given settings, with an interval
```
doe predict --config FILE [--results-dir DIR] [--response NAME] (--at F=V[,F=V...] ... | --grid F1,F2 [--steps N]) [--hold F=V[,F=V...]] [--interval LEVEL] [--kind prediction|confidence|both] [--json] [--partial]
```

Predicts from the model `doe optimize` uses for the response, at each `--at`
point or over a grid of two factors, with a 95% prediction interval (where one
new run should land) by default. Factors a point does not name are held at
`--hold` values or the middle of their range. Points outside the region the
runs cover are flagged as extrapolation. See `docs/commands.md` for the JSON
format.

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--results-dir` | Override `out_directory` from config |
| `--response` | The response to predict (needed when the config has more than one) |
| `--at` | A point, `F=V,F=V`; repeat for more points |
| `--grid` | Two factors to predict over, `F1,F2` |
| `--steps` | Values along each numeric grid axis (default: 11) |
| `--hold` | Hold a factor the points do not name at this value |
| `--interval` | The intervals' level (default: 0.95) |
| `--kind` | `prediction` (default), `confidence` or `both` |
| `--json` | JSON at full precision instead of a table |
| `--partial` | Use only completed runs |

### `power` — Compute statistical power
```
doe power --config FILE [--sigma FLOAT] [--delta FLOAT] [--alpha FLOAT] [--results-dir DIR] [--partial]
```

Computes statistical power for detecting effects of a given size. `delta` is the difference between two level means; power uses the one-way ANOVA non-centrality `r * delta^2 / (2 * sigma^2)` with `r` runs per level, and the error df the main-effects model leaves (a saturated design is reported as having no power figure, not given an invented df). If `--sigma` is omitted and results are available, sigma is estimated from pure error when the design has replicates, otherwise from the residual of the main-effects model; the output says which, and a zero estimate is refused.

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--sigma` | Error standard deviation, greater than zero (estimated from results if omitted) |
| `--delta` | Minimum detectable effect size, greater than zero (default: 2 * sigma) |
| `--alpha` | Significance level (default: 0.05) |

### `augment` — Extend an existing design
```
doe augment --config FILE --type TYPE [--alpha A] [--out-of-range MODE] [--center N] [--output FILE] [--format sh|py] [--seed N]
```

The new runs go in a new block, and the response-surface fit has a block
term whenever the runs span more than one block.

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--type` | Augmentation type: `fold_over`, `star_points`, `center_points` or `d_optimal` |
| `--alpha` | `star_points`: distance of each star point from the centre in coded units: `rotatable` ((2^k)^(1/4) over the k numeric factors; default), `face` (1) or a number |
| `--out-of-range` | `star_points`: a star point below what its factor can take (below 0, or below 1 for positive whole numbers) is `refuse`d (default), `clamp`ed to the lowest level, or `allow`ed; both with a warning |
| `--center` | Centre runs in the new block (default: 3 for `center_points`, 2 for `star_points`) |
| `--output` | Output script path (default: `run_experiments_augmented.sh`, or `run_experiments_augmented.py` with `--format py`) |
| `--format` | Script format: `sh` or `py` (default: `sh`) |
| `--seed` | Random seed for the new runs' order, which is randomised as one new block (and, for `d_optimal`, the starting subset); without one the order changes on each call |

### `report` — Generate interactive HTML report
```
doe report --config FILE [--results-dir DIR] [--output FILE] [--partial]
```

Generates a self-contained HTML report with embedded plots, ANOVA tables, optimization results, and design matrix.

| Flag | Description |
|------|-------------|
| `--config` | Path to JSON config file (required) |
| `--results-dir` | Override `out_directory` from config |
| `--output` | Output HTML file path (default: `report.html`) |
| `--partial` | Analyze only completed runs |

### `record` — Interactively record results
```
doe record --config FILE --run N|all [--seed N] [--results-dir DIR]
```

### `status` — Show experiment progress
```
doe status --config FILE [--seed N] [--results-dir DIR]
```

### `export-worksheet` — Export design as printable worksheet
```
doe export-worksheet --config FILE [--format csv|markdown] [--output FILE] [--seed N] [--results-dir DIR]
```

`record`, `status`, `export-worksheet`, `export-data` and `calibrate` use the
same results directory as `analyze`: `--results-dir` when given, else
`<out_directory>/latest` when a `--session` run made it, else `out_directory`
(or `results`).

`record`, `status`, `export-worksheet`, `export-data`, `simulate` and `calibrate` read the design saved by `doe generate` (`design_matrix.json`). Their `--seed` is used only when that file is missing, to rebuild the design: give the seed you passed to `doe generate` and the run IDs match. With a saved design a seed is reported as ignored.

## Test Script Protocol

Your test script must:
1. Accept factor values via the configured `arg_style`
2. Accept `--out <path>` to specify the output file path
3. Write a JSON file to `--out` with keys matching your `responses` names

Example output (`run_1.json`):
```json
{"yield": 85.3, "cost": 12.50}
```

## Analysis Output

The `analyze` command computes:

- **ANOVA table**: Sequential (Type I) sums of squares from a least-squares fit, which add up to the total for any design, with F-tests and p-values for each factor, interaction and (for factors run at 3+ numeric levels) quadratic term. With replicates, the residual splits into lack of fit and pure error. A saturated design (no residual df) gets no F tests: its effects are judged by Lenth's pseudo-standard-error, margin of error and simultaneous margin on the effects. Terms aliased with earlier ones are named, not tested.
- **Main effects**: For 2-level factors, `mean(high) - mean(low)`, where "low" is the first level and "high" the second: numbers in numeric order, text levels in the order the config lists them (`["low", "high"]` gives mean(high) - mean(low)). For >2 levels, `max(means) - min(means)`.
- **Interaction effects**: Two-factor interactions for all pairs of 2-level factors, with the levels in the same order.
- **Confidence intervals**: each 2-level effect's standard error and 95% CI, from the ANOVA's error estimate, using the t-distribution. In a split-plot design the whole-plot factor's comes from Whole-Plot Error, every other factor's from Subplot Error.
- **Summary statistics**: Per-factor, per-level: count, mean, std, min, max.
- **Model diagnostics**: Residuals vs fitted, normal probability plot of residuals, residuals vs run order, predicted vs actual. Includes PRESS statistic and predicted R².
- **Pareto chart**: Horizontal bar chart of effect magnitudes with cumulative contribution line.
- **Main effects plot**: Grid of line plots showing mean response at each factor level.
- **Normal probability plot**: Effects plotted against normal quantiles; significant effects deviate from the reference line and are labeled.
- **Half-normal probability plot**: Absolute effects against half-normal quantiles for screening.
- **Response surface plots**: 3D surface plots for continuous factor pairs from quadratic RSM models.

## Optimization

The `optimize` command provides:

- **Best observed run**: The run with the best response value.
- **RSM models**: Linear and quadratic polynomial regression with R² and adjusted R².
- **True surface optimization**: Uses `scipy.optimize.minimize` (L-BFGS-B) with 10 random restarts to find the actual optimum of the fitted surface, not just the best observed point.
- **Steepest ascent/descent**: Generates a table of follow-up experiment points along the gradient direction (standard RSM Phase 1 methodology, Myers & Montgomery).
- **Multi-objective optimization**: Derringer-Suich desirability functions with weighted geometric mean for optimizing multiple responses simultaneously.
- **Factor importance ranking**: Factors sorted by absolute effect contribution.
- **Curvature and interaction analysis**: For quadratic models, identifies concave/convex shapes and synergistic/antagonistic interactions.

## Design Evaluation

The `info` command displays design evaluation metrics:

- **D-efficiency**: Measures information content; higher is better. Based on `det(X'X)`.
- **A-efficiency**: Measures the average variance of the coefficients; higher is better. `100 p / (n trace((X'X)^-1))`, 100% for an orthogonal two-level design.
- **G-efficiency**: Measures worst-case prediction variance; higher is better. `100 p / (n max h_ii)`, at most 100%; a design with fewer independent runs than parameters scores 0, as it does for D and A.

These score the intercept-plus-linear model. A mixture design's components add to 1, which makes that model singular, so a mixture design is scored on the Scheffé model `doe analyze` fits for it (in proportions): D-efficiency relative to the D-optimal mixture design for that model (the vertices for the linear form, the {q, 2} simplex lattice for the quadratic one, Kiefer 1961), so the lattice scores 100%, and G-efficiency as above. A-efficiency is shown as n/a for a mixture design.

For a fractional factorial, `doe info` writes the alias structure with the factor names (`temp = press*cat*dur`) and the defining relation as `I = temp*press*cat*dur`. When constraints remove runs, what is left is no longer a regular fraction: `doe info` and `doe analyze` then list the partial aliasing (the correlation between effects) of the runs left, give no resolution, and say when the runs are too few to estimate every main effect and two-factor interaction. For a Plackett-Burman design, `doe info` prints the table `doe analyze` does: each effect with those it is fully or partially (`(0.33)`) aliased with.

## Power Analysis

The `power` command helps determine if your design has enough runs to detect effects of a given size:

```bash
# With known error standard deviation
doe power --config config.json --sigma 2.0 --delta 5.0

# Estimate sigma from existing results
doe power --config config.json --delta 5.0 --results-dir results/
```

Power < 0.80 indicates you may need more runs or blocks to reliably detect the specified effect size.

## Project Structure

```
design_of_experiments/
├── doe/
│   ├── __init__.py         # Package version
│   ├── cli.py              # CLI entry point (argparse, subcommands)
│   ├── models.py           # Dataclasses (Factor, DOEConfig, DesignMatrix, AnovaTable, etc.)
│   ├── config.py           # JSON config loading and validation
│   ├── design.py           # Design matrix generation (design types + augmentation)
│   ├── aliasing.py         # Alias / confounding structure of two-level designs
│   ├── constraints.py      # Constraint expressions that filter generated runs
│   ├── levels.py           # Whole-number factors
│   ├── codegen.py          # Runner script generation (Jinja2)
│   ├── runner.py           # Helpers for user-written Python test scripts
│   ├── simulate.py         # Drive the design from a Python function (doe simulate)
│   ├── analysis.py         # Results analysis, ANOVA, plotting, CSV export
│   ├── rsm.py              # Response surface modeling, surface optimization, steepest ascent
│   ├── mixture.py          # Scheffé analysis for mixture designs
│   ├── optimize.py         # Optimization recommendations
│   ├── predict.py          # Predictions with intervals (doe predict)
│   ├── power.py            # Power calculations (doe power)
│   ├── sensitivity.py      # Sobol sensitivity indices (doe sensitivity)
│   ├── knee.py             # Knee-point detection (doe analyze --knee)
│   ├── adaptive.py         # Adaptive / sequential experimentation (doe next-batch)
│   ├── bo.py               # Gaussian-process surrogate + Expected Improvement
│   ├── suggest.py          # Design recommendation (doe suggest)
│   ├── calibrate.py        # Simulator calibration (doe calibrate)
│   ├── compare.py          # Compare two result sessions (doe compare)
│   ├── trend.py            # Multi-session trends (doe trend)
│   ├── archive.py          # Reproducible session archives (doe archive)
│   ├── serve.py            # Local HTTP server for browsing sessions (doe serve)
│   ├── report.py           # Self-contained HTML report generation
│   ├── templates/          # Jinja2 templates: runner scripts (sh, py, parallel py,
│   │                       #   Slurm) and test-script scaffolds (sh, py)
│   └── use_cases/          # The worked use cases (doe init --template NAME)
├── docs/                   # The manual (MkDocs, published on Read the Docs)
├── tests/                  # Test suite (pytest)
├── pyproject.toml          # Package metadata and build config
└── .github/workflows/
    ├── ci.yml              # CI pipeline (Python 3.9 to 3.14)
    └── release.yml         # Tag, GitHub release and PyPI publish on a version bump
```

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/ -v

# Run with coverage
pytest tests/ --cov=doe --cov-report=term-missing
```

## Contributing

Contributions are welcome — see [CONTRIBUTING.md](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/CONTRIBUTING.md) for development setup and PR guidelines. So that contributions can be offered under both the GPL and commercial licences, each pull request needs its author's agreement to the [contributor licence agreement](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/CLA.md); you keep the copyright in your work. Please report security vulnerabilities privately per [SECURITY.md](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/SECURITY.md), and note that this project follows the [Contributor Covenant](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/CODE_OF_CONDUCT.md).

## License

Copyright (C) 2026 Martin J. Gallagher

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with
this program. If not, see <https://www.gnu.org/licenses/>.

Full text: the `LICENSE` file at the repository root, or
<https://www.gnu.org/licenses/gpl-3.0.html> — SPDX identifier
`GPL-3.0-or-later`. This repository follows the
[REUSE Specification](https://reuse.software/): source files carry SPDX
copyright and licence headers, and the licence text lives in `LICENSES/`.
