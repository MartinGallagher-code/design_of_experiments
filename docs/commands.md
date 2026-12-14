# Command Reference

A one-liner per subcommand plus its most useful flags. Run `doe <cmd> --help`
for the canonical, always-up-to-date list.

## Bootstrapping

| Command                  | What it does |
|--------------------------|--------------|
| `doe scaffold-config`    | Write a starter `config.json` with sample factors + option hints. |
| `doe scaffold-test`      | Write a starter `test.py` / `test.sh` matching the configured `arg_style`. |
| `doe suggest`            | Print a recommended operation + run count + adaptive strategy from `--factors / --responses / --budget / --goal`. |
| `doe init --template <name>` | Extract a built-in use-case template (reactor optimization, etc.) into the current directory. |

## Design generation

| Command           | What it does |
|-------------------|--------------|
| `doe generate`    | Render a runner script + persist `design_matrix.json`. |
| `doe info`        | Print the design summary without writing files. |
| `doe augment`     | Append fold-over / star / centre / D-optimal points to an existing design, in a new block (see below). |
| `doe export-worksheet` | CSV / Markdown worksheet with one row per run for paper records. |
| `doe export-data` | CSV / TSV of design + responses for spreadsheet analysis. |

`doe generate` flags worth knowing:

| Flag | Effect |
|------|--------|
| `--seed N` | Deterministic randomisation: the same seed gives the same run order, and for `latin_hypercube` the same sample points. |
| `--session [PREFIX]` | Each invocation writes results into a fresh `<out>/<PREFIX>-<TIMESTAMP>/` and updates `<out>/latest`. |
| `--parallel N` | `ThreadPoolExecutor` runner with N concurrent workers. |
| `--executor slurm` | Emit `sbatch --array` script. Plus `--slurm-partition`, `--slurm-time`, `--slurm-cpus-per-task`, `--slurm-mem`, `--slurm-max-concurrent`. |
| `--resolution N` | Fractional factorial: bump run count until at least Resolution N. |
| `--replicate-center N` | Append N centre-point runs per block. |
| `--format py` | Emit a Python runner instead of bash. |

`doe augment --type star_points` puts two star points on each continuous or
ordinal factor with numeric levels, at coded ±alpha, and 2 centre runs
(`--center N`) in the same new block. A categorical factor is never starred:
it is held at its first level, and the command says so.

| Flag | Effect |
|------|--------|
| `--alpha rotatable` | The default: alpha = (2^k)^(1/4) over the k starred factors, 1.682 for three. Rotatable when the existing runs are the full factorial over them. |
| `--alpha face` | alpha = 1: the star points sit on the faces of the cube, inside the levels. |
| `--alpha 1.5` | Any positive number. |
| `--out-of-range refuse` | The default. A star point below what its factor can take is an error naming each such point. doe knows a factor's limits only from its levels' sign: all positive means it must stay above 0 (at least 1 for a whole-number factor), none negative means at least 0. |
| `--out-of-range clamp` | Such a point is moved to the factor's lowest level, with a warning. |
| `--out-of-range allow` | Such a point is written as it is, with a warning. |
| `--center N` | Centre runs in the new block: 3 by default for `center_points`, 2 for `star_points`. |

Every augmentation puts its runs in a new block, and the response-surface
fit (`analyze`, `optimize`, `predict`, `report`) has an effect-coded
`Block[b]` term for each block after the first whenever the runs span more
than one. The other coefficients are then the average over the blocks, and
so is every prediction. A new block that a quadratic fit cannot tell apart
from curvature (centre points alone, added to a factorial that has none, or
star points with `--center 0`) is reported as a warning: put centre points
in the first block too (`doe generate --replicate-center N`).

## Running

