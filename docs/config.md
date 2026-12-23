# Config Reference

The full set of keys recognised by `doe.config.load_config`. Keys
beginning with `_` are ignored and reserved for inline documentation
(`scaffold-config` populates them with `_<key>_options` listing
alternatives).

Any other key not listed here is reported when the config loads, with the
nearest known key, and then ignored. Like every config warning, it goes to
stderr, so `doe export-data > data.csv` stays a clean CSV:

```
Warning: unknown key 'operaton' in settings (did you mean 'operation'?); it is ignored.
Warning: unknown key 'objective' in response 'y' (did you mean 'optimize'?); it is ignored.
```

Pass `--strict` to any command that takes `--config` to make unknown keys
an error instead (every one is listed, on stderr, and the command exits
with status 1). `metadata` and `fixed_factors` are
free-form, so their keys are not checked.

Each value must also have its JSON type: a section (`settings`, `runner`,
`metadata`, `fixed_factors`) an object, `factors` and `responses` lists, a
level a string or number, a name a non-empty string, a count in `settings`
a whole number of 0 or more, a constraint a string. Anything else is an
error that names the key and what it holds, for example:

```
Error: settings.block_count must be a whole number, not a string ("2")
```

## Top level

```json
{
  "metadata":      {...},
  "factors":       [...],
  "fixed_factors": {...},
  "responses":     [...],
  "constraints":   [...],
  "settings":      {...},
  "runner":        {...},
  "adaptive":      {...}
}
```

## `metadata`

Free-form. Used for the report header.

```json
"metadata": {
  "name":        "Reactor optimisation, July",
  "description": "Three reactor parameters, single yield response."
}
```

## `factors`

Ordered list. Each factor is either a long form (object) or a legacy
short form (`["name", "lo", "hi", ...]`).

```json
{
  "name":        "temperature",
  "type":        "continuous",        // continuous | ordinal | categorical
  "unit":        "C",
  "levels":      ["100", "200"],       // string-or-numeric strings
  "description": "Reactor jacket temp",
  "dtype":       "int",                // "" (auto) | "int" | "float"
  "role":        "subplot"             // subplot (default) | whole_plot (split-plot only)
}
```

`type` must be `continuous` (a numeric range), `ordinal` (ordered steps) or
`categorical` (labels); anything else is an error. The order of an
`ordinal` or `categorical` factor's text `levels` is the order analysis
uses: the ordinal trends' steps (`["low", "medium", "high"]` is
low < medium < high) and the two-level effect (second level minus first).
Number levels always go in numeric order. It may be left out only
when the levels are not all numbers, and the factor is then `categorical`:
a factor with numeric levels and no `type` is an error, because it used to
be taken as categorical without a word. A `continuous` factor's levels must
all be numbers (an error names the factor otherwise); an `ordinal` factor's
may be ordered labels such as `["fine", "medium", "coarse"]`. `central_composite` and
`box_behnken` refuse a categorical factor, since their centre and star
points lie between levels. The short form is always categorical, and one
with numeric levels draws a warning.

