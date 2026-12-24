# Command Reference

A one-liner per subcommand plus its most useful flags. Run `doe <cmd> --help`
for the canonical, always-up-to-date list.

## Bootstrapping

| Command                  | What it does |
|--------------------------|--------------|
| `doe scaffold-config`    | Write a starter `config.json` with sample factors + option hints. |
| `doe scaffold-test`      | Write a starter `test.py` / `test.sh` matching the configured `arg_style`. |
| `doe suggest`            | Print a recommended operation + run count + adaptive strategy from `--factors / --responses / --budget / --goal` (1 to 1000 factors and responses). |
| `doe init --template <name>` | Extract a built-in use-case template (reactor optimization, etc.) into a new `<name>/` directory; `--output-dir D` puts it at `D/<name>/`. |

## Design generation

| Command           | What it does |
|-------------------|--------------|
| `doe generate`    | Render a runner script + persist `design_matrix.json`. |
| `doe info`        | Print the design summary, with the alias structure of a fractional factorial or Plackett-Burman design, without writing files. |
| `doe augment`     | Append fold-over / star / centre / D-optimal points to an existing design, in a new block (see below). |
| `doe export-worksheet` | CSV / Markdown worksheet with one row per run for paper records. |
| `doe export-data` | CSV / TSV of design + responses for spreadsheet analysis. |

`doe generate` flags worth knowing:

| Flag | Effect |
|------|--------|
| `--seed N` | Deterministic randomisation: the same seed gives the same run order, and for `latin_hypercube` the same sample points. |
| `--session [PREFIX]` | Each invocation writes results into a fresh `<out>/<PREFIX>-<TIMESTAMP>/` (`-2`, `-3`, ... added when a run in the same second already has that name) and updates `<out>/latest`. With `--executor slurm` every task of one submission shares `<out>/<PREFIX>-job<ARRAY_JOB_ID>/`. |
| `--parallel N` | `ThreadPoolExecutor` runner with N concurrent workers. N above 1 always writes a Python runner, whatever `--format` says; `--executor slurm` ignores N. |
| `--executor slurm` | Emit `sbatch --array` script. Plus `--slurm-partition`, `--slurm-time`, `--slurm-cpus-per-task`, `--slurm-mem`, `--slurm-max-concurrent`. Creates `slurm-logs/` beside the script for the tasks' output, and names it in the script by its absolute path, so the job can be submitted from any directory. |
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
so is every prediction, the `Predicted optimum ... at observed points`
included: that run's settings are valued without its own block's shift. A new block that a quadratic fit cannot tell apart
from curvature (centre points alone, added to a factorial that has none, or
star points with `--center 0`) is reported as a warning on stderr: put centre points
in the first block too (`doe generate --replicate-center N`).

`doe info --seed N` shows the design `doe generate --seed N` builds; without
a seed its run order (and a Latin hypercube's points) changes on every call.
`doe augment --seed N` randomises the new runs' order (they form one new
block) repeatably; without `--seed` it uses the seed the saved design was
generated with, so only a design generated without a seed gets a fresh
order on each call.

`record`, `status`, `export-worksheet`, `export-data`, `simulate` and
`calibrate` read the design `doe generate` saved in `design_matrix.json`.
Their `--seed` is used only when that file is missing, to rebuild the design:
pass the seed you gave `doe generate` and the run IDs match. With a saved
design, a seed given anyway is reported as ignored.

## Running

| Command       | What it does |
|---------------|--------------|
| `bash run_experiments.sh` (`python3 run_experiments.py` for a `--format py` or `--parallel` runner, `sbatch run_experiments.sh` for `--executor slurm`; `doe generate` prints the right one) | Execute every run, write `run_*.json` files. |
| `doe simulate --func module:fn` | Run a Python simulator over the design without going through the runner. Exits 1 when the function raised for any run (the other runs are still written). |
| `doe record --run N` | Enter results for run N interactively. A value that is not a finite number (`nan`, `inf`) is asked for again; a corrupt result file is named and can be overwritten. |
| `doe status`  | Show which runs are complete, which are pending. A result file that is not a JSON object (a run that failed while writing it) counts as pending, with a warning on stderr. |

`doe generate` writes `run_experiments.sh`, or `run_experiments.py` when the
runner is a Python script (`--format py` or `--parallel`); `doe next-batch`
writes `run_next_batch.sh` or, with `--format py`, `run_next_batch.py`.
`--output` names the file yourself.