| Command       | What it does |
|---------------|--------------|
| `bash run_experiments.sh` (or `python run_experiments.py`) | Execute every run, write `run_*.json` files. |
| `doe simulate --func module:fn` | Run a Python simulator over the design without going through the runner. |
| `doe record --run N` | Enter results for run N interactively. |
| `doe status`  | Show which runs are complete, which are pending. |

## Analysis

| Command        | What it does |
|----------------|--------------|
| `doe analyze`  | Console summary + `report.html` (effects, ANOVA, interactions, model adequacy, stationary point, achieved power, cross-validation, alias structure). |
| `doe report`   | Re-render the HTML report without the console summary. |
| `doe optimize` | Recommend the optimum factor settings (single or multi-response). |
| `doe predict` | The fitted model's value at settings you name, or over a grid of two factors, each with a prediction or confidence interval; as a table or JSON. |
| `doe power`    | Prospective power analysis from `--sigma` and `--delta` (or post-hoc from results). |
| `doe sensitivity` | Sobol first-order + total-order indices on the fitted RSM. |
| `doe knee` | (Via `doe analyze --knee`.) Detect saturation / breakpoints in response curves. |

`doe analyze` flags:

| Flag | Effect |
|------|--------|
| `--results-dir DIR` | Override the default `out_directory`. Defaults to `<out>/latest` when present. |
| `--partial` | Skip missing run files instead of erroring. |
| `--knee` | Run knee-point detection. |
| `--no-rsm` | Skip the quadratic RSM refit and the model-adequacy / stationary-point / cross-validation sections. |
| `--cv-folds K` | Override the cross-validation fold count (default `min(n, 5)`; pass `n` for LOO). |
| `--no-plots` | Skip writing PNG diagnostic plots. |
| `--no-report` | Skip writing the HTML report. |
| `--csv DIR` | Also export every analysis table as CSV. |

### `doe predict`

```
doe predict --config FILE [--results-dir DIR] [--response NAME]
            (--at F=V[,F=V...] [--at ...] | --grid F1,F2 [--steps N])
            [--hold F=V[,F=V...]] [--interval LEVEL]
            [--kind prediction|confidence|both] [--json] [--partial]
```

It predicts from the model `doe optimize` uses for the response: the
quadratic one when there are enough runs for it and its adjusted R² is
higher, otherwise the linear one. The output says which.

| Flag | Effect |
|------|--------|
| `--response NAME` | The response to predict. Needed when the config has more than one. |
| `--at F=V,...` | A point to predict at. Repeat it for more points. A factor a point does not name is held (below). |
| `--grid F1,F2` | Predict over a grid of two factors' ranges, every value of the first with every value of the second. A categorical factor's axis is its levels. |
| `--steps N` | Values along each numeric grid axis, ends included (default 11). A whole-number factor gets whole numbers only, so it can have fewer. |
| `--hold F=V,...` | Where to hold a factor the points do not name. By default a numeric factor is held at the middle of its range (whole for a whole-number factor). A categorical factor has no middle, so it must be named. |
| `--interval LEVEL` | The intervals' level, between 0 and 1 (default 0.95). |
| `--kind` | `prediction` (default): where one new run at those settings should land, which is what a confirmation run is checked against. `confidence`: the mean response there. `both`. |
| `--json` | Print one JSON object at full precision instead of a table. |
| `--partial` | Use the runs that have finished, skipping missing result files. |

For a fit to `n` runs with `r` independent terms and residual standard
deviation `s` (on `n − r` degrees of freedom), the prediction interval at a
point is `ŷ ± t · s · √(1 + h)` and the confidence interval `ŷ ± t · s · √h`,
where `t` is the t distribution's quantile for the level and `h` is the
point's leverage, `x0ᵀ(XᵀX)⁻¹x0`.

