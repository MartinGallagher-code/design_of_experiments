# doe — User Guide

A practical tour of the DOE helper tool, from first config to a finished
analysis report. Every step links to the relevant CLI subcommand and to
its in-tree reference page.

## Table of Contents
- [Install](#install)
- [The five-step workflow](#the-five-step-workflow)
- [Choose a design](#choose-a-design)
- [Author the test script](#author-the-test-script)
- [Run the experiment](#run-the-experiment)
- [Analyse the results](#analyse-the-results)
- [Iterate](#iterate)
- [Reference](#reference)

---

## Install

```bash
pip install -e ".[dev]"
```

The CLI installs as `doe`. Run `doe --help` to list every subcommand.

---

## The five-step workflow

```
┌─────────────────┐    ┌──────────────┐    ┌──────────────┐    ┌────────────┐    ┌──────────────┐
│ 1. scaffold-    │ →  │ 2. scaffold- │ →  │ 3. generate  │ →  │ 4. run     │ →  │ 5. analyze   │
│    config       │    │    test      │    │              │    │            │    │              │
└─────────────────┘    └──────────────┘    └──────────────┘    └────────────┘    └──────────────┘
       config.json         test.py            run.sh            run_*.json         report.html
```

Every step persists its output on disk so you can re-enter the workflow
at any point.

---

## Choose a design

If you don't already know the right design, ask:

```bash
doe suggest --factors 4 --budget 30 --goal response_surface
```

This prints a recommendation (the operation and its run count, and, where
they apply, `min_resolution`, `lhs_samples` and an adaptive strategy, with
the reasons) and then a complete config as JSON: placeholder factors and
responses, and every setting, `block_count` and `replicate_center`
included. Copy everything from the opening `{` to the end into
`config.json`, rename the factors and responses, then
`doe scaffold-test --config config.json` and
`doe generate --config config.json`. The suggester recommends no blocks or
extra centre runs of its own (a Box-Behnken or central composite design
already holds its centre points), so those two settings are 1 and 0.
`doe init` with the same options writes the same config, with the
template's notes on each setting.

The run count is the number of runs `doe generate` builds for the snippet:
the suggester builds each candidate design on placeholder factors and counts
it. For a two-level screening design the resolution it reports comes from
the built design's alias structure (a design that turns out to be the full
factorial has no resolution to report). When even the smallest design for
the goal needs more runs than `--budget`, the output says so. `--categorical`
must be between 0 and `--factors`; with a response-surface goal the
categorical factors are held in `fixed_factors` and the surface is fitted
over the continuous ones. `doe init --factors ... --budget ... --goal ...`
writes the same recommendation into a config.

The decision tree behind it is the standard Box-Hunter-Hunter advice:

| Goal              | Tight budget        | Comfortable budget        |
|-------------------|---------------------|---------------------------|
| screening         | Plackett-Burman     | Fractional factorial Res IV |
| response surface  | definitive_screening | Box-Behnken or central composite |
| optimization      | Latin hypercube + bayesian | LHS seed + bayesian / multi_objective batches |

If you'd rather edit a starter config by hand:

```bash
doe scaffold-config             # writes config.json with sample factors
```

The starter file flags every decision-point with `_<key>_options` showing
the alternatives separated by `|`. Replace the sample factors and pick
one alternative per option-style field.

---

## Author the test script

The runner calls a user-supplied `test_script` once per design row. Don't
hand-author the contract — run

```bash
doe scaffold-test --config config.json [--language py|sh]
```

It writes a starter `test.py` (or `test.sh`) prefilled with the right
argument-parsing block for your `arg_style` (`double-dash` / `env` /
`positional`) and a TODO marking where to plug in your real test. Python
scaffolds use the `doe.runner` helper:

```python
from doe.runner import parse_factors, emit
factors, out = parse_factors(["temperature", "pressure"])
results = run_my_simulation(int(factors["temperature"]),
                            float(factors["pressure"]))
emit(out, throughput=results.throughput, latency=results.latency,
     _expected=["throughput", "latency"])
```

`emit(_expected=...)` validates that you returned every response your
config declares — typos at this layer become a clear error rather than
silently-missing analysis output.

If your "test" is just a Python function (no shell), skip the runner
entirely:

```bash
doe simulate --config config.json --func sim.py:run_one
```

---

## Run the experiment

```bash
doe generate --config config.json [--seed N]
bash run_experiments.sh
```

`doe generate` writes `run_experiments.sh` plus `results/design_matrix.json`
(persisted so analyze and friends are deterministic).

Useful flags:

| Flag                  | What it does                                   |
|-----------------------|------------------------------------------------|
| `--session [PREFIX]`  | Each invocation writes results to a fresh `<out>/<PREFIX>-<TIMESTAMP>/` (`-2`, `-3`, ... when that name is taken) and updates `<out>/latest`. |
| `--parallel N`        | Emit a `ThreadPoolExecutor` runner with N concurrent workers (N above 1 always writes Python, whatever `--format` says). |
| `--executor slurm`    | Emit an `sbatch --array` submission. Plus `--slurm-{partition,time,cpus-per-task,mem,max-concurrent}`. |
| `--resolution N`      | For `fractional_factorial`: use the fewest runs that reach at least Resolution N (2^k runs hold up to 2^(k-1) factors at Resolution IV; Resolution VI holds 11 or 12 factors in 256 runs and 13 to 18 in 512). The fraction is the minimum-aberration design for those runs, from FrF2's catalogue: the highest resolution they allow and, at it, the fewest aliased pairs of the shortest words. |
| `--replicate-center N` | Append N centre-point runs per block for pure-error / lack-of-fit. |

If you'd rather record results by hand:

```bash
doe record --config config.json --run 1
```

---

## Analyse the results

```bash
doe analyze --config config.json
```

Produces a console report and `results/report.html`. The HTML page has a
sticky table-of-contents at the top.

For each response, `analyze` reports:

- **Main effects** with each effect's standard error and 95% confidence
  interval (2-level factors) + Pareto chart.
- **Interaction effects** for two-level factor pairs.
- **ANOVA** with sequential (Type I) sums of squares from a
  least-squares fit, so the rows add up to the total for any design.
  A factor run at three or more numeric levels gets a linear and a
  quadratic row (`A`, `A^2`). One of five error paths is chosen
  automatically: pooled / replicates (the residual split into lack of
  fit and pure error) / Lenth's method (saturated designs) / split-plot
  (when `operation: split_plot`, with two error terms and rows for the
  two-factor interactions; see
  [Split-plot designs](config.md#split-plot-designs-split_plot)) /
  blocked. Replicate detection is
  block-aware so block variance can't double-count. A saturated design
  (no residual df, e.g. 7 factors in 8 runs) gets no F tests: each
  effect is listed with Lenth's PSE, t ratio and p-value on m/3 df and
  judged against the margin of error (ME) and simultaneous margin (SME).
  Terms aliased with earlier ones are named in one line, not tested.
- **Ordinal trends** decomposing >2-level factor effects into
  linear + quadratic components: orthogonal polynomials for the actual
  level values and spacing (and run counts), so the two sums of squares are
  separate parts of the factor's and R² (L+Q) is at most 1.
- **Knee-point detection** (with `--knee`) for saturating curves, on the
  console and in the HTML report.
- **Model adequacy**: PRESS / predicted R², Shapiro-Wilk on residuals,
  Durbin-Watson, run-order drift slope, max leverage, max Cook's
  distance with the F(0.5, p, n-p) cutoff. p, the parameters, is the
  number the runs estimate (the rank of the model, as statsmodels counts
  it), and the adjusted R² uses the same count: aliased interactions (a
  Resolution IV fraction's AB = CD) count once, and squared terms that a
  two-level design with centre points estimates only together count as
  one curvature term.
- **Stationary point** when a quadratic RSM fits — classified as
  maximum / minimum / saddle / stationary_ridge / rising_ridge /
  falling_ridge from the Hessian
  eigenvalues, decoded into natural factor units. An eigenvalue under 5%
  of the largest makes a ridge: a `stationary_ridge` when the stationary
  point along it lies in the design region (a line of near-equal maxima or
  minima), a `rising_ridge` (or `falling_ridge`, for minima) when it lies
  outside, so the response keeps rising (falling) along it; the location
  is then the point of the ridge nearest the centre. Categorical factors are
  left out (averaged over their levels, with a note). It is
  `not determined`, with the reason, when the runs cannot estimate each
  squared term (a two-level design, with or without centre points).
  `diagnostics_<response>.png` is drawn from the same model Model Adequacy
  reports.
- **Achieved power** — per-factor power at δ = 2σ (from the actual
  residual MS) and minimum detectable effect at 80% power. δ is the
  difference between two level means and the non-centrality is
  r·δ²/(2σ²) with r the runs at the factor's least-run level. The levels
  are the ones the design runs (three for a Box-Behnken factor given two
  in the config), so the main-effects parameters count one per level
  beyond the first. Centre runs (every numeric factor at the midpoint of
  its range) are left out of the levels and their counts: they add to the
  error and the curvature check, not to a main effect. So a 2^3 with
  centre points has two levels per factor, while a Box-Behnken factor
  keeps its middle level, which its edge runs also set. Not shown when the error term is
  Lenth's pseudo standard error (an unreplicated design with no residual
  df), since that has no real error degrees of freedom; the error df used
  is never more than the runs minus the main-effects parameters.
- **Cross-validation** — k-fold predicted-vs-actual + RMSE / MAE / R²<sub>cv</sub>.
  The folds are seeded (the design's `--seed`, else 0), so the figures
  repeat; a split whose training runs cannot identify the model falls back
  to leave-one-out, with a note (see `--cv-folds` in
  [Commands](commands.md#analysis)).
- **Alias structure** when the design is fractional factorial or
  Plackett-Burman.
- **Scheffé canonical model** for a mixture design, in place of the
  ANOVA, stationary point and achieved power, which do not apply to
  components that add to 1. `doe optimize` and `doe predict` use it too,
  and the optimum is searched for on the simplex only (see
  [Mixture designs](commands.md#mixture-designs)).

Skip the per-response RSM refit on big designs: `--no-rsm`.

For variance-based sensitivity over the surrogate (quadratic when there is
a run more than its terms, otherwise linear when there are at least two more
runs than factors):

```bash
doe sensitivity --config config.json --n-samples 1024 --csv sobol.csv
```

`--n-samples` is the Sobol base sample count, at most 100,000. A
categorical factor (or any factor whose levels are not numbers) is part of
the surrogate with its level columns and is sampled uniformly over its
levels, so its indices measure the effect of switching level; the output
names the factors sampled that way.

---

## Iterate

### Sequential / adaptive batching

```bash
doe next-batch --config config.json
```

Reads the existing results, fits the response surface (or a GP), and
proposes the next batch. Strategy via `cfg.adaptive.strategy`:

| Strategy           | When to use                                              |
|--------------------|----------------------------------------------------------|
| `refine`           | Default. Sample near the current best run.               |
| `explore`          | Space-filling — pick points distant from existing ones.  |
| `balanced`         | Half refine, half explore.                               |
| `model_guided`     | Heuristic surrogate + max-leverage candidates.           |
| `bayesian`         | GP + Expected Improvement (q-EI w/ constant-liar). Single response. |
| `multi_objective`  | One GP per response + random-Tchebycheff EI. ≥2 responses. |

The best run is the best for the response's direction: the lowest value for
a response with `"optimize": "minimize"`, and the highest for one with
`"optimize": "maximize"` or no `optimize` at all. `refine`, `balanced`'s
refine half and `model_guided` (when its model cannot be fitted, it falls
back to `refine`) all centre on it.

The GP backend (`bayesian` / `multi_objective`) handles numeric **and
categorical** factors via a one-hot + RBF mixed encoder and uses
heteroscedastic noise from replicate scatter when present.

### Comparing sessions

After re-running an experiment with `--session`:

```bash
doe compare --config config.json --baseline results/v1 --candidate results/latest
doe trend   --config config.json --sessions results/v1 results/v2 results/v3
```

Runs are paired by their factor settings; replicated settings (blocks,
centre points) are paired replicate by replicate in run-id order, so every
run counts. `compare` reports paired-run deltas with a t-test and Cohen's d, plus a
session-as-factor regression that splits the change into a uniform
intercept shift versus per-factor slope shifts. `trend` regresses across
≥ 2 sessions and reports per-session means + intercept / slope drift
per session step. Both can write HTML (`--html`) and CSV (`--csv`).
Each session's run IDs are read against the `design_matrix.json` in that
session's directory (the runner copies one into every session); a directory
without one uses the design saved in `out_directory`, and with neither the
command stops with an error rather than regenerate the design, whose new
random run order would pair results with the wrong settings. A text level's
effect is "last level minus first" in the order the config lists the
levels, as in `doe analyze`, so the two print effects of the same sign.

### Calibrating a parametric simulator

```bash
doe calibrate --config config.json \
    --func sim.py:simulate \
    --params noise_level:0.0:1.0 leak_rate:0.0:0.5 \
    --observed results/baseline-20260101 \
    --report calibration.json
```

Fits the simulator's free parameters (with bounds) to observed data via
`scipy.optimize.minimize` and reports RMSE before/after. The run IDs in the
observed results are matched against the design saved in the observed
directory itself (every session holds a copy of `design_matrix.json`); if
that directory has none, the design comes from `--results-dir`, the `latest`
session or `out_directory`, as for `doe analyze`. Leave out `--observed` to
calibrate against that results directory.

### Sharing & reproducing

```bash
doe archive --session results/baseline-20260101 \
            --config config.json --output baseline.tar.gz \
            --extra results/report.html
doe serve --root results/             # browse sessions on localhost
```

Archives include a `manifest.json` with SHA-256 sums for every entry.

---

## Reference

- [`cookbook.md`](cookbook.md) — short recipes for the most common questions ("I have replicates and want lack-of-fit", etc.).
- [`commands.md`](commands.md) — CLI command reference.
- [`strategies.md`](strategies.md) — when to pick which adaptive strategy.
- [`config.md`](config.md) — every config key with defaults.
- [`releasing.md`](releasing.md) — how the auto-release pipeline works.
- [`doe_fundamentals.md`](doe_fundamentals.md) — DOE theory primer.

---

## When things go wrong

| Symptom                                       | Cause / fix                                         |
|-----------------------------------------------|-----------------------------------------------------|
| `could not convert string to float: ''`       | Empty value in a `run_*.json`. Use `--partial` or fix the file. |
| Significant main effect that flips on retest  | Resolution III aliasing — check the alias structure section. |
| `MS_error` is tiny / ~0                       | Fewer params + perfect-fit residuals; pure error needs replicates. A residual below 1e-20 of the total sum of squares is taken as an exact fit: Error SS 0, no F tests, and no Durbin-Watson, drift, normality or Cook's distance findings on rounding noise. |
| Predicted optimum is outside the design region | The response is increasing toward the boundary. Run an `--executor` follow-up to extend. |
| `doe optimize` prints `Surface optimum not found` | The optimiser did not converge and the point it stopped at fails doe's optimality check; the line under it says why. The best observed run and the optimum at the observed points are still printed. |
| `doe optimize` says `Model quality: Significant lack of fit` with a high R² | The replicated runs scatter less than the model misses them by (lack-of-fit F test, p < 0.05), so the model leaves out real structure, often curvature. Its surface predictions are not reliable, however high R² is; fit more levels or a higher-order design. With no replicates there is no test, and the verdict is R²'s alone. |
| A `Note:` line under `doe optimize`'s surface optimum | The optimiser stopped early, but the point passes the same optimality test computed exactly (its projected gradient, relative to the surface's scale), so it is reported. |
| Cook's distance flags too many runs           | Pre-PR #14 the threshold was `4/n`; upgrade to current main where it's `F(0.5, p, n-p)`. |
| `latest` symlink points at a stale session    | Re-run with `--session` to repoint, or pass `--results-dir` explicitly. |