Every runner passes each config value to the test script as it is: a level,
fixed-factor value, path or name holding a space, quote, `$` or backtick
reaches the script unchanged and is never run by the shell. A runner skips a
run whose `run_N.json` exists; when the test script fails (or cannot be run)
the runner moves any file it left to `run_N.json.failed`, so the next
invocation runs it again, and exits 1 after listing the failed runs.
`doe.runner.emit` writes its file whole (a temporary file renamed into place)
and refuses a response that is not a finite number.

Every command that reads or writes results (`record`, `status`, `analyze`,
`report`, `optimize`, `predict`, `power`, `sensitivity`, `export-worksheet`,
`export-data`, `calibrate`) finds the results directory the same way:

1. `--results-dir DIR` when given;
2. otherwise `<out_directory>/latest` when that session link exists (a
   `--session` run made it), with a `Using latest session: ...` line;
3. otherwise `out_directory`, or `results` when the config sets none.

`doe status` prints the directory it counted in (`Results: ...`), and
`doe record` writes into it, so a session run is recorded and analysed in
the same place. The exports print the session line on stderr, so it never
lands in their CSV.

`doe export-data` reports missing results as `doe analyze` does: without
`--partial` it stops with the missing run IDs and the directory it looked
in; with `--partial` it notes the missing runs on stderr and exports the
rest, and stops when no run has results. A result file without a
response's key is named on stderr (that cell is left blank). `doe export-worksheet` is for
filling in, so it leaves missing cells blank and notes on stderr which runs
have no results yet.

## Analysis

| Command        | What it does |
|----------------|--------------|
| `doe analyze`  | Console summary + `report.html` (effects, ANOVA, interactions, Taguchi signal-to-noise ratios, ordinal trends, model adequacy, stationary point, achieved power, cross-validation, alias structure). |
| `doe report`   | Re-render the HTML report without the console summary. Takes `--no-rsm` and `--cv-folds K` as `doe analyze` does. It does not look for knee points: `doe analyze --knee` writes a report with them. |
| `doe optimize` | Recommend the optimum factor settings (single or multi-response). |
| `doe predict` | The fitted model's value at settings you name, or over a grid of two factors, each with a prediction or confidence interval; as a table or JSON. |
| `doe power`    | Prospective power analysis from `--sigma` and `--delta` (or sigma estimated from the results: pure error when there are replicates, else the main-effects residual). The `Sigma` line says where sigma came from and with how many df; `df_error` is the error df of the design's main-effects F tests, which the power is for, whatever df sigma was estimated with. |
| `doe sensitivity` | Sobol first-order + total-order indices on the fitted RSM. |
| `doe knee` | (Via `doe analyze --knee`.) Detect saturation / breakpoints in response curves. |

`doe optimize`'s curvature and interaction notes judge each quadratic
term by how far it moves the response across the design region (a coded
squared or interaction coefficient is that change) against the response's
observed range: one under 2.5% of the range is `negligible curvature`, and
an interaction at 2.5% or more is listed under `Notable interactions`. So
the verdicts do not change with the response's units.

`doe analyze` flags:

| Flag | Effect |
|------|--------|
| `--results-dir DIR` | Override the default `out_directory`. Defaults to `<out>/latest` when present. When given, `report.html` is written into `DIR`, beside the results it was built from; otherwise into `processed_directory`, else `out_directory`, else `results/`. |
| `--partial` | Skip missing run files instead of erroring. |
| `--knee` | Run knee-point detection, show what it finds in the HTML report too, and draw each knee found to `knee_<response>_<factor>.png` (unless `--no-plots`). |
| `--no-rsm` | Skip the quadratic RSM refit and the model-adequacy / stationary-point / cross-validation sections. |
| `--cv-folds K` | Override the cross-validation fold count (default `min(n, 5)`; pass `n` for LOO). The folds are drawn at random with the seed the design was generated with (`doe generate --seed`), else seed 0, so the same results always give the same figures; the seed is printed with them. When a fold's training runs cannot identify the model (a 3-factor central composite fold that holds out the runs a squared term needs), or are too few for its parameters, leave-one-out is used instead and a note says so; when leaving out a single run already loses the model, no R²<sub>cv</sub> is reported. `doe report` draws the same folds. |
| `--no-plots` | Skip writing PNG diagnostic plots, in the HTML report too. |
| `--no-report` | Skip writing the HTML report (which otherwise follows `--filter-runs`, `--knee`, `--no-rsm`, `--cv-folds` and `--no-plots`). |
| `--csv DIR` | Also export every analysis table as CSV, one file per table and response: `main_effects_<r>.csv`, `anova_<r>.csv` (the rows as printed, Total last, aliased terms with blank figures), `interactions_<r>.csv`, `summary_stats_<r>.csv`, `ordinal_trends_<r>.csv`, `lenth_<r>.csv` (saturated designs), `model_adequacy_<r>.csv`, `achieved_power_<r>.csv`, `cross_validation_<r>.csv`, `stationary_point_<r>.csv`, and `alias_structure.csv`. A table the analysis did not produce has no file. |