Each point is flagged as an **extrapolation** when a numeric factor is
outside the range the runs cover, a categorical factor is at a level no run
used, or the point is further from the runs than any run is (its leverage
is above every run's) although each factor is inside its range. It is still
predicted. A point the runs cannot determine (a quadratic model on a
two-level design with centre points cannot tell its squared terms apart) is
given with no interval and a note saying why.

It fails, with a message on stderr and exit status 1, when the response is
not in the config or has no values, a factor or level is unknown, or there
are no more runs than the model has independent terms, which leaves nothing
to estimate the noise from. Only the predictions go to stdout.

For example, on a central composite design over `iodepth` (1 to 32) and
`numjobs` (1 to 8):

```
$ doe predict --config config.json --at iodepth=24 --at iodepth=40,numjobs=8
Prediction: iops
Model: quadratic (the model doe optimize uses), fitted to 16 runs; 10 residual degrees of freedom, residual SD 8.01057
Interval: 95% prediction interval, where one new run should land
Held: numjobs = 4 (the middle of its range)

iodepth  numjobs  predicted  95% PI low  95% PI high
     24        4    1049.22     1030.13      1068.31
     40        8    1035.87     1003.74      1068.01  extrapolation [2]

[2] iodepth = 40 is outside the runs' range, 1 to 32
```

and `--json` prints one object (its numbers are shortened here; they come
at full precision):

```json
{
  "response": "iops",
  "model": "quadratic",
  "terms": ["intercept", "iodepth", "numjobs", "iodepth*numjobs", "iodepth^2", "numjobs^2"],
  "coefficients": {"intercept": 1001.9249, "iodepth": 204.1799, "numjobs": 83.6696,
                   "iodepth*numjobs": 32.8271, "iodepth^2": -154.5329, "numjobs^2": -53.8372},
  "coding": {"iodepth": {"type": "numeric", "low": 1, "high": 32},
             "numjobs": {"type": "numeric", "low": 1, "high": 8}},
  "runs": 16,
  "residual_df": 10,
  "residual_sd": 8.0106,
  "interval": {"level": 0.95, "kind": "prediction", "t": 2.2281},
  "held": {"numjobs": 4},
  "grid": [],
  "points": [
    {"settings": {"iodepth": 24, "numjobs": 4}, "predicted": 1049.22, "leverage": 0.1441,
     "prediction_interval": [1030.1288, 1068.3111], "extrapolation": false, "notes": []}
  ]
}
```

The coefficients are in coded units: a numeric factor's value `v` is coded
`(v − (low + high)/2) / ((high − low)/2)`, so `low` is −1 and `high` is +1.
`low` and `high` are the lowest and highest of the factor's `levels`, however
many it lists and in whatever order: `["1", "4", "16", "32"]` is coded over
1..32. Every setting doe hands back from a fitted surface (`optimize`, the
stationary point, `--steepest`, `next-batch`, `augment`, `sensitivity`) is
decoded on that same scale.
A two-level categorical factor is −1 for the first of its `levels` (sorted)
and +1 for the second; one with more levels is coded by its place in that
sorted list, spread from −1 to +1. `prediction_interval` and
`confidence_interval` are present as `--kind` asks, and `null` at a point
the runs cannot determine.

## Iteration & comparison

| Command          | What it does |
|------------------|--------------|
| `doe next-batch` | Fit the surface / GP and propose the next batch. |
| `doe compare --baseline DIR --candidate DIR` | Pairwise comparison: per-run delta + paired t / d, per-factor effect delta with sign-flip flag, intercept-shift vs slope-shift decomposition. |
| `doe trend --sessions DIR1 DIR2 …` | Multi-session regression: per-session means + intercept / slope drift per session step. |
| `doe calibrate --func sim:f --params name:lo:hi --observed DIR` | Fit free parameters in a parametric simulator to observed data. |

## Sharing / browsing

| Command      | What it does |
|--------------|--------------|
| `doe archive --session DIR --output FILE.tar.gz` | Bundle session + config + extras with a SHA-256 manifest. |
| `doe serve --root results/` | Localhost stdlib HTTP server listing sessions and linking to their HTML reports. |