An `ordinal` factor with numeric levels is a numeric range, as a
`continuous` one is: its levels give its order and its ends, not the only
values it can take. Wherever doe computes a setting for it, rather than
copying a level you listed, the setting can fall between the levels:
centre and star points, `doe next-batch`'s points
and `doe optimize`'s surface optimum (`gear = 4` for levels `["1", "3",
"5"]`). The `Best observed run` and the `Predicted optimum ... at observed
points` always use settings that were run. A factor that can only be set
to the levels you list should have text levels (`["gear 1", "gear 3",
"gear 5"]`, still `ordinal`, so its order counts in the trends), or be
`categorical`: doe then only ever writes one of its levels, and
`doe optimize` tries each one.

A factor's or response's `description` is shown by `doe info` (and
`doe generate --dry-run`) and in the report's Design Summary.

### Whole-number factors (`dtype`)

A factor that counts things (threads, queue depth, jobs) must be given
whole numbers: a tool handed `--numjobs=4.5` refuses it or truncates it.
doe decides once, for every factor, whether it is whole-number. `dtype` must
be `""`, `"int"` or `"float"` (case is ignored), and `role` `subplot` or
`whole_plot`; any other value, such as `"integer"` or `"wholeplot"`, is an
error that names the factor and the values allowed.

- `"dtype": "int"`: whole-number.
- `"dtype": "float"`: continuous, whatever its levels.
- no `dtype` (`""`, auto): whole-number when every level is a whole
  number and at least one whole number lies strictly between the lowest
  and highest level. `["1", "8"]` and `["100", "200"]` are whole-number.
  `["0.5", "2.5"]` is not, and neither is `["0", "1"]`, whose middle (0.5)
  has no whole number to round to that is not one of its ends.

Wherever doe computes a value for a whole-number factor, rather than
copying one of the levels you listed, it writes the nearest whole number
and keeps it inside the levels. A half goes to the even neighbour, as
Python's `round` does: 16.5 becomes 16 and 4.5 becomes 4.

| Where | What a whole-number factor gets |
|---|---|
| `central_composite`, `box_behnken`, `definitive_screening` | a rounded middle level: 1..32 gives 1, 16 and 32 |
| `latin_hypercube` | rounded samples; two can share a value when the range holds fewer whole numbers than there are samples |
| `linear_sweep` | with `"dtype": "int"`, every whole number from low to high; with auto, the `sweep_points` points rounded, a repeat dropped |
| `log_sweep` | the points rounded, a repeat dropped |
| `d_optimal`, centre points (`replicate_center`) | a rounded midpoint |
| `doe optimize` | a rounded surface optimum, and the value predicted there rather than at the unrounded point; with several responses, a desirability grid of whole numbers |
| `doe next-batch`, every strategy | rounded new points |
| `doe predict` | whole numbers along a `--grid` axis (so it can have fewer than `--steps`), and a held factor at its rounded middle; a value you give with `--at` is used as given, with a note if it is not whole |
| `doe augment` | rounded centre points; star points rounded but left outside the range, where a rotatable star point belongs, though never below 1 unless `--out-of-range` says so |
| `doe optimize --steepest`, the stationary point in `doe analyze` | rounded, but not moved inside the range: the path is meant to leave it, and a stationary point can lie outside it |
| `mixture_simplex_lattice`, `mixture_simplex_centroid` | never rounded: the values are proportions, and rounding one would break their sum |

**To keep a factor continuous, say `"dtype": "float"`.** It matters for a
factor written in coded units (`["-1", "1"]`), or for any quantity on a
continuous scale whose ends happen to be whole numbers (a temperature of
`["20", "25"]`). Without it, that factor's middle is 22, not 22.5, and every
point `next-batch` proposes for it is a whole number.

A middle that falls on a half moves off the exact centre when it is
rounded (16.5 to 16), so a Box-Behnken or central composite design is
slightly less balanced in that factor than the textbook one. The analysis
fits the values that were run, so it stays correct. A design already
generated keeps its values: `analyze`, `optimize` and `next-batch` read
`design_matrix.json` back rather than generating the design again.

## `fixed_factors`

Flat dict; each entry is held constant across every run and passed to
`test_script` alongside the varied factors. Names that overlap with
`factors` are flagged at load time so you can't accidentally pass a
varied factor twice.

```json
"fixed_factors": {
  "buffer_volume_ml": "100",
  "stir_rate_rpm":    "200"
}
```

Older configs may instead carry a top-level `static_settings` list of
`"--key=value"` strings (`["--buffer_volume_ml=100"]`). It is still a
known key and is read as `fixed_factors`, but only when there is no
`fixed_factors`; when both are present, `static_settings` is ignored.

## `responses`

```json
{
  "name":        "yield",
  "optimize":    "maximize",   // maximize | minimize
  "unit":        "%",
  "weight":      1.0,           // for multi-objective desirability; above 0
  "bounds":      [0, 100],      // optional [low, high], low below high
  "sn_ratio":    "larger_the_better", // optional Taguchi S/N ratio, see below
  "description": "Mol % converted"
}
```

`optimize` is `maximize` when it is left out. It says which run is best:
`doe next-batch`'s `refine` strategy (and `balanced`, and `model_guided`
when it falls back to `refine`) samples near the lowest value measured for
a response to minimise, and near the highest for one to maximise.

### Taguchi signal-to-noise ratios (`sn_ratio`)

`doe analyze` (console, HTML report and `--csv`) shows Taguchi's
signal-to-noise ratio for each response of a `taguchi` design, and for a
response of any design that sets `sn_ratio`. The runs at each distinct
setting are its replicates (set `block_count` to 2 or more to repeat every
row of the array, for instance once per noise condition), and each setting
gets one S/N ratio in decibels from its n values y (Phadke 1989, *Quality
Engineering Using Robust Design*, ch. 5; Montgomery, *Design and Analysis
of Experiments*):

| `sn_ratio` | S/N | Default for |
|------------|-----|-------------|
| `smaller_the_better` | −10 log10( (1/n) Σ y² ) | `"optimize": "minimize"` on a `taguchi` design |
| `larger_the_better`  | −10 log10( (1/n) Σ 1/y² ) | `"optimize": "maximize"` on a `taguchi` design |
| `nominal_the_best`   | 10 log10( ȳ² / s² ), s² the sample variance | never: set it |
| `none`               | no S/N ratio | |

Whatever the type, higher is better. Below the ratios is Taguchi's response
table: for each factor the mean S/N at each of its levels, the difference
between the largest and smallest of them (delta), the factors' rank by
delta and the level with the highest mean S/N. `--csv` writes them to
`sn_ratios_<response>.csv` and `sn_effects_<response>.csv`.

No ratios are computed, and the section says why, when larger-the-better
meets a value at or below 0, nominal-the-best has a setting run only once
(it needs the variance of at least two replicates) or replicates that are
all equal, or smaller-the-better a setting whose values are all 0. With one
run per setting, smaller- and larger-the-better ratios are of single values
and the section notes it.

## `constraints`

List of Python-syntax expression strings. A run is feasible only if every
expression is true for its settings. An expression may name a fixed factor
(`fixed_factors`) as well as a varied one; where a name is in both, the
fixed value is used, as the runner passes it last.

```json
"constraints": [
  "temperature + pressure <= 250",
  "catalyst != 'A' or temperature <= 150",
  "block_kb * queue_depth * jobs <= 65536"
]
```

(Here `jobs` can be a fixed factor.) Every command that proposes runs
applies them, including constraints added after the first design was run:

| Command | What it does with a run that breaks a constraint |
|---------|---------------------------------------------------|
| `doe generate` | Drops it and prints how many were dropped. |
| `doe next-batch` | Drops it and prints how many were dropped. `refine` centres on the best *feasible* run measured and redraws a run that breaks one; `explore` picks the farthest *feasible* candidate. Each strategy is then asked again, for a larger draw each time, until the batch is full; if it still is not, the message says how many runs are missing. |
| `doe augment` | `d_optimal` chooses only feasible candidates. Fold-over, star and centre runs are fixed points with nothing to draw instead: those that break a constraint are dropped and the message says how many. |
| `doe optimize` | Searches only the feasible region. Its `Predicted optimum` at the observed points is the best feasible observed run (`at observed points within the constraints`), or says that no observed run satisfies every constraint. When the unconstrained optimum breaks a constraint it says so, names the constraint and the unconstrained settings, and reports the best feasible point under `Surface optimum within the constraints`. For a mixture design the best feasible point is the best point of the simplex lattice `--multi` searches that satisfies every constraint, under `Mixture optimum within the constraints`. `--multi` recommends only feasible settings and notes when an infeasible point had a higher desirability; `--steepest` stops the path at the first step that would break a constraint. |

Allowed: arithmetic, comparisons, boolean logic, membership tests.
Banned: attribute access, function calls, imports.

## `settings`

| Key                   | Type   | Default            | Notes |
|-----------------------|--------|--------------------|-------|
| `operation`           | string | `full_factorial`   | One of: `full_factorial`, `plackett_burman`, `latin_hypercube`, `central_composite`, `fractional_factorial`, `box_behnken`, `definitive_screening`, `taguchi`, `d_optimal`, `mixture_simplex_lattice`, `mixture_simplex_centroid`, `linear_sweep`, `log_sweep`, `split_plot`. |
| `block_count`         | int    | `1`                | Replicate the design across this many blocks. |
| `replicate_center`    | int    | `0`                | Append N centre-point runs per block. A continuous or ordinal factor with numeric levels goes to the midpoint of its whole range (5 for levels 0, 5, 10), as `doe augment` centres it; a categorical factor has no middle, even with numeric labels, and stays at its first level. In a mixture design a centre point is the overall centroid (each of q components at proportion 1/q), so it lies on the simplex. No runs are added when no factor has a numeric range. |
| `min_resolution`      | int    | `0` (auto)         | Fractional factorial: bump run count until at least this resolution. At any run count the fraction is the minimum-aberration design. |
| `whole_plot_replicates` | int  | `1`                | Split-plot: replicates of each whole-plot (HTC) level. |
| `lhs_samples`         | int    | `0` (auto)         | Latin hypercube: explicit sample count. |
| `sweep_points`        | int    | `0` (auto)         | Linear/log sweep: explicit point count. |
| `test_script`         | string | `""`               | Path to the script the runner calls. |
| `out_directory`       | string | `""`               | Where `run_*.json` go (and `design_matrix.json`). Left empty, `results` is used. |
| `processed_directory` | string | `""`               | Where `analyze` writes its plots and `report.html`. Left empty, the results directory is used. |

A design may have at most 100,000 runs, counting blocks and centre points:
a larger one (a full factorial of 30 two-level factors, a factor with
100,000 levels, `replicate_center` of a million) is refused before it is
built, with the run count, instead of running until memory runs out. A
`d_optimal` design is also refused when its search would take too long:
when its candidate points (three per two-level numeric factor, the levels
of any other) times its runs pass 120,000, about eight two-level factors.
A `taguchi` design needs an orthogonal array with room for its factors and
levels; the largest are L64(2^31), L64(4^21) and L81(3^40), and a config
past them is an error. A `plackett_burman` design takes any number of
factors: where pyDOE3 has no array of the next size up (24 to 27 factors,
for example), the next array that it has is used and its extra columns
left out.

### Split-plot designs (`split_plot`)

Exactly one factor has `"role": "whole_plot"`: the hard-to-change factor,
set once per whole plot. Each of its levels gets `whole_plot_replicates`
whole plots, and every combination of the other (subplot) factors is run
inside each whole plot.

- **Run order.** The order of the whole plots is shuffled, then the order
  of the runs inside each whole plot; `--seed` makes both repeatable. The
  runs of one whole plot always stay together. With `block_count` above 1,
  blocks run in order and the shuffling happens inside each block.
- **Whole-plot ids.** Every whole plot has its own `whole_plot_id`, unique
  across blocks: with 4 whole plots per block, block 2's are 5 to 8.
- **ANOVA.** The whole-plot factor is tested against Whole-Plot Error
  (between whole plots under the same level). Every subplot factor, every
  whole-plot x subplot interaction and every subplot x subplot interaction
  is tested against Subplot Error. Interactions of three or more factors
  are pooled into Subplot Error. With `block_count` above 1 the blocks
  are a row of their own in the whole-plot stratum (`Block`, not tested),
  and Whole-Plot Error is what is left between whole plots of the same
  level in the same block, as in Montgomery's split-plot ANOVA with the
  replicates as blocks (see [Validation](validation.md)). Every row is a
  sequential (Type I) sum of squares, in that order, so with runs missing
  (`--partial`, `--filter-runs`) the rows and the two errors still add up
  to the total.
- **Effects and trends.** The same split again: the whole-plot factor's
  effect Std Error and 95% CI, and its ordinal linear and quadratic trend
  F tests, use Whole-Plot Error and its df; every other factor's use
  Subplot Error (Montgomery, *Design and Analysis of Experiments*,
  split-plot chapter).
- **Achieved power.** The same split: the whole-plot factor's power and
  minimum detectable effect come from Whole-Plot Error (a note under the
  table gives its MS and df), every other factor's from Subplot Error.
  With `whole_plot_replicates: 1` Whole-Plot Error has no df, so the
  whole-plot factor shows power 0 and an infinite MDE.

## `runner`

| Key            | Type   | Default       | Notes |
|----------------|--------|---------------|-------|
| `arg_style`    | string | `double-dash` | `double-dash` (`--name value`), `env` (`NAME=value`), `positional`. |

With `env` the variable is the factor's name in upper case with each
character other than a letter, digit or `_` replaced by `_` (`batch-size`
is `BATCH_SIZE`; a name starting with a digit gets a leading `_`), in every
runner, and `doe.runner.parse_factors` reads that name. Two factors (or fixed
factors) whose names give the same variable, such as `a-b` and `a_b`, are an
error. With `double-dash` a value may start with `-` (`-O2`):
`parse_factors` takes the token after `--name` as its value.

Results are always read from `run_<id>.json`. Configs written by doehelper
0.7.0 and earlier carry a `result_file` key here. It is no longer a known
key: loading such a config prints `Warning: unknown key 'result_file' in
runner; it is ignored.` (an error with `--strict`). Delete the key to
silence it.

## `adaptive`

Optional. Required for `doe next-batch` to do anything useful.

```json
"adaptive": {
  "strategy":                 "bayesian",  // refine (default) | explore | balanced | model_guided | bayesian | multi_objective
  "batch_size":               4,           // default 4
  "response_name":            "yield",     // the response to work on (every strategy but multi_objective); default: the first
  "stopping_effect_threshold": 0.0,
  "stopping_power_threshold":  0.0,
  "stopping_max_phases":      10
}
```

A `strategy` not in that list, or a `response_name` that is not one of the
`responses`, is an error (they used to fall back to `balanced` and to the
first response).

Each `doe next-batch` checks the stopping rules first. When one is met it
prints `Stopping recommended: <reason>` and generates nothing; that call is
not a phase. A threshold set to `0` is off. `stopping_max_phases` must be 1 or
more: it cannot be turned off, but may be as large as you like.

| Key | Stops when |
|-----|------------|
| `stopping_max_phases` | this many batches have been generated. |
| `stopping_effect_threshold` | the largest fitted effect is below this, in the response's units. |
| `stopping_power_threshold` | the power to detect the largest fitted effect has reached this (0 to 1). |

The effect and power rules fit a first-order model to every run so far, for
the response `next-batch` works on. A numeric factor's effect is the fitted
change from its lowest level to its highest, so the settings adaptive
batches add in between do not count as levels of their own; a categorical
factor's is the spread of its fitted level effects. The power is that of the
model's F test for the factor with the largest effect (alpha 0.05), taking
the fitted effect as the true one. Neither rule fires until there are more
runs than model terms, and the power rule needs at least one degree of
freedom left for error.