### Mixture designs

For `mixture_simplex_lattice` and `mixture_simplex_centroid` the components
are proportions that add to 1 (with levels `["0", "100"]`, percentages that
add to 100; in general a component at proportion `p` is set to
`levels[0] + p · (levels[1] − levels[0])`). An ordinary response surface
does not fit that: its intercept is the sum of the components, and most of
the box of their ranges is not a mixture. So for these designs:

- `doe analyze` fits the **Scheffé canonical model** (no intercept;
  quadratic, with one term per pair of components, when there is at least
  one run more than it has terms, otherwise linear) and tests its terms. It
  prints no ANOVA table, no stationary point and no achieved power, which
  treat the components as separate factors, and draws no response-surface
  plots over pairs of components.
- The HTML report (`doe report`, and the one `doe analyze` writes) shows the
  Scheffé model and the simplex optimum below in its optimisation section,
  in place of the response surface, its fit-quality line and the factor
  importance ranking.
- `doe optimize` reports the Scheffé model's coefficients and its best point
  on the simplex (every component ≥ 0, the proportions adding to 1), found
  exactly: the best of the model's stationary points on each face of the
  simplex (each vertex, edge, ... and the whole simplex), with each
  component's setting and proportion. It prints no response surface, surface
  optimum or factor importance. When that point breaks one of the config's
  `constraints`, it says so, names the constraint and the unconstrained
  settings, and reports the best point of the simplex lattice below that
  satisfies every constraint, under `Mixture optimum within the constraints`.
- `doe optimize --multi` maximises the desirability of the responses'
  Scheffé predictions over a fine simplex lattice (step 1/m, the finest
  with no more than 20,000 points, m at most 100), recommending only points
  that satisfy the constraints.
- `doe optimize --steepest` says that a path of steepest ascent is not
  defined for a mixture, and does nothing else.
- `doe optimize`, `--multi` and the HTML report name a Scheffé term the runs
  cannot estimate (a component no run contains, or a pair no run blends) as
  `not estimable`, and recommend no blend from that model: its coefficient
  is an arbitrary choice of the fit, not an estimate. `doe analyze` says so
  in a note.
- `doe augment` adds blends: `center_points` adds the overall centroid
  (1/q of each component), `star_points` the axial check blends (each
  component in turn at (q + 1)/2q, the others at 1/2q: halfway from the
  centroid to a vertex) and centroid runs, and `d_optimal` chooses among the
  simplex-centroid points and the axial blends by the Scheffé model
  (`--alpha` and `--out-of-range` do not apply). `fold_over` is refused:
  mirroring a blend does not give a blend.
- `doe next-batch` proposes blends on the simplex: `refine` moves up to a
  quarter of the way from the best blend towards a random one, `explore`
  takes the random blend farthest from those run, `balanced` does half of
  each, `model_guided` starts at the Scheffé model's optimum and adds the
  blends its prediction is least sure of, and `bayesian` fits its Gaussian
  process to the proportions. `multi_objective` is refused for a mixture.
- `doe predict` predicts from the Scheffé model, with its residual degrees of
  freedom (runs minus Scheffé terms), and flags a point whose proportions do
  not add to 1 as an extrapolation.

### `doe predict`

```
doe predict --config FILE [--results-dir DIR] [--response NAME]
            (--at F=V[,F=V...] [--at ...] | --grid F1,F2 [--steps N])
            [--hold F=V[,F=V...]] [--interval LEVEL]
            [--kind prediction|confidence|both] [--json] [--partial]
```

It predicts from the model `doe optimize` uses for the response: the
quadratic one when there are enough runs for it and its adjusted R² is
higher, otherwise the linear one. For a mixture design it is the Scheffé
model ([Mixture designs](#mixture-designs)). The output says which.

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
A two-level categorical factor is one term, −1 for the first of its `levels`
(in the order the config lists them) and +1 for the second, so `["low", "high"]`
gives a coefficient with the sign of `analyze`'s main effect (high minus low).
One with k > 2 levels is k − 1 effect-coded terms, `name[level]` for each
level but the first the config lists: a run at that level
is 1 in its own term and 0 in the others, and a run at the first level is −1
in all of them. So each term is a level's difference from the average of the
levels, and the order of the levels does not change any prediction. In the
quadratic model a categorical factor has interaction terms with every other
factor (`iodepth*scheduler[none]`) but no squared term. `optimize` tries
each of its levels (each combination, with several such factors) and reports
the best; the stationary point leaves out every categorical factor, two-level
ones included, so it is the stationary point of the surface averaged over
their levels, and a note under it names them; `--steepest` holds it at its
best level on every step, from step 0, adds its effect once and leaves it
out of the step size, which only numeric factors set. Each step's
`Predicted` is the linear model's value at the settings printed: a
whole-number factor's rounded setting, not the unrounded point.

A squared term is fitted only where the runs can estimate it. A two-level
design with centre points has one degree of freedom for curvature, the
corners against the centre, whatever the number of factors: the squares'
columns are the same (or, for a whole-number factor whose centre is rounded
off its middle, almost the same). Then the coefficients show one term,
`A^2+B^2+C^2`, the sum of the squared coefficients (with centre points, the
corners' mean less the centre's), `optimize` reads its sign as the centre
being above or below the corners and finds no surface optimum, `--multi`
searches no model grid and recommends the best observed run, and the
stationary point is `not determined`; each says why. Axial runs
(`doe augment`) give each square its own estimate. Without centre points no
square is estimated at all, and the stationary point is `not determined` for
that reason. The D-optimal design (`operation: "d_optimal"`) uses the same terms,
so it spreads its runs over every level. `prediction_interval` and
`confidence_interval` are present as `--kind` asks, and `null` at a point
the runs cannot determine.

## Iteration & comparison

| Command          | What it does |
|------------------|--------------|
| `doe next-batch` | Fit the surface / GP and propose the next batch. |
| `doe compare --baseline DIR --candidate DIR` | Pairwise comparison: per-run delta + paired t / d, per-factor effect delta with sign-flip flag, intercept-shift vs slope-shift decomposition. |
| `doe trend --sessions DIR1 DIR2 …` | Multi-session regression: per-session means + intercept / slope drift per session step. |
| `doe calibrate --func sim:f --params name:lo:hi [--observed DIR]` | Fit free parameters in a parametric simulator to observed data. The design is read from the observed directory (a session carries its own copy); `--observed` defaults to the results directory found as above. |

## Sharing / browsing

| Command      | What it does |
|--------------|--------------|
| `doe archive --session DIR --output FILE.tar.gz` | Bundle session + config + extras with a SHA-256 manifest. Extras go in `extras/<name>`; a second extra with the same file name goes in `extras/2/<name>`, a third in `extras/3/<name>`, and so on. With `--config FILE --strict` the config is loaded and checked first, and an unknown key (or a config that does not load) stops the archive; `--strict` without `--config` is an error. |
| `doe serve --root results/` | Localhost stdlib HTTP server listing sessions and linking to their HTML reports. |

## Exit status

Every `doe` command exits with one of three statuses, so a script or a CI job
can tell whether it worked:

| Status | Meaning |
|--------|---------|
| `0` | The command did what it was asked. |
| `1` | It failed or refused. The reason is on stderr, starting `Error:`; stdout has only what the command printed before it failed. |
| `2` | The command line was wrong (an unknown flag, a missing required one): argparse prints the usage and the problem on stderr. |

Status 1 covers a config file that is missing, unreadable or not valid JSON;
a config the design cannot be built from (Box-Behnken with fewer than three
factors, an unknown operation, an unknown key under `--strict`); a config
whose factors are not those of the saved `design_matrix.json` (a factor
renamed after `doe generate`: re-run it); a file that would be overwritten without
`--force` (`scaffold-config`, `scaffold-test`, `init`); `init` given both
`--template` and `--factors`; `generate --replicate-center` below 0; an unknown template,
factor, response or run ID; `trend` with fewer than two sessions; `power` on a saturated design, with
`--sigma` or `--delta` that is not a finite number above zero, `--alpha` not between 0 and 1, some results
missing without `--partial` (the run IDs are named), or with no usable sigma estimate;
`calibrate` with a `--params` name the simulator does not take (or missing
one it needs), a name given twice, a bound that is not a finite number, a
start value outside its bounds, or a fit that gives no finite residuals;
`serve --port` outside 0-65535; and
`analyze`, `optimize`, `report` or `next-batch` with no results yet, whose
guidance on how to produce them goes to stderr too. `doe` with no command
prints the help and exits 1.

```bash
doe info --config missing.json
# stderr: Error: Config file not found: 'missing.json'
echo $?    # 1
```
