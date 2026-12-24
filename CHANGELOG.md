# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0rc4] — 2026-12-23

The next release candidate: a fault in the Slurm runner and the gaps found
while the reference to doehelper was written from its source (shared_tools
tickets DOE-043 and DOE-044).

### Fixed

- **A Slurm job's first submission no longer loses its output.** Slurm
  opens the files `--output` and `--error` name before the script starts,
  and many releases do not create their directory, but only the script
  created `slurm-logs/`. `doe generate --executor slurm` now creates it
  beside the script. The script names it by its absolute path, so the job
  can be submitted from any directory; the path was relative to the
  directory `sbatch` was run in. Read from Slurm's documentation and
  source, not tried on a cluster.
- `doe info` (and `doe generate --dry-run`) prints the alias structure of a
  Plackett-Burman design, as `doe analyze` does.
- The HTML report shows the ordinal trends `doe analyze` prints and, from
  `doe analyze --knee`, the knee points with their plots.
- The help of `--no-rsm` (`doe analyze` and `doe report`) says that it skips
  cross-validation too, and the help of `--parallel` that N above 1 always
  writes a Python runner, whatever `--format` says.
- The note on `block_count` in the config `doe scaffold-config` writes said
  it splits the runs into blocks. It repeats the whole design in each
  block, and the note now says so.

## [1.0.0rc3] — 2026-12-23

The faults found in 1.0.0rc2 while the doehelper book was moved to it
(shared_tools ticket DOE-042), each with a test.

### Fixed

- **doehelper starts on Python 3.14.** It imported `Traversable` from
  `importlib.abc`, where Python 3.14 no longer has it, so every `doe`
  command ended in an `ImportError`. The name is only used for type
  checking and is no longer imported when `doe` runs.
- **The advice on missing results no longer costs you a batch.** After
  `doe next-batch` or `doe augment`, `doe analyze` with runs missing said
  to run `doe generate`, which would have replaced the saved design
  without the runs those commands had added. It now says to run the runner
  scripts you have, and not to generate again.
- **Lenth's table gives an effect the sign the main effects give it.** A
  factor whose levels are words was coded in alphabetical order there and
  in `lenth_RESPONSE.csv`, not in the config's, so the two could disagree.
  Sizes, p-values and verdicts were right.
- A `null` or empty response in a result file counts as missing in
  `doe optimize` and the HTML report too, as in `doe analyze`; they ended
  in a traceback. A `NaN` is refused by name; `doe optimize` fitted it and
  printed `nan` coefficients.
- A result file that holds JSON but not an object (a list, a number) is a
  corrupt file, named in the error, in every command that reads it; and so
  is one that is not UTF-8. `doe compare`, `doe trend` and `doe calibrate`
  pass over it, as they do other corrupt files.
- Factors in the list form may have JSON numbers for levels
  (`["x", 1, 2]`): `doe info` and `doe generate` ended in a traceback.
- A `continuous` factor with a level of `nan` or `inf` is refused.
- `definitive_screening` accepts a two-level `categorical` factor whose
  levels are words; it built the design for one but refused the config.
- `doe power` refuses a `--sigma` that is not a finite number and a
  `--delta` that is not a finite number above zero.
- `doe status` says to delete a corrupt result file before running the
  runner script again, which skips a run whose file exists, and warns of
  a completed run that has no usable value for a response.
  `doe record --run all` offers a run whose file is corrupt.
- `doe augment --format py` writes `run_experiments_augmented.py` by
  default, not Python in a `.sh` file, and `doe augment` says how to run
  the script.
- `doe simulate --overwrite` says which runs it failed on still have their
  earlier results.
- `doe calibrate` names the parameter whose range is not made of numbers.
- `doe serve --port 0` prints the port in use.
- Output cut short by what reads it (`doe analyze ... | head`) no longer
  prints `Error: [Errno 32] Broken pipe`. The exit status is still 1.
- `doe scaffold-config`'s note on `lhs_samples` names every design that uses
  it, and `docs/config.md` says that `stopping_max_phases` cannot be 0.
- `docs/release-checklist.md` names the current candidate.

### Changed

- CI runs the tests on Python 3.13 and 3.14 as well.
- CI's dependency audit accepts one advisory, CVE-2026-137940 in pillow
  13.0.0, until pillow has a fixed release: `doe` does not use the part at
  fault.

## [1.0.0rc2] — 2026-12-17

The next release candidate (shared_tools ticket ST-049). Nothing in `doe`
changes.

### Changed

- `CLAUDE.md` no longer links the owner's ticket board, which is private:
  the line now says the board is private and that only public things are
  linked.

## [1.0.0rc1] — 2026-12-17

The release candidate for 1.0.0 (shared_tools ticket DOE-035). A release
candidate is the version that should become 1.0.0 unless something is
found wrong with it: it is published to PyPI as a pre-release, so
`pip install doehelper` keeps installing 0.9.3 and only
`pip install --pre doehelper==1.0.0rc1` gets it. **Features are frozen**
from this version until 1.0.0: only fixes go in, each as the next release
candidate (1.0.0rc2, ...). What 1.0 needs, how to try the candidate on a
real experiment and how to report what you find are in
`docs/release-checklist.md`.

### Added

- `docs/release-checklist.md` (in the manual's Development section): the
  criteria for 1.0 from the readiness plan (DOE-030 to DOE-041) and where
  each stands, a guide to running the release candidate on one or two
  real experiments, and what blocks 1.0 against what can wait for 1.0.1.
- `docs/releasing.md`: a "Pre-releases" section.
- `docs/config.md`: what an `ordinal` factor with numeric levels promises.
  It is a numeric range, as it already was everywhere doe computes a
  setting (centre and star points, `doe next-batch`), so `doe optimize`'s
  surface optimum can fall between its levels (4 for levels 1, 3 and 5);
  text levels keep it to the levels listed. A test pins both.

### Changed

- `release.yml` marks the GitHub release of a pre-release version (`a`,
  `b`, `rc` or `dev` in it) as a pre-release. Publishing to PyPI is
  unchanged.
- `CONTRIBUTING.md`: the feature freeze until 1.0, and that a fix moves the
  release candidate.

### Fixed

- `doe next-batch` (`plan_next_batch`) with no result file at all printed
  a "Partial mode: analyzing 0/N completed runs" line and raised an error
  about a partial analysis, which next-batch does not do; its own "Run the
  initial experiment first." message, meant for this case, could only be
  reached with a design of no runs. It now checks for result files first
  and gives that message, with nothing on stdout.

## [0.9.3] — 2026-12-17

The mutation testing's second pass (shared_tools ticket DOE-040): every
mutant of the eight statistical modules run afresh, and every survivor
killed by a new test or recorded with its reason.

### Added

- `tests/test_mutation_pass2.py` (246 tests) and
  `tests/test_mutation_plots.py` (19): hand-worked values for what
  the fresh run of 0.9.2 showed unchecked. Among them: which error each
  effect's standard error comes from in a split-plot design; analyze's
  results folder, exclusions, missing and unreadable responses, the
  declared level order, the plot file names and the alias table of the
  factors analysed; ordinal trends and R² with a flat response or a total
  SS below 1; fit_rsm on no data, a saturated fit and a square the runs
  barely estimate; cross-validation's skipped and badly drawn folds;
  Cook's distance, Durbin-Watson and the drift check; the run counts the
  size check refuses on; and the data each plot draws (points, lines,
  labels, surfaces), not only that it writes a file.

### Fixed

- `test_mutation_adaptive`'s check that the sampling strategies draw
  feasible runs themselves looked for the "Constraints removed" message on
  stdout; generate_design prints it to stderr, so the check could never
  fail. It reads stderr now.

### Changed

- mutmut's `timeout_multiplier` is 2.0 (`pyproject.toml`): at the default
  of 15 a mutant that made the tests loop held a worker for up to an hour.
- `docs/validation.md` and `docs/mutation-survivors.txt`: the scores of
  the full run before and after the new tests (82.2% and
  91.9% of 14,925 mutants killed), and every survivor left
  categorised, none open.

## [0.9.2] — 2026-12-15

A contributor licence agreement (shared_tools ticket DOE-041).

### Added

- `CLA.md`, a contributor licence agreement: contributors keep their
  copyright and license their work to the maintainer under any terms, so
  it can be offered under commercial licences as well as
  GPL-3.0-or-later. It is shared_tools' `templates/CLA.md`, unchanged.
  `CONTRIBUTING.md` and the pull request template ask each contributor to
  agree to it, the README links it, and the sdist ships `CLA.md` and
  `CONTRIBUTING.md`.

## [0.9.1] — 2026-12-15

Follow-ups to the adversarial review (shared_tools ticket DOE-034): the
Slurm runner's array, the example runner and the use-case Factors tables.

### Fixed

- The Slurm runner's `#SBATCH --array` named `1-N` while each task ran the
  run whose ID was its task ID, so a design whose run IDs did not run
  1 to N (a next batch numbered 9-11, say, rendered with
  `doe.codegen.generate_script`) submitted tasks that stopped with
  "Unknown SLURM_ARRAY_TASK_ID" and never ran its runs. The array now
  lists the design's own run IDs (`9-11`, `1-3,7`); a design from
  `doe generate`, numbered 1 to N, still gets `1-N`.
- The example runner checked in as `use_cases/01_reactor_optimization/run.sh`
  predated the current runner (its "Run 1 / 15" progress line, unquoted
  values, no moving aside of a failed run's partial result). It is
  regenerated from the current template on the use case's saved design,
  and a test fails when it no longer matches what `doe generate` writes.
- Use-case README Factors tables that disagreed with their `config.json`:
  `302_ceramic_glaze_firing` (clay_type, glaze_thickness and hold_time have
  three levels, not two), `05_material_formulation`,
  `32_load_balancer_algorithm` and `38_data_lake_partitioning` (a
  three-level factor shown as Low/High) now list every level;
  `11_infiniband_network` shows rdma_cm as the 0/1 continuous factor the
  config has (it said on/off, categorical); `22_prefetch_strategy`'s table
  has the standard columns. A test checks every use case's table (names,
  levels, type and unit) against its config.

## [0.9.0] — 2026-12-15

Follow-ups to the adversarial review (shared_tools ticket DOE-034): Taguchi
signal-to-noise ratios, a complete config from `doe suggest`, the
definitive screening design with categorical factors checked against its
paper, and an immediate refusal of a fraction too big to build.

### Added

- F58: `doe analyze` (console, HTML report, `--csv`) computes Taguchi
  signal-to-noise ratios: for each distinct setting, over its replicates,
  smaller-the-better −10 log10(mean y²), larger-the-better
  −10 log10(mean 1/y²) or nominal-the-best 10 log10(ȳ²/s²) (Phadke 1989),
  and the response table of mean S/N per factor level, delta, rank and
  best level. A response's new `sn_ratio` key picks the type; on a
  `taguchi` design it defaults from `optimize`. Larger-the-better with a
  value at or below 0, and nominal-the-best without replicates, are
  refused with the reason and the rest of the analysis goes on.

### Changed

- F61: `doe suggest` prints a complete config as valid JSON (the one
  `doe init` writes with the same options, without its notes), with
  `block_count` and `replicate_center`, that `doe generate` runs as it
  stands, in place of a settings sketch ending in `...`.
- A definitive screening design with categorical factors, checked against
  Jones and Nachtsheim's (2013) DSD-augment construction (run counts,
  zeros replaced by ±1 in fold-over pairs, two centre runs): it was that
  construction. The sign put in place of each zero is now chosen so that
  as few pairs of categorical factors as possible correlate by 6/n rather
  than 2/n (4 continuous and 2 categorical factors: 0.43 before, 0.14 now).

### Fixed

- A `fractional_factorial` that no fraction within the run limit can reach
  (18 factors at Resolution 17) was refused only after a search of about
  a minute. The Griesmer bound on the defining relation gives the fewest
  runs any fraction at that resolution can have, so such a design is
  refused at once and the search for a possible one starts there.

## [0.8.22] — 2026-12-15

Follow-up fixes after the adversarial review's five slices merged
(shared_tools ticket DOE-034, follow-ups).

### Fixed

- The response surface coded a text factor's levels alphabetically, while
  `doe analyze` takes them in the config's order (F2/F53): for levels
  `["low", "high"]` the RSM coefficient had the opposite sign to the main
  effect. The fit, `predict`, `optimize`, `--steepest`, `next-batch` and the
  report now take a categorical factor's levels in the order the config
  lists them: the first is coded -1 (or has no column when there are more
  than two), so a coefficient has the sign of the effect. Predictions and
  optimum levels are unchanged; coefficient signs and `name[level]` column
  names follow the new order.
- `doe compare` and `doe trend` sorted text levels alphabetically too, so a
  per-factor effect delta or slope drift could have the opposite sign to
  `doe analyze`'s effect. They now use the config's order.
- `doe compare` and `doe trend` regenerated the design without a seed for
  a session with no `design_matrix.json`, so results could be paired with
  another run's settings. Such a session now uses the design saved in
  `out_directory` (with a note on stderr), and with neither the command
  stops with an error.
- `doe sensitivity` silently left out categorical factors. A factor coded
  by its levels is now sampled uniformly over them and gets its own Sobol
  indices; the output names the factors sampled that way.
- A negative whole number in the config was reported as "must be 0 or
  more, not a whole number (-3)". A value out of range now reads "must be
  0 or more, not -3"; `adaptive.batch_size` and `stopping_max_phases`
  check the type and the range separately.
- `doe calibrate` with a simulator that returns something other than a
  dict ended in a TypeError traceback. It is now one `Error:` line and
  exit status 1.
- The bash and Python runners' progress line divided the run ID by the
  batch size ("Run 9 / 3" for a next batch). It now reads "Run 9 (1 of 3)".
- `doe info --seed` (and `generate`, `augment`, `next-batch`) printed
  "Constraints removed ..." on stdout. It now goes to stderr.
- One helper now turns a mixture proportion into a component setting
  (`design._mixture_level`); `_mixture_settings` (augment, next-batch) uses
  it. No change for numeric levels.

### Checked

- `doe optimize` with fewer runs than mixture components (3 components,
  2 runs) already reports the Scheffé terms as not estimable and gives no
  optimum (F25); a test now guards it.

## [0.8.21] — 2026-12-15

The mutation testing finished (shared_tools ticket DOE-040).

### Fixed

- `doe optimize --multi` searched no grid at all when one of the responses
  had no data: that response was skipped for the observed runs, as the
  warning says, but every grid point was ruled out for lacking it, so the
  recommendation fell back on the best observed run. The response is now
  skipped on the grid too, as the mixture version already did.

### Added

- Tests (`tests/test_mutation_reports.py`) that compare the whole printed
  report of `doe optimize` (plain and mixture, single and `--multi`) on
  studies worked by hand, so a changed word, unit or rule is caught as well
  as a changed value.
- Tests (`tests/test_mutation_finish.py`) for what the fresh run showed
  unchecked: the fold-over's metadata, the D-optimal augment's run count,
  the refusal of star points, a blocked split-plot ANOVA worked by hand,
  the catalogue read afresh, Resolution VI by construction, the adaptive
  batch's record and shortfall message, and the mixture report's
  lack-of-fit verdict.

### Changed

- mutmut runs each mutant's tests in a process forked from a clean server
  (`process_isolation = "forkserver"` in `pyproject.toml`): forked from
  mutmut's own process, a worker inherited the suite's leftovers, and 728
  mutants came out "suspicious" or survived only because of them.
- `docs/validation.md` and `docs/mutation-survivors.txt`: a fresh mutmut
  run of the eight modules, every survivor categorised after reading its
  diff, and what was not run recorded.

## [0.8.20] — 2026-12-15

Design generation and aliasing faults found by the adversarial review
(shared_tools ticket DOE-034, design slice).

### Fixed

- F8: `replicate_center` on a mixture design added runs at the middle of
  every component's range (A = B = C = 0.5, adding to 1.5), off the simplex.
  A mixture design's centre point is now the overall centroid, every
  component at proportion 1/q.
- F9: a categorical factor with numeric labels got an invented middle
  level (`cat=1.5`) in centre-point replicates and in a definitive
  screening design. Centre points now hold a categorical factor at its
  first level, as `doe augment` does; a definitive screening design keeps
  it at its two levels (Jones and Nachtsheim 2013), with the centre run
  split in two, one run more.
- F10: after constraints removed runs from a fractional factorial,
  `doe info` printed the alias map of the runs before the constraints, and
  `doe analyze` called the runs left Resolution V with "main effects and
  2FIs all estimable" from 12 runs of rank 12. Now both report the partial
  aliasing of the runs left, give no resolution, and say when the runs
  cannot estimate every main effect and two-factor interaction. Two
  identical factor columns are now Resolution II, not "V or higher".
- F11: a `fractional_factorial` whose `min_resolution` could not be met
  short of a design over 100,000 runs (17 factors at Resolution 18)
  skipped the run limit and built 131,072 runs. It is refused before it is
  built, at once.
- F12: `doe info` scored a mixture design on the intercept-plus-linear
  model, singular when the components add to 1: D 0%, A 0%, G 95%. A
  mixture design is now scored on the Scheffé model `doe analyze` fits,
  D-efficiency relative to the D-optimal mixture design (the {q, 2}
  lattice scores 100%), A-efficiency shown as n/a.
- F13: a centre point put a factor with three or more numeric levels at
  its first level (B = 0 for levels 0, 5, 10); it now goes to the middle of
  the whole range, as `doe augment` centres it.
- F14, F55: the fundamentals guide gave central composite run counts of
  13/20/31 and star points beyond the factorial range, and Box-Behnken 46
  runs at 5 factors, and 50 use cases promised star points beyond the
  range. `central_composite` builds the face-centred CCD (alpha = 1, 8
  centre points: 16/22/32/50 runs) and Box-Behnken has 3 centre points (43
  at 5 factors); the docs now say so.
- F15: `central_composite` with one factor ended in a pyDOE3 traceback;
  it is now a config error, "requires at least 2 factors".
- F16: the alias structure in `doe info` used letters a, b, c with no key
  and printed the defining relation as a bare word; it now uses the factor
  names (`temp = press*cat*dur`) and writes `I = temp*press*cat*dur`.
- F38: G-efficiency of a rank-deficient design could pass 100% (300% for a
  one-run design); it is now 0, as D and A are.

## [0.8.19] — 2026-12-15

CLI and documentation fixes from the adversarial review (shared_tools
ticket DOE-034).

### Fixed

- F28: a `continuous` factor whose levels are not all numbers is an error
  that names the factor. It used to load, and `doe optimize` then
  recommended a coded value such as `A = -1.0000` for a factor whose
  settings are words. An `ordinal` factor may still have ordered labels.
- F29: a factor's `dtype` must be `""`, `"int"` or `"float"`, and its
  `role` `subplot` or `whole_plot`; anything else is an error with the
  nearest allowed value. `"dtype": "integer"` used to be taken as `float`
  without a word, giving a jobs count of 16.5.
- F31: when the config's factors are not those of the saved
  `design_matrix.json` (a factor renamed after `doe generate`), every
  command stops with one `Error:` line naming both lists. `sensitivity`,
  `optimize`, `report`, `next-batch` and `predict` ended in a `KeyError`
  traceback, and `analyze` mixed the old and new names in its tables.
- F32: `doe calibrate` checks its `--params`: a name the simulator does not
  take or a parameter it needs and is not given, a name given twice, a bound
  that is not a finite number and a start value outside its bounds are each
  an `Error:` line, and a fit with no finite residuals is a failure. Wrong
  names ended in a traceback, and NaN bounds reported NaN with status 0.
- F33: config warnings (unknown key, missing `test_script`, a name in both
  `factors` and `fixed_factors`, a numeric list-form factor) go to stderr,
  so `doe export-data > data.csv` and `doe export-worksheet` print clean CSV.
- F35: `doe power --alpha` must be between 0 and 1; 1.5 printed `nan` and
  `inf`, and 0 a power of 0, both with status 0.
- F36: `doe power` with some result files missing names the missing runs
  and suggests `--partial`, instead of saying no results are available.
- F37: `doe serve --port` outside 0-65535 is an `Error:` line, not an
  `OverflowError` traceback.
- F39: `doe generate --replicate-center` below 0 is an error, as
  `settings.replicate_center` is; `doe init` given both `--template` and
  `--factors` is an error instead of dropping the template.
- `doe report` takes `--no-rsm` and `--cv-folds`, which the report
  `doe analyze` writes already followed.
- F54: the README's Quick Start runs the `--parallel` runner with
  `python3`; `bash` failed on its Python code.
- F56: use case 01's README gives the % contributions `doe analyze` prints
  for its shipped results (yield temperature ~50%, purity catalyst ~56%,
  cost temperature ~51%); it said purity's pressure (~47%) "followed" the
  key driver at ~44%, and that cost's factors were equal.
- F58: the README no longer says the `taguchi` operation gives S/N ratios,
  and use case 302's README no longer says doe does an S/N analysis: doe
  analyses a Taguchi array with main effects and ANOVA.
- F60: `docs/doe_fundamentals.md` says the Pareto threshold can be changed
  only from Python (`doe.analysis.analyze(pareto_threshold=...)`).
- F61: `docs/user_guide.md` describes what `doe suggest` prints, and says
  its settings sketch is not complete JSON.
- F62: the README's link to a `ROADMAP.md` that never existed is gone, and
  the README and `docs/index.md` say each use case ships a simulator, not
  simulated results (only use case 01 does).

## [0.8.18] — 2026-12-15

The optimisation, response-surface and adaptive findings of the
adversarial review (shared_tools ticket DOE-034).

### Fixed

- F17: `doe augment` on a mixture design writes blends whose components add
  to 100%: `center_points` adds the overall centroid, `star_points` the
  axial check blends (each component at (q + 1)/2q, the others at 1/2q)
  and centroid runs, and `d_optimal` chooses among the simplex-centroid
  points and the axial blends by the Scheffé model. `fold_over` is refused
  for a mixture. Every type used to write runs that added to 0, 150, 200 or
  300.
- F18: `doe next-batch` on a mixture design proposes blends on the simplex
  for every strategy (`refine`, `explore`, `balanced`, `model_guided` from
  the Scheffé model, `bayesian` over the proportions); `multi_objective` is
  refused for a mixture. Each strategy used to sample every component over
  its own range, proposing (0, 0, 0) and blends adding to 294.
- F19: `doe optimize --multi` searches no model grid when a response's
  squared terms are known only in total (a two-level design with centre
  points), and recommends the best observed run with a note, as the
  single-response optimum refuses one. It used to recommend an interior
  point placed by the arbitrary split of the curvature.
- F20: `--steepest` holds a two-level categorical factor (and one whose
  levels are not numbers) at its best level on every step, from step 0,
  adds its effect once and leaves it out of the step size. It used to step
  it as a coordinate, so the predictions grew by its coefficient times
  coded values up to 3.8.
- F21: the stationary point no longer inverts an eigenvalue that is zero to
  rounding: the point is solved over the well-defined axes only, so a
  rising ridge is located at the point of the ridge nearest the centre
  (x1 = 5.156 in the review's case), not 10^13 coded units away with a
  predicted value of -2·10^12.
- F22: each step of the `--steepest` path is predicted at the settings it
  prints (a whole-number factor's rounded value), so two steps with the
  same settings no longer show predictions 7.5 apart.
- F23: `doe optimize`'s `negligible curvature` and `Notable interactions`
  judge a term against 2.5% of the response's observed range, not against
  the fixed 0.1 and 0.3, so the verdicts no longer change with the
  response's units.
- F24: a ridge is a `stationary_ridge` when the stationary point along its
  flat axis lies in the design region, and a `rising_ridge` (or
  `falling_ridge`, for minima) when it lies outside, as Myers, Montgomery
  and Anderson-Cook define them. A flat-topped maximum at the centre was
  called a `rising_ridge`, and the minimum-type case `ridge`.
- F25: a Scheffé term the runs cannot estimate (a component no run
  contains) is reported as `not estimable` by `doe optimize`, `--multi`,
  `doe analyze` and the HTML report, which recommend no blend from it; its
  0 coefficient was printed as an estimate and the optimum put the
  component at 0. The fit's parameter count is now its rank, so three runs
  on one edge of a three-component simplex leave one residual degree of
  freedom instead of being called saturated.
- F30: a response's `weight` must be above 0 and its `bounds` low below
  high. A negative weight gave a desirability D above 1 and recommended
  the worst setting; reversed bounds gave D = 0 everywhere.
- `doe optimize` says when the quadratic model cannot be fitted, and guards
  only the fit: the curvature and interaction analysis after it used to
  share one `except Exception: pass`.
- `next-batch`'s `model_guided` strategy says when it falls back to
  `refine` (its fit failed) or tops the batch up from `explore`.

### Tests

- `tests/test_optimize_review.py` has a test for each fix above, failing on
  0.8.15. The test suite fails a test that leaves an `adaptive_state*.json`
  in the directory it runs in, as it does one that leaves `results/`.

## [0.8.17] — 2026-12-15

Statistics and analysis fixes from the adversarial review (shared_tools
ticket DOE-034).

### Fixed

- F0: in a split-plot design the main effects' Std Error and 95% CI come
  from the ANOVA's error strata: the whole-plot factor's from Whole-Plot
  Error on its df, every other factor's from Subplot Error. They used the
  pooled within-level SD, which made the whole-plot CI far too narrow
  (significant where the F test was not) and the subplot CIs too wide.
- F1: the ordinal linear and quadratic trend F tests of a split-plot's
  whole-plot factor use Whole-Plot Error, as its ANOVA row does, not
  Subplot Error (which called trends in pure noise significant).
- F2, F53: text levels of an ordinal or categorical factor go in the order
  the config lists them, not alphabetically, in the main effects (a
  two-level effect is the second level's mean minus the first's, so
  `["low", "high"]` gives mean(high) - mean(low)), the interactions, the
  ordinal trends (low < medium < high), the summary statistics and the
  main-effects plot. Number levels stay in numeric order.
- F3: achieved power counts the runs analysed, not the design's: with
  `--partial` (or a response missing in some runs) it no longer reports
  near-certain power for a level with two observations.
- F4: cross-validation counts the model's parameters as the rank of its
  design matrix, so a two-level 2^4 factorial's quadratic model (whose
  squares are columns of ones) is cross-validated instead of skipped.
- F5: a residual sum of squares below 1e-20 of the total is an exact fit's
  rounding, not error: the ANOVA's Error (pooled, pure error and both
  split-plot errors) is 0 with no F tests, and Model Adequacy reports no
  Durbin-Watson, drift, normality or influence findings on it.
- F6: power is 1 and the minimum detectable effect proportional to sigma
  for a tiny but positive sigma, where scipy's non-central F gave NaN and
  the MDE came out infinite.
- F7, F59: `doe analyze --csv` also writes the ANOVA table
  (`anova_<response>.csv`), the interaction effects, the ordinal trends
  and Lenth's method, as the docs say it exports every analysis table.
- F52: `doe compare` and `doe trend` pair replicated settings replicate by
  replicate (in run-id order) instead of keeping only the last run at
  each setting, so the means, the paired t test, Cohen's d and the drift
  use every run.
- F57: the `Predicted optimum ... at observed points` of `doe optimize`
  (and `fit_rsm`'s predicted value) is the block-averaged prediction, as
  every other prediction is, so it no longer differs from the surface
  optimum's value at the same settings by one block shift.

## [0.8.16] — 2026-12-14

Runner, record, status, next-batch, simulate, export-data and archive
faults from the adversarial review (shared_tools ticket DOE-034).

### Fixed

- `next-batch` after a `--session` run read the session's design matrix but
  wrote the base one, so the next phase handed out the same run IDs again
  and existing results were matched to settings they were not measured at.
  It now plans from both matrices (refusing a run ID they disagree on),
  saves the merged matrix in both, and without `--session` its runner
  writes into the directory it read (F26, F40).
- The bash and Slurm runners put config values into the script unquoted: a
  level, fixed-factor value, `out_directory`, test-script path or session
  prefix holding `$(...)`, a backtick or a quote ran a command, was
  changed, or broke the script, and a newline in `metadata.name` ended the
  comment line. Every value is now shell-quoted, and comment and
  `#SBATCH` lines are kept on one line. The Python runners write the test
  script and output paths as Python literals, so a `"` in the project path
  no longer breaks them (F27, F41).
- `arg_style` `env`: a factor name with a `-` or `.` was exported as
  `export BATCH-SIZE=...`, which bash refuses, so the factor never reached
  the test script while the run still counted as done. Every runner now
  exports the name with each non-alphanumeric character turned into `_`
  (`BATCH_SIZE`), `parse_factors` and the `sh` scaffold read that name
  (falling back to the old one), and two names that give the same variable
  (`a-b` and `a_b`) are an error (F34, F43).
- `parse_factors` (and so every scaffolded `test.py`) refused a
  double-dash value starting with `-`, such as `-O2` (F44).
- A run whose test script failed after writing part of `run_N.json` counted
  as complete: the next runner invocation skipped it and `doe status` said
  100%. Every runner now moves such a file to `run_N.json.failed`; `status`
  counts an unreadable result file as pending and says so; `emit` writes its
  file whole, through a temporary file renamed into place (F42).
- The README quickstart ran a `--parallel` runner with `bash`. A Python
  runner (`--format py`, `--parallel`) is now written to
  `run_experiments.py` (`run_next_batch.py`) by default, and the README
  runs it with `python3` (F45).
- `doe record` on a run whose result file is corrupt said the config file
  was invalid JSON. It now names the result file and offers to overwrite it
  (F46).
- `doe simulate` exited 0 when the function raised for some runs; it now
  exits 1 naming them, after writing the others (F47).
- `record`, `simulate` and `emit` accepted NaN and infinite responses and
  wrote them as non-standard JSON, and `analyze` then printed all-`nan`
  tables. `record` asks again, `simulate` and `emit` refuse them, and a
  result file holding one is an error naming the file (F48).
- `export-data` left a cell blank without a word when a result file lacked
  the response; it now names those runs on stderr, as `analyze` does (F49).
- The Python runners stopped with a traceback when the test script was
  missing or not executable; they now count the run as failed and go on,
  as the bash runner does (F50).
- `doe archive` stored two `--extra` files with the same name under one
  path, so extracting kept only the last; the second is now
  `extras/2/<name>` (F51).
- The missing-results advice told the user to run `doe generate` without
  the design's `--seed`, which rebuilds the runs in another order; it now
  gives the seed, or says to use the existing runner when the design has
  none.

## [0.8.15] — 2026-12-14

Mutation testing of the statistical core (shared_tools ticket DOE-032).

### Added

- `mutmut` is a development dependency (Python 3.10 and later), set up in
  `pyproject.toml` to mutate the statistical core: `analysis.py`, `rsm.py`,
  `power.py`, `aliasing.py`, `design.py`, `optimize.py`, `adaptive.py` and
  `mixture.py`. It is not run in CI; `docs/validation.md` gives the
  per-module command, the mutation scores before and after this release
  and why the survivors are left; `docs/mutation-survivors.txt` lists them.
- Tests (`tests/test_mutation_*.py`) that pin hand-worked values where the
  suite only ran the code: the desirability of `doe optimize --multi`
  (plain and mixture), the printed curvature, interaction and importance
  analysis of `doe optimize`, the Scheffé fit's R², standard errors and
  p-values, the lack-of-fit tests, power and minimum detectable effect at
  one error degree of freedom, the alias notes of every resolution and
  Plackett-Burman size, and the adaptive planner's stopping rules,
  replicate noise, named state and constraint replacements; and, for the
  design generators, the D, A and G efficiencies, the definitive screening
  design's orthogonality, the Taguchi arrays, the mixture points, the
  sweeps, the fold-over and the D-optimal exchange; for the response
  surface, its optimisers, held levels and steepest-ascent path; and the
  split-plot ANOVA's two error strata.

### Fixed

Faults the surviving mutants pointed to:

- `doe info`'s A-efficiency (`evaluate_design`) is a percentage like D and G,
  `100 p / (n trace((X'X)^-1))`: 100% for an orthogonal two-level design.
  It was `p / trace((X'X)^-1)`, a number that grew with the run count (8.0
  for a 2^3 factorial whose D and G read 100%).
- `taguchi` puts each factor in a column of the orthogonal array that has
  enough levels. It judged an array by its largest level, so in a mixed
  array (L18 is 6^1 3^6) a factor with 4 to 6 levels could land in a
  3-level column and never reach its other levels. A design no array
  fits stops with a message that names pyDOE3's arrays.
- `doe augment --type fold_over` mirrors a centre run onto itself and any
  other setting about the middle of the range; it turned every setting
  that was not the low level into the low level, so a centre run became a
  corner.
- A Latin hypercube of one sample (`lhs_samples: 1`) is generated without
  the maximin criterion, which needs two points; it failed with a numpy
  error.

## [0.8.14] — 2026-12-14

Every shipped template run end to end, and the configuration and command
line fuzzed (shared_tools ticket DOE-033). Each traceback, hang and wrong
exit status found is fixed.

### Added

- `tests/end_to_end.py` takes every template in `doe/use_cases` through
  `init`, `info`, `generate` in each runner format (bash, Python,
  `--parallel`, Slurm; each syntax-checked), results from the bash, Python
  or parallel runner or `doe simulate` in rotation, then `status`,
  `analyze`, `optimize` (and `--steepest`, `--multi`), `report`, `power`,
  `export-data`, `export-worksheet` and `archive`, and fails on a traceback
  or a wrong exit status. The test suite runs one template per design; a
  new `end-to-end` CI job runs all 220.
- `tests/test_fuzz.py` mutates the config (wrong types, missing keys, empty
  factors, huge level counts, unicode and duplicate names, odd constraints)
  and gives every option of every command bad values: each command must
  exit 0, 1 with an `Error:` line, or 2 with its usage, never a traceback.

### Fixed

- A config value of the wrong JSON type (`"settings": []`, a level of
  `null`, `"block_count": 2.5`, a constraint that is a number) is an error
  naming the key, not a `TypeError` or `AttributeError` traceback.
- A design of more than 100,000 runs (64 two-level factors, a factor with
  100,000 levels, `replicate_center` of a million, `next-batch
  --batch-size` or `augment --center` in the billions) is refused before it
  is built; it used to run until memory ran out. A `d_optimal` search that
  would take more than about half a minute is refused too.
- `doe suggest` and `doe init --factors` take 1 to 1000 factors and
  responses; `--factors 99999999999` ran out of memory.
- A Plackett-Burman design of 24-27, 32-35, 40 and other factor counts
  pyDOE3's `pbdesign` rejects is built from the next array it has, instead
  of failing an assertion.
- A Taguchi design with no orthogonal array big enough is an error naming
  the largest arrays; the fallback called pyDOE3 wrongly (a `TypeError`).
- `doe analyze --no-plots` writes `report.html` into a processed directory
  that does not exist yet; it exited 1.
- A simulator `--func` that does not import, names nothing, or is not a
  function is an `Error:` line, not a traceback.
- Every `OSError` (a `--config` that is a directory, say) is an `Error:`
  line and exit 1; only "No such file or directory" was.
- The missing-results guidance of `analyze`, `optimize` and `report`, and
  `doe` with no command, start with an `Error:` line.
- `doe sensitivity --n-samples` takes at most 100,000; 99999999999 asked
  numpy for 4 TiB. A `MemoryError` anywhere is an `Error:` line.

## [0.8.13] — 2026-12-14

Seeded cross-validation folds, and no R²<sub>cv</sub> from a fold that cannot
fit the model (shared_tools ticket DOE-039).

### Fixed

- `doe analyze` and `doe report` draw the cross-validation folds with the
  seed the design was generated with (`doe generate --seed`), else seed 0.
  They were drawn unseeded, so RMSE<sub>cv</sub>, MAE<sub>cv</sub> and
  R²<sub>cv</sub> changed from run to run on the same results. The seed is
  printed with the figures, shown in the HTML report and written to the
  cross-validation CSV.
- A fold whose training runs cannot identify the model is detected (its
  rows of the design matrix have a lower rank than all the runs'). On the
  3-factor central composite about one seed in ten put the runs a squared
  term needs into one fold, and that fold's fit predicted nonsense
  (R²<sub>cv</sub> -0.30 and -3.31 in CI). Such a split, or one whose
  training runs are too few for the model's parameters, is replaced by
  leave-one-out, with a note; when leaving out a single run already loses
  the model, no figures are reported and the note names the run.

## [0.8.12] — 2026-12-14

Definitive screening designs built from conference matrices (shared_tools
ticket DOE-038).

### Fixed

- A definitive screening design is built from a real conference matrix:
  the runs C, -C and one centre run (Jones and Nachtsheim 2011; Xiao, Lin
  and Bai 2012). Before, the signs were drawn at random and the diagonal
  was +1, not 0: each factor sat at its middle level only in the centre
  run, and the main effects were correlated (in the 5-factor design two
  of them completely, correlation -1, and two others -0.6). Now, for every
  number of factors,
  each main effect is orthogonal to every other, to every squared term and
  to every two-factor interaction.
- The run count is the textbook one: 2m + 1 for an even number of factors
  m and 2m + 3 for an odd m (the conference matrix of order m + 1 with its
  last column dropped). It was the other way round: 2m + 1 for odd m and
  2m + 3 (two extra centre runs) for even m. So 3 factors take 9 runs
  (were 7), 4 take 9 (were 11), 5 take 13 (were 11), 6 take 13 (were 15).
  `doe suggest` and `doe init` report the new counts, which equal the runs
  `doe generate` makes. Where no conference matrix of the order is built
  (22, 34, 36, 46, ...), the next order is used: 21 and 22 factors take 49
  runs.
- The matrices come from Paley's construction over GF(q), q an odd prime
  or prime power (orders 4, 6, 8, 10, 12, 14, 18, 20, 24, 26, 28, 30, ...),
  and from doubling an antisymmetric one (16, 40, ...), in the new module
  `doe/conference.py`.
- Shipped templates whose design changes (`doe generate --seed 42`, all
  220 compared): 301_laser_cutting_parameters (5 factors), 13 runs instead
  of 11; its README says so. No other template uses definitive screening.

### Tests

- For 3 to 50 factors: main effects orthogonal to each other and to every
  squared and two-factor-interaction column, the run count, and three zeros
  per factor. Every conference matrix built for orders 4 to 100 is checked.
- Against daewr's `DefScreen` (Jones and Nachtsheim's published designs,
  `tests/reference/daewr_dsd.json`, written by `tests/reference/r/dsd.R`):
  for 4, 6, 8 and 10 factors doehelper's design is theirs up to
  relabelling factors, switching signs and reordering runs; their designs
  for 5, 7, 9, 11 and 12 factors are not orthogonal, doehelper's are.
  `docs/validation.md` has the row and the regeneration command.

## [0.8.11] — 2026-12-14

Differential and property-based tests of doehelper against statsmodels,
numpy and scipy (shared_tools ticket DOE-031), and the two faults they found.

### Fixed

- The adjusted R² of the response surface, and Model Adequacy's parameter
  count (its leverage threshold, Cook's distances and their cutoff), count
  the parameters the runs estimate, the rank of the model, as statsmodels
  does, not its columns. A two-level design with centre points estimates
  its squared terms as one curvature term (a 2^3 with centre points has 8
  parameters, not 10), and aliased interactions (AB = CD in a Resolution IV
  fraction) count once; before, such a fit could report its adjusted R²
  as plain R², or no Model Adequacy at all.
- Every row of the split-plot ANOVA is a sequential sum of squares: the
  blocks, the whole-plot factor, Whole-Plot Error, then the subplot terms
  after the whole plots. With a run missing (`--partial`, `--filter-runs`)
  the level means are no longer orthogonal to the whole plots or the
  blocks: the rows used to overstate the subplot terms, stop adding up to
  the total, and leave Subplot Error clamped at zero. Complete designs
  give the same table as before.

### Tests

- hypothesis generates designs (full and fractional factorials, central
  composite, Box-Behnken, D-optimal, mixtures, split plots, with blocks,
  centre points, replicated and missing runs) and responses. The ANOVA
  (every row, aliased terms, residual, lack of fit and pure error, F and p),
  the response-surface fit (fitted values, residuals, R², adjusted R²,
  leverages, PRESS), the Scheffé fit, the split-plot ANOVA, `analyze`'s
  report and the power and minimum detectable effect are checked against
  statsmodels (`OLS`, `anova_lm`, `FTestAnovaPower`), numpy's `lstsq` and
  scipy's noncentral F. Properties: sums of squares add to the total, coded
  values round-trip, a fractional factorial reaches its resolution in the
  fewest runs, a seeded run order repeats, every run is within the
  factors' ranges and the constraints.
- hypothesis and statsmodels are test-only dependencies (the `dev` extra).
  The `doe` profile in `tests/conftest.py` is derandomised with 100
  examples per test (about ten seconds); `HYPOTHESIS_PROFILE=thorough`
  runs a random search of 1000.

## [0.8.10] — 2026-12-14

Minimum-aberration fractional factorials (shared_tools ticket DOE-037).

### Changed

- A fractional factorial is the minimum-aberration design for its run
  size, from FrF2's catalogue (Chen, Sun and Wu 1993 to 32 runs; Block and
  Mee 2005 and Xu 2009 beyond), shipped as `doe/data/ma_catalogue.json`:
  the highest resolution the runs allow and, at that resolution, the
  fewest shortest defining words. Compared request by request (3 to 30
  factors with no resolution and at Resolution III, IV and V; 3 to 18 at
  VI and VII; 144 requests), no run count goes up and no word-length
  pattern gets worse; 56 improve. Among them: 9 and 10 factors at
  Resolution IV in 32 runs have 6 and 10 words of length four instead of
  10 and 16 (fewer 2FI pairs aliased); 17 to 26 factors at Resolution IV in 64 runs, most of
  17 to 24 factors in 32 runs with no resolution asked, and most of 12 to
  29 factors at Resolution V have fewer short words; 7 and 8 factors asked
  at Resolution VI are Resolution VII, 9 at Resolution V is Resolution VI;
  and 30 factors at Resolution V take 1024 runs instead of 2048. Where the
  catalogue has no design (more than 80 factors in 256 runs, for example)
  the earlier search and constructions are used, as before.
- The fraction is also quicker to build: a catalogue lookup replaces the
  generator search wherever the catalogue has the design.
- Shipped templates whose design changes (`doe generate --seed 42`): the
  25 fractional-factorial templates, all 5 factors in 8 runs, now use
  Montgomery's generators D = AB, E = AC instead of D = ABC, E = AB. Both
  are Resolution III with the same word-length pattern (two words of
  length three, one of length four), so the runs differ but not the
  design's quality: 03_ml_hyperparameter_screening,
  09_parallel_io_tuning, 33_api_rate_limiter, 40_etl_batch_size_tuning,
  44_data_replication_lag, 51_bgp_route_convergence,
  56_wifi_channel_power, 61_zero_trust_policy_eval,
  65_audit_log_pipeline, 67_smart_sensor_sampling,
  74_zigbee_network_formation, 80_docker_build_layer_caching,
  96_fermented_hot_sauce, 114_meal_timing, 126_windshield_defog,
  144_soap_making, 164_headphone_eq, 173_horse_feed_ration,
  184_wool_felting, 205_sandpaper_progression, 226_deodorant_efficacy,
  246_kefir_grains, 278_motor_speed_control, 297_hoof_trimming and
  308_pcb_solder_reflow. No other template changes.

### Added

- `tests/reference/frf2_catalogue.json` and
  `tests/reference/r/ma_catalogue.R`: FrF2's word-length patterns for 4
  to 32 factors up to 128 runs, and the fractions checked against them at
  Resolution III to VII. `docs/validation.md`'s note on minimum
  aberration says what is now matched.

## [0.8.9] — 2026-12-14

doehelper's statistics validated against textbook, NIST and R results
(shared_tools ticket DOE-030).

### Added

- `tests/reference/`: a suite that runs published data sets through
  doehelper and compares the results with the values printed in
  Montgomery's *Design and Analysis of Experiments* (Examples 3.1, 6.1, 6.2,
  8.1, 11.2, 11.5 and Section 14.4), Box, Hunter and Hunter's pilot-plant
  example, Myers, Montgomery and Anderson-Cook's ChemReact data, NIST's
  certified ANOVA results (SiRstv, SmLs01, SmLs04, SmLs07, AtmWtAg) and
  values computed by R (rsm, pwr, FrF2, DoE.base), which are stored in the
  repository so CI does not need R. Effects, ANOVA, lack of fit, Lenth's
  method, response surfaces and their stationary points, Scheffé mixture
  fits, split-plot ANOVA, power, fraction choice and alias structure are
  covered, and one example goes through `doe generate` and `doe analyze`.
- `docs/validation.md`: what is validated against what, and each
  convention in which doehelper's output differs from a book's (the
  Hessian's eigenvalues are twice the canonical form's; three-factor
  interactions are Lack of Fit; the 9- and 10-factor Resolution IV
  fractions are not minimum aberration).

### Fixed

- The split-plot ANOVA of a design with `block_count` above 1 has a
  `Block` row in the whole-plot stratum, and Whole-Plot Error no longer
  includes the differences between blocks. The whole-plot factor's F test
  (and its achieved power) now has the textbook error term and df: on
  Montgomery's tensile-strength data the pulp test goes from F = 3.38,
  p = 0.10 to the book's F = 7.08, p = 0.049.
- The ANOVA's sums of squares are computed from the responses' deviations
  from their mean, so data with a large common offset keep their digits
  (NIST SmLs07: 4 correct digits instead of 3). Ordinary data are
  unchanged.

## [0.8.8] — 2026-12-14

The statistical faults found while updating the book to 0.8.6 (shared_tools
ticket DOE-029, part B).

### Fixed

- `doe optimize`'s `Predicted optimum` at the observed points honours the
  config's `constraints`: it is the best observed run that satisfies every
  one (`at observed points within the constraints`), or says that none
  does. The HTML report's optimisation section does the same.
- A two-level design with centre points has one degree of freedom for
  curvature, not one per factor. The response surface now fits only the
  curvature the runs estimate: the squared terms are shown as one term,
  `A^2+B^2+C^2` (the sum of their coefficients: the corners' mean less the
  centre's), `doe optimize` reads its sign as the centre being above or
  below the corners and reports no surface optimum, and `doe analyze`'s
  stationary point is `not determined`, each with the reason. The same holds
  when a whole-number factor's centre is rounded off its middle. Without
  centre points no squared term is estimated, and the squares are left out
  of the listing. The adjusted R² counts the terms actually estimated.
- A categorical factor, two-level ones included, is left out of the
  stationary point (it is located with the factor averaged over its levels,
  and a note says so) instead of being given a coded value.
- The ordinal-trend contrasts are orthogonal polynomials of the actual
  level values, spacing and run counts, so the linear and quadratic sums of
  squares are separate parts of the factor's and `R² (L+Q)` is at most 1.
  The linear coefficient is per unit of the factor.
- `diagnostics_<response>.png` is drawn from the model Model Adequacy
  reports (quadratic where the design supports it), and its title names it.
- `doe sensitivity` falls back to a linear surrogate when there are too few
  runs for the quadratic one; before, it skipped the response.
- `--resolution 6` (and higher) builds the smallest fraction: Resolution VI
  holds 11 or 12 factors in 256 runs (it built 1024 for 11) and 13 to 18 in
  512 (16384 for 15).

## [0.8.7] — 2026-12-14

The command and output faults found while updating the doehelper book to
0.8.6 (shared_tools ticket DOE-029, part A: items 1, 2, 4 and 9 to 14).

### Fixed

- `doe optimize --steepest` on a mixture design is a refusal: it prints
  `Error: steepest ascent is not defined for a mixture design ...` on stderr
  and exits 1, as every other refusal does.
- `doe power` says where sigma came from: `Sigma (given by --sigma)` or
  `Sigma (estimated from pure error, 7 df)`, not `Sigma (sqrt residual MS)`,
  and labels `df_error` as the error df of the design's main-effects F
  tests, which the power is for.
- Power (`doe power` and analyze's achieved power) counts the levels the
  design runs, not the config's list: a Box-Behnken or central composite
  factor given two levels shows its three or five, the main-effects error
  df counts one per level beyond the first, and the runs per level are the
  least-run level's, so the power stays a guaranteed figure for an
  unbalanced design. Centre runs (every numeric factor at the midpoint of
  its range, where that midpoint is not one of its levels) are not counted
  as a level: a 2^3 with three centre runs has two levels per factor with
  four runs each, and a Box-Behnken factor keeps its middle level from its
  edge runs.
- `doe augment` without `--seed` uses the seed the saved design was
  generated with, so a seeded experiment's new block has the same run order
  on every call. A design generated without a seed still gets a fresh order.
- `main_effects_<R>.csv` leaves `ci_low`/`ci_high` blank when `std_error` is
  blank (a factor of three or more levels), instead of writing 0.0.
- Every row of `achieved_power_<R>.csv` has the header's six fields.
- The missing-results message counts the result files: with some missing
  it says which (`Results missing ... for 2 of 22 runs (run IDs: ...)`)
  instead of "No results found", and with none it says none are completed.
  Its commands name the config file used and the command run (`doe optimize
  ... --partial`), not `config.json` and `doe analyze`. A file not found
  that is not a result file is reported as an ordinary error.
- The warning that `design_matrix.json` is missing tells the user to pass
  `--seed` only on a command that takes one; analyze, optimize, report and
  the others say to re-run `doe generate` instead.
- `doe archive --config FILE --strict` loads and checks the config before
  archiving (an unknown key is an error); `--strict` without `--config` is
  an error. It was accepted and did nothing.

## [0.8.6] — 2026-12-14

Seven gaps found while merging DOE-010 to DOE-027 (shared_tools ticket
DOE-028).

### Fixed

- `doe optimize` reads the design from, and names in its "No results found"
  message, the directory it searches (`--results-dir`, or the latest
  session), not the config's `out_directory`.
- `doe optimize` honours the config's `constraints` on a mixture design, as
  the docs say. When the simplex optimum breaks one it says so, names the
  constraint and the unconstrained settings, and reports the best point of
  the simplex lattice that satisfies every constraint under `Mixture optimum
  within the constraints` (or says there is none). `--multi` on a mixture
  recommends only feasible lattice points and notes when an infeasible one
  had a higher desirability.
- A constrained surface optimum with indicator-coded (categorical) factors
  keeps the note "at the best of the N combinations of the levels of ...".
- The lack-of-fit test counts the rank of the model matrix, not its
  coefficients, so a rank-deficient fit gets the right lack-of-fit degrees
  of freedom.
- Cross-validation predicts each held-out run with the training fit's block
  term, so a blocked design's predictions carry their block's shift.
- The exact resolution search (`shortest_word_length`) finds the defining
  words by Gaussian elimination over GF(2): a full factorial, which has
  none, is answered at once instead of by trying every set of its columns,
  and a regular fraction's 2^p words are listed directly.

### Tests

- `test_serve_basic_server` serves one real request on a free port and
  closes the server, instead of leaving one running on a fixed port.
- The CLI tests run in their own temporary directory, so none writes
  `./results/design_matrix.json` into the repository; `tests/conftest.py`
  fails any test that does.

## [0.8.5] — 2026-12-14

The API and configuration docs match the code (shared_tools ticket DOE-025).

### Fixed

- `docs/api.md`: every example runs. `analyze` and `generate_report` take
  the design matrix first (`analyze(matrix, cfg, results_dir=...)`); the
  response-surface example reads its values from the result files instead
  of a dict with `...` in it; the R² comes from `model_adequacy`, not the
  ANOVA table; the deprecation example no longer uses an undefined
  `@deprecated`. The examples run as one script from the page's own
  `config.json`, and `tests/test_api_docs.py` runs them in CI.
- `docs/api.md`: `doe.report` and `doe.runner` are in the list of stable
  modules (the page showed `generate_report` as core, and every scaffolded
  Python test script imports `doe.runner`); `RSMModel` is in `doe.rsm`; the
  nonexistent `doe._internal` is gone.
- `docs/config.md`: `out_directory` and `processed_directory` default to
  `""`, which means `results` and the results directory; the adaptive
  `response_name` is used by every strategy but `multi_objective`, not by
  `refine` and `explore` only. README: `processed_directory` holds the plots
  and `report.html`, not CSVs.
- README and `docs/index.md`: 220 use cases, as `doe init --list` says, not
  221. `doe init --template NAME --output-dir D` writes `D/NAME/` (README,
  `docs/commands.md`, `--help`).
- `docs/doe_fundamentals.md`: `analyze` has no `--seed`; it maps results to
  runs through the `design_matrix.json` that `generate` saves. The %
  Contribution is |effect| over the sum of every |effect|, not a share of
  variance (also in `doe/sensitivity.py`'s docstring).
- `doe scaffold-config`'s `_strategy_options` hint lists every strategy,
  `model_guided`, `bayesian` and `multi_objective` included.
- Use case READMEs: in the 23 resolution-III fractional factorials, the
  "Why Fractional Factorial?" list no longer says only higher-order
  interactions need be negligible: two-factor ones must be too
  (`184_wool_felting`'s scenario said three-way and higher). `22` and `24`
  no longer tell you to run the nonexistent `doe run`.
- Brought up to date with 0.8.4 at merge: `docs/api.md` shows
  `load_config(..., strict_keys=True)`, the `achieved_power` fields
  `analyze` fills in, and `generate_report`'s keywords and return value,
  and `tests/test_api_docs.py` runs them; `docs/config.md` documents the
  legacy `static_settings` key and the `adaptive` defaults (`refine`,
  `batch_size` 4), and the README's settings table points to it for the
  keys it leaves out; the scenario lines of `173`, `205` and `246` and
  `03`'s "Why Fractional Factorial?" list say two-factor interactions
  must be negligible too, as every main effect of their resolution-III
  designs is aliased with one.

## [0.8.4] — 2026-12-14

Leftovers found while checking the documentation (shared_tools ticket
DOE-027).

### Fixed

- `settings.min_resolution` (and `doe generate --resolution`) of 6 or more
  always fell back to the full factorial, because a design's resolution was
  never counted above V. It is now the length of the shortest defining
  word: six factors at Resolution VI take the 32-run half fraction
  (I = ABCDEF) instead of 64 runs, seven at Resolution VII take 64 instead
  of 128. The alias-structure note in `doe analyze` and `report.html` names
  the exact resolution ("Resolution VI: ...").
- The alias-structure heading wrote a resolution as that many I's
  ("Resolution IIII", "Resolution IIIII"); it is now in Roman numerals
  ("Resolution IV", "Resolution V"), on the console and in `report.html`.
- `doe analyze --results-dir DIR` wrote `report.html` to
  `processed_directory` or `out_directory`, away from the results it read;
  it now writes it into `DIR`. Without `--results-dir` nothing changes.
- `doe optimize --multi` with more than three factors drew its random search
  grid from NumPy's unseeded global generator, so the same data could give
  a different recommendation each run. The grid is now drawn from a seeded
  generator.
- Coverage could change from run to run: several tests built their design
  without a seed, so the run order, and with it which runs a test dropped
  and the rounding noise of exact fits, changed every time. Those tests are
  now seeded.
- README: the project tree listed a `website/` directory that does not
  exist, a top-level `templates/` (it is `doe/templates/`) and a
  `publish.yml` workflow (it is `release.yml`). It now matches the
  repository.
- `augment_design`'s comment said a D-optimal augmentation adds 4 runs by
  default; it adds `max(4, k + 1)` for k factors, as the code does.
- A test passed five factor names to a seven-factor generator search.

## [0.8.3] — 2026-12-14

Fractional factorials use the fewest runs the requested resolution allows,
and Plackett-Burman alias notes say when the aliasing is full (shared_tools
ticket DOE-026).

### Fixed

- `fractional_factorial` with `min_resolution` (`--resolution`) missed small
  designs: its generator search tried only the first 200 combinations of
  interactions, so 11 factors at Resolution IV took 512 runs where 32 do, and
  15 factors took 8192 runs and about 6 s. When that search falls short, the
  textbook constructions now supply the generators: the foldover
  construction (odd-length interactions) puts up to 2^(k-1) factors in 2^k
  runs at Resolution IV, and a Resolution-V set reaches the known maxima of
  5, 6, 8, 11, 17 and 23 factors in 16 to 512 runs. Resolution IV now takes
  32 runs for 9-16 factors (was 128 to 16384); Resolution V takes 128 runs
  for 10-11 factors (was 256-512) and 256 for 12 (was 1024). Designs the search
  already got right are unchanged, which covers every shipped template; 16
  factors without a minimum resolution move from a Resolution-III to a
  Resolution-IV design in the same 32 runs.
- The alias map stored with a fractional factorial is computed with bit
  patterns instead of pyDOE3's column products: the same map, but a
  15-factor design now builds in about 0.05 s instead of 5 s.
- The Plackett-Burman alias note always said main effects are "partially
  correlated" with two-factor interactions. The 8- and 16-run designs are
  regular fractions, where they are fully aliased; the note now says so,
  says "partially correlated" for 12 and 20 runs, both for 24 runs, and
  "clear" for the 4-run design with two factors.
- `doe suggest` and `doe init` build their fractional factorials through the
  same search, so they now find these smaller designs too: 11 factors with
  `--budget 40` get a 32-run Resolution-IV fractional factorial instead of a
  Plackett-Burman design.

## [0.8.2] — 2026-12-14

`doe suggest` and `doe init` report the designs they build (shared_tools
ticket DOE-021).

### Fixed

- `doe suggest` estimated run counts with its own formulas, which did not
  match the design code. Box-Behnken on 3 factors was "13 runs" with
  `replicate_center: 3`, where `doe generate` built 15 + 3 = 18; the central
  composite was 2^k + 2k + 5 where the face-centred design holds
  2^k + 2k + 8 (22 for 3 factors); definitive screening was 2k + 1 also for
  an even k (2k + 3); the Latin hypercube seed was not written to
  `lhs_samples`, so the config built 10 runs whatever the estimate said; the
  3-level full factorial was "3^k runs" but `doe init` wrote two levels per
  factor. Each candidate is now built with the design code on placeholder
  factors and counted, so the run count shown is the run count
  `doe generate` produces. Box-Behnken and the central composite no longer
  ask for `replicate_center` on top of the centre points they already hold,
  the Latin hypercube suggestion carries `lhs_samples`, and `doe init`
  writes three levels per continuous factor for the 3-level full factorial.
- The budget was not checked: `--factors 7 --budget 4` said "supports 8
  runs". A design that needs more runs than the budget is now reported as
  over budget.
- `doe suggest --categorical` larger than `--factors` (or negative) was
  accepted; it is now refused, as `doe init` already did.
- The resolution text came from the run count, not the design: a 2^(4-1)
  design (resolution IV) and the full 2^3 factorial were both "Resolution
  III will mix main effects with 2FIs". It now comes from the built
  design's alias structure, and a design that is the full factorial gets
  none. Screening suggests the smallest Resolution-IV fractional factorial
  the budget affords, otherwise Plackett-Burman (so 7 factors in 8 runs is
  now Plackett-Burman).
- `doe init --template` printed the suggester's reasoning for its own pick
  under the heading "'<configured design>' rationale (as configured)". It
  now describes the configured design (its run count and, for a screening
  design, its alias structure) and prints the suggester's reasoning under
  the name of the design it is about.
- With a response-surface goal and categorical factors, `doe init` wrote
  the categorical factors into a Box-Behnken or central composite, which
  cannot decode them; they are now held in `fixed_factors`, as the
  rationale already advised.
- Template READMEs that disagreed with their designs: `parallel_io_tuning`
  said 16 runs at resolution V for a design of 8 runs at resolution III;
  `ml_hyperparameter_screening` showed 16 runs for 8; the Plackett-Burman
  templates said "N+1 runs" and "12 runs" for 8; five fractional factorial
  templates said "half the runs" for a quarter; the definitive screening
  template's "2k+1 runs" now notes 2k+3 for an even k.

## [0.8.1] — 2026-12-14

Split-plot designs are randomised at both levels and analysed with every
two-factor interaction (shared_tools ticket DOE-022).

### Fixed

- `doe generate` with `operation: split_plot` never shuffled the whole
  plots: every seed ran all the whole plots of the first level of the
  hard-to-change factor (all `ext4` plots), then all of the next (`xfs`).
  The order of the whole plots is now shuffled with the seed, as well as
  the order of the runs inside each whole plot; the runs of one whole plot
  still stay together, and with more than one block the shuffling happens
  inside each block.
- With `block_count` above 1, every block reused whole-plot ids 1..k, so
  the analysis merged whole plots from different blocks into one and gave
  Whole-Plot Error too few degrees of freedom. Ids are now unique across
  blocks (block 2 of a 4-plot design has plots 5 to 8), and the analysis
  keys a whole plot by its block and id, so a design written by 0.6.2 is
  analysed correctly too.
- The split-plot ANOVA had no rows for interactions between subplot
  factors, so their sums of squares and degrees of freedom went into
  Subplot Error and weakened every subplot test. On a two-oven design
  with subplot factors x and y and a true x*y effect (SS 64), Subplot
  Error was 68 on 8 df; it is now 4 on 7 df, with an `x*y` row. The table
  has a row for every two-factor interaction (whole-plot x subplot and
  subplot x subplot); interactions of three or more factors are pooled
  into Subplot Error.
- Achieved Power judged a split-plot design's whole-plot factor against
  Subplot Error, the error of the subplot factors, so with the subplot
  interactions now taken out of that error it looked even surer. It now
  uses Whole-Plot Error, as the factor's F test does: on a design with 3
  whole plots per oven level and plot-to-plot noise (Whole-Plot Error MS
  19.0 on 4 df, Subplot Error 0.15 on 13 df) the oven's power at 2σ is
  0.06, not 0.99. A note under the table (console and HTML) names that
  error's MS and df, and `achieved_power_<response>.csv` has a new
  `error_term` column. With no whole-plot replication the factor shows
  power 0 and an infinite MDE.

## [0.8.0] — 2026-12-14

Constraints apply to every command that proposes runs, and may name fixed
factors (shared_tools ticket DOE-019).

### Fixed

- `doe next-batch`, `doe augment` and `doe optimize` ignored `constraints`:
  only `doe generate` applied them. With block_kb, queue_depth and a fixed
  jobs = 15 under a 64 MiB in-flight cap, `next-batch --strategy explore`
  proposed block_kb 839 at queue_depth 51, about 640 MiB in flight.
  - `next-batch` drops a proposed run that breaks a constraint, says how many
    it dropped, and asks the strategy again (a larger draw each round, a new
    seed for `bayesian` and `multi_objective`) until the batch is full; if it
    cannot fill it, it says how many runs are missing. `refine` centres on
    the best feasible run measured and redraws an infeasible run; `explore`
    picks the farthest feasible candidate; `model_guided` proposes the
    surface's optimum within the constraints.
  - `augment --type d_optimal` chooses only feasible candidates; fold-over,
    star and centre runs that break a constraint are dropped and counted
    (`n_infeasible_dropped` in the design's metadata).
  - `optimize` searches only the feasible region. When the unconstrained
    optimum breaks a constraint it prints `Surface optimum within the
    constraints` with the best feasible point (found by sampling the coded
    box and a pattern search along the axes and diagonals) and a note naming
    the constraint and the unconstrained settings. `--multi` recommends only
    feasible settings and notes when an infeasible point scored higher;
    `--steepest` stops the path at the first step that would break one.
  - With a factor of more than two levels coded by its levels (0.7.7), the
    constrained search runs at every combination of those levels, testing
    each point's full settings (levels included), and skips a combination
    at which no point satisfies the constraints.
- A constraint naming a fixed factor failed with "references unknown
  factor". Fixed factors are now bound when constraints are evaluated (the
  fixed value wins where a name is both varied and fixed, as in the runner).

## [0.7.10] — 2026-12-14

`doe augment` star points are rotatable over the numeric factors only and
stay within the values a factor can take; augmented blocks are modelled
(shared_tools ticket DOE-015).

### Fixed

- `augment --type star_points` used alpha = sqrt(k) with k counting every
  factor, categoricals included, and called it rotatable. The rotatable
  alpha is (2^k)^(1/4) over the k factors that are starred (continuous or
  ordinal, with numeric levels): 1.682 for three, where it gave 2 with a
  categorical present.
- A star point could be written far below anything its factor can take
  (block_kb = -181, jobs = -5 on a 7-factor screen), with no warning. A
  point below 0 for a factor whose levels are all positive (below 1 for a
  whole-number one), or below 0 for one with no negative level, is now
  refused, naming each point; `--out-of-range clamp` moves it to the
  factor's lowest level and `--out-of-range allow` writes it, both with a
  warning.
- A categorical factor with numbers for levels was put at their midpoint
  (1.5 for `["1", "2"]`) in star and centre points. It is held at its first
  level, and `augment` says which factors it held.
- The response-surface fit ignored blocks, so the new block `augment` puts
  its runs in was read as a factor effect or as curvature. The fit
  (`analyze`, `optimize`, `predict`, `report`) now has an effect-coded
  `Block[b]` term for each block after the first when the runs span more
  than one; the other coefficients, and every prediction, are the average
  over the blocks.

### Added

- `augment --alpha rotatable|face|<number>` (default `rotatable`),
  `--out-of-range refuse|clamp|allow` (default `refuse`) and `--center N`.
- `augment --type star_points` adds 2 centre runs to the star points' block
  (`--center` to change), so the block can be told apart from curvature.
- `augment` warns when the new block is confounded with curvature in a
  quadratic fit, as centre points alone are when the existing runs have
  none. Its warnings go to stderr, like `doe`'s other warnings; its notes
  on held factors go to stdout.
- With a block term in the response surface, the lack-of-fit test counts
  a replicate only within a block (as the ANOVA's pure error does), and the
  count of the quadratic model's columns that decides whether it is fitted
  includes the block columns. The star points and centre runs `augment`
  adds share one new block, whose run order is randomised (`--seed N`).

## [0.7.9] — 2026-12-14

Mixture designs are optimised and analysed inside the simplex, with the
Scheffé model (shared_tools ticket DOE-013).

### Fixed

- `doe optimize` on a `mixture_simplex_lattice` or `mixture_simplex_centroid`
  design fitted an ordinary response surface, whose intercept the
  components' sum makes redundant, and searched the box of the components'
  ranges: it could report an "optimum" with shares adding to 2 (or 0) and a
  predicted value in the millions, as an "Excellent fit". It now reports the
  Scheffé model and its best point on the simplex (every component >= 0,
  the proportions adding to 1), solved exactly face by face, with each
  component's setting and proportion. `--multi` searches a fine simplex
  lattice with the Scheffé models; `--steepest` says it is not defined for
  a mixture.
- `doe analyze` on a mixture design no longer prints the unconstrained
  surface's stationary point (off the simplex), the ordinary ANOVA (no F
  tests, a zero error term) or the achieved power (sigma 0); the Scheffé
  section, which tests the model's terms, stands in for them.
- `doe predict` on a mixture design predicts from the Scheffé model with its
  residual degrees of freedom (runs minus Scheffé terms) instead of the
  response surface's, and flags a point whose proportions do not add to 1 as
  an extrapolation.
- `doe report` (and the report `doe analyze` writes) on a mixture design
  showed the ordinary response surface's coefficients (an intercept near
  −1.76 million on the essential-oil example) and a fit-quality line drawn
  from it, plus response-surface plots over pairs of components. Its
  optimisation section now shows the Scheffé model and the same simplex
  optimum as `doe optimize`, without the factor-importance ranking, and no
  surface plots are drawn or shown for a mixture.
- A saturated Scheffé fit now lists its coefficients, as its note says.
- The `doe.mixture` docstring said each Scheffé coefficient is the response
  at the pure component; that holds only for levels 0 and 1. It now says how
  the coefficients scale with other units (levels 0 and 100: the pure
  component predicts 100·β_i).

## [0.7.8] — 2026-12-14

`doe optimize` follows each response's goal (shared_tools ticket DOE-012).

### Fixed

- The predicted optimum "at observed points" was the run with the highest
  fitted value for every response, so for a response to minimise, such as
  p99 latency, `doe optimize` and the HTML report named the worst run. It is
  now the lowest fitted value for `"optimize": "minimize"` and the highest
  for `"maximize"`. `fit_rsm` takes the goal as a new `direction` argument
  (default `"maximize"`, as before).
- `doe optimize --steepest --response NAME` printed a path for every
  response; it now prints only NAME's, ascending for a response to maximise
  and descending for one to minimise, and says so when there is no response
  of that name.
- `doe optimize --multi --response NAME` ignored `--response` silently. It
  still combines every response (one alone has nothing to trade off), and now
  prints a note that `--response` does not apply.
- The model-quality verdict in `doe optimize` and the report called any model
  with R² above 0.9 "Excellent fit — surface predictions are reliable", even
  when its lack of fit was significant. Where the runs have replicates and the
  lack-of-fit F test of the chosen model has p < 0.05, the verdict now says
  "Significant lack of fit" and that its surface predictions are not to be
  relied on.

## [0.7.7] — 2026-12-14

Categorical factors with more than two levels are coded as effect
(indicator) terms in the D-optimal design and the response surface
(shared_tools ticket DOE-014).

### Fixed

- A categorical factor with more than two levels was one term in the fit,
  its place in the sorted list of its levels spread from −1 to +1. So the
  D-optimal design, which maximises det(X'X) for that term, all but dropped
  the middle level: over scheduler `["mq-deadline", "none", "bfq"]` and two
  numeric factors, the 10-run design had mq-deadline once (bfq 5, none 4); it
  now has every level at least three times. And the quadratic surface
  squared the index, as if the alphabetical order meant something: renaming
  the levels changed the fit and every prediction from it.
- A factor coded by its levels with k > 2 levels is now k − 1 effect-coded
  terms, `name[level]` for every level but the first sorted (that one is −1
  in all of them), with interaction terms in the quadratic model and no
  squared term. A two-level categorical factor keeps its one −1/+1 term but
  loses the squared term, which was the intercept again. Predictions no
  longer depend on the order of the levels.
- `doe optimize` and `next-batch` (`model_guided`) try every level of such a
  factor (every combination, with several) and optimise the other factors at
  each; the stationary point leaves it out; `--steepest` holds it at its best
  level. Cross-validation and the `--multi` desirability search predict with
  the fit's own terms. The D-optimal design's default size counts the terms
  (two four-level factors: 12 runs, not 4).

## [0.7.6] — 2026-12-14

The ANOVA adds up and its lack of fit is honest; saturated designs are
judged by Lenth's method on the effects (shared_tools ticket DOE-011).

### Fixed

- The ANOVA built each factor's sum of squares from its level means, which
  is right only for orthogonal two-level designs. On a central composite or
  Box-Behnken design the factor rows summed past the total, the remainder
  was clamped to 0, and Lack of Fit printed 0.0000, p=1.0000, "no
  detectable lack of fit" whatever the data. The sums of squares are now
  sequential (Type I) extra sums of squares from a least-squares fit, so the
  rows, lack of fit and pure error add up to the total for any design. A
  numeric factor run at three or more levels gets a linear and a quadratic
  row (`A`, `A^2`), and interactions are formed for every pair of factors
  with one main-effect column, so a CCD's table is the full quadratic
  model's. On a CCD with a three-factor interaction in the response, lack of
  fit is now p < 0.0001 instead of p = 1.
- Lack of fit is the residual less pure error, never clamped to hide an
  over-count. When the model has a term for every distinct setting there is
  no lack-of-fit row, and the report says so. The Error row, which with
  replicates is the pure error, is printed once.
- A saturated design (no residual df, e.g. 7 factors in an 8-run
  Plackett-Burman) got F tests against Lenth's PSE applied to the mean
  squares, with df 9 of a total of 7, and 21 interaction rows copying the
  aliased main effects. It now gets no F tests: each effect is listed with
  Lenth's PSE, t ratio and p-value on m/3 df, against the margin of error
  (ME) and simultaneous margin (SME), all computed on the effects. Terms
  aliased with those before them are named in one line instead of printed
  as tests. New `lenth_analysis()` in `doe.analysis`, and `lenth` and
  `aliased_terms` on `AnovaTable`.
- The Main Effects "Std Error" was sd(y)/sqrt(n), the same on every row.
  It is now each effect's standard error: sigma * sqrt(1/n_low + 1/n_high),
  with sigma from the ANOVA's error mean square (or Lenth's PSE in a
  saturated design, or the pooled within-level SD when there is neither),
  and the 95% CI uses the same SE. A factor with three or more levels,
  whose "effect" is a range of means, shows a dash (`std_error` is None;
  blank in `main_effects_*.csv`).

## [0.7.5] — 2026-12-14

`doe power` and the Achieved Power block use the textbook non-centrality,
never invent error degrees of freedom, and estimate sigma from pure error
(shared_tools ticket DOE-010). Power figures change: every power printed
before this release was too high and every minimum detectable effect too
small.

### Fixed

- Power used the non-centrality `r * delta^2 / sigma^2`. For a two-level
  factor with `r` runs at each level and `delta` the difference of the level
  means, the one-way ANOVA non-centrality is
  `sum r (mu_i - mu)^2 / sigma^2 = r * delta^2 / (2 sigma^2)`, half that. With
  8 runs, error df 4, sigma 97 and delta 200 `doe power` printed 0.863; the
  power is 0.596. The minimum detectable effect is `sqrt(2)` larger than
  before. Factors with more than two levels use the least favourable
  arrangement of means (two `delta` apart, the rest between them), which
  gives the same non-centrality, so the figure is the power guaranteed when
  the extreme level means differ by `delta`.
- `doe power` on a saturated design (no runs left after the main-effects
  model) raised error df 0 to 1 and printed a power. It now says power
  cannot be computed and why.
- The Achieved Power block in `doe analyze` took its error df from Lenth's
  pseudo standard error on unreplicated designs (9 df for an 8-run screen).
  Power is no longer reported from Lenth's pseudo error, and the error df is
  never more than the runs minus the main-effects parameters.
- Without `--sigma`, `doe power` estimated sigma from a straight-line fit to
  the first response: 0.0000 on a saturated screen, 731 on a curved surface
  whose pure error is 97. It now uses pure error when the design has
  replicates, otherwise the residual of the main-effects model with every
  level its own term, and says which, with its df. A zero estimate is
  reported as unusable instead of being used, and `--sigma 0` is refused.

## [0.7.4] — 2026-12-14

Small command-line faults found while writing the doehelper book
(shared_tools ticket DOE-023).

### Fixed

- `doe analyze --no-plots` still wrote every PNG unless `--no-report` was
  given too, because the HTML report ran the analysis again with plots on.
  The report now follows `--no-plots`, and it also follows `--filter-runs`
  (which it ignored, and which now leaves those runs out of its optimisation
  section too and is noted at its top), `--no-rsm` and `--cv-folds`.
- `doe analyze --knee` found knees but drew no plot. Each knee found is now
  drawn to `knee_<response>_<factor>.png` (not with `--no-plots`) and its
  path printed.
- `doe generate` printed `Run with: bash FILE` for every runner. It now prints
  `python3 FILE` for a `--format py` or `--parallel` runner and
  `sbatch FILE` for `--executor slurm`.
- `doe record` ended with an `EOFError` traceback when its input ran out
  (piped input, Ctrl-D). It now stops cleanly, keeping the runs recorded.
- `doe simulate --func module:function` (and `doe calibrate --func`) could not
  import a module from the current directory; it now can, as `python -m` would.
- Session directories had a one-second timestamp, so two runs started in the
  same second shared one, and the second skipped every run as complete. A
  runner (bash, Python, parallel) or `doe simulate` now takes `<name>-2`,
  `<name>-3`, ... when its name is taken.
- The Slurm runner with `--session` stamped each array task with its own
  timestamp, so one submission's tasks were scattered across directories;
  its comment named `SESSION_DIR` where the script reads `DOE_SESSION_DIR`.
  All tasks of a submission now share `<out>/<PREFIX>-job<ARRAY_JOB_ID>/`;
  `DOE_SESSION_DIR` still overrides it.
- `doe next-batch --batch-size 0` was silently ignored (the config's batch
  size was used); it is now an error. `--partial` did nothing, since
  next-batch always plans from the runs completed so far: it is hidden from
  the help and prints a note saying so, and will be removed.
- `doe serve` on a port already in use ended with a traceback; it now says
  the port is in use and to pick another with `--port`.
- `doe init --with-test` wrote a `test.py` whose docstring said it was made by
  `doe scaffold-test`; it now names `doe init --with-test`.
- The "design_matrix.json not found" warning went to stdout, so
  `export-worksheet` / `export-data` to stdout put it at the top of the CSV.
  It now goes to stderr.
- "No results found in ..." named the config's `out_directory`, not the
  directory searched (`--results-dir`, or the latest session).
- `augment --type d_optimal` recorded `n_blocks` one too high.
- `optimize`'s check that there are enough runs for a quadratic fit now
  counts the columns of the model matrix the fit really builds, so it stays
  right if block or indicator columns are added to it.

## [0.7.3] — 2026-12-14

`record`, `status`, the exports and `calibrate` find the results directory
the way `analyze` does (shared_tools ticket DOE-018).

### Fixed

- `doe record`, `status`, `export-worksheet` and `export-data` used the
  config's `out_directory` as it stood. With no `out_directory`, `record`
  failed with `Error: [Errno 2] No such file or directory: ''`, `status`
  counted in the current directory and reported 0 runs done, and the
  exports printed empty response cells with no error. None of them followed
  the `latest` session link, so after a `--session` run `status` showed
  Progress 0/8 while `analyze` read `<out>/latest`. All four now use
  `--results-dir`, else `<out_directory>/latest` when it exists, else
  `out_directory`, else `results`, as `analyze` does. `status` prints the
  directory it counted in.
- `doe export-data` reports missing results as `analyze` does: without
  `--partial` it stops (exit 1) naming the missing runs and the directory it
  looked in; with `--partial` it notes the missing runs on stderr, and stops
  when no run has results. A corrupt `run_N.json` now says so, instead of
  "invalid JSON in config file". `export-worksheet` still leaves missing
  cells blank, as a worksheet should, and notes on stderr which runs have no
  results yet. The exports print the "Using latest session" line on stderr,
  clear of their CSV.
- `doe calibrate` read the design from `out_directory`, not from the
  `--observed` directory whose results it matched by run ID. It now reads
  the design saved in the observed directory (every session holds a copy),
  falling back to the results directory found as above.

### Added

- `--results-dir DIR` on `record`, `status`, `export-worksheet`,
  `export-data` and `calibrate`. `calibrate --observed` is now optional and
  defaults to that results directory.

## [0.7.2] — 2026-12-14

`--seed` reaches the design on every command that offers it (shared_tools
ticket DOE-017).

### Fixed

- `doe record`, `status`, `export-worksheet`, `export-data`, `simulate` and
  `calibrate` accepted `--seed` (help: "default: 42") and never used it: when
  `design_matrix.json` was missing they rebuilt the design without a seed, so
  its run IDs could differ on every call. They now rebuild it with the seed
  given, which matches `doe generate --seed N` for the same N. The seed has
  no default; when a saved matrix exists a seed given anyway is reported as
  ignored on stderr (so a worksheet written to stdout stays clean).
- `doe augment --seed` was ignored. The new runs now form one block whose run
  order is randomised, as `generate` randomises each block: the same seed
  gives the same order, no seed a fresh one. For `d_optimal` the seed also
  picks the coordinate exchange's starting subset (still a fixed start
  without one). `augment_design()` gains a `seed` argument and records it in
  the matrix's metadata.

### Added

- `doe info --seed N`: without a seed its run order (and a Latin hypercube's
  points) changed on every call; with one it shows the design
  `doe generate --seed N` builds.

## [0.7.1] — 2026-12-14

Every config key does what the manual says (shared_tools ticket DOE-024).

### Fixed

- `adaptive.stopping_power_threshold` was read and never used. `next-batch`
  now stops when the power to detect the largest fitted effect (the F test
  for that factor in a first-order model, alpha 0.05) reaches it.
- `adaptive.stopping_effect_threshold` compared the spread of level means,
  so every setting an adaptive batch added was a single-run "level" of its
  own and the spread only grew: on eleven settings of a flat response
  `y = 5 ± 1` it saw an effect of 2 and never stopped at a threshold of 1.
  It now uses the fitted effect: the change from a numeric factor's lowest
  level to its highest in a first-order model of every run (0
  there), or the spread of a categorical factor's fitted level effects.
- `next-batch` counted a call that recommended stopping as a phase, so
  after `stopping_max_phases = 2` it reported 3 phases, then 4. A stopping
  call no longer moves the count, and a later call that does not stop
  clears the saved stop flag.
- Factor and response `description` were stored and shown nowhere. `doe info`
  (and `doe generate --dry-run`) prints them, and the report's Design
  Summary has a Description column and a Responses table.

### Removed

- `runner.result_file`: nothing read it (results are always
  `run_<id>.json`). `scaffold-config` no longer writes it and
  `RunnerConfig` no longer has it, and it is no longer among the known
  keys: a config that still carries it loads with `Warning: unknown key
  'result_file' in runner; it is ignored.` (an error with `--strict`).
  Delete the key to silence it.

## [0.7.0] — 2026-12-14

`config.json` is checked: unknown keys, factor types, adaptive settings and
the shipped templates (shared_tools ticket DOE-020).

### Added

- An unknown key anywhere in the config is reported with the nearest known
  key and ignored: `Warning: unknown key 'operaton' in settings (did you mean
  'operation'?); it is ignored.` Keys beginning with `_` are comments;
  `metadata` and `fixed_factors` are free-form. `--strict` on any command
  that takes `--config` makes unknown keys an error.

### Fixed

- A misspelt key was dropped without a word and its default used:
  `operaton` ran a full factorial, `optimise` maximised a response meant to
  be minimised.
- A factor's `type` was not checked, and anything but `continuous` or
  `ordinal` acted as categorical. It must now be `continuous`, `ordinal` or
  `categorical`. A factor with numeric levels and no `type` is an error
  (it was categorical, so a central composite centre point of 15 between
  levels 10 and 20 was coded as the level 20); `central_composite` and
  `box_behnken` refuse a categorical factor. The short list form stays
  categorical and warns when its levels are numeric.
- `doe scaffold-config` wrote `"type": "numeric"`, which acted as
  categorical, and listed every factor in `fixed_factors` too (a warning on
  first use, and each value passed twice). It now writes `continuous`, an
  empty `fixed_factors` with an example beside it, every settings key, and
  `_options` hints that list every accepted value (types, dtype, role,
  `split_plot`, all six adaptive strategies). It loads with no warnings.
- Use cases 12 (job scheduler packing), 13 (compiler flags), 14 (cache
  blocking) and 15 (distributed training) used `objective` instead of
  `optimize`, so every response was maximised, and `fixed` instead of
  `fixed_factors`, with `design`, `runner.command`, `runner.timeout` and
  `settings.replicates`/`randomize`/`seed`, none of which is read. They use
  the real keys now; their `sim.sh` accepts the fixed factors and no longer
  calls gawk's `systime()`, which macOS awk lacks (every result came out
  empty there), and their READMEs no longer name a `doe run` command.
- An unknown `adaptive.strategy` ran `balanced`, and an unknown
  `adaptive.response_name` used the first response; both are now errors,
  at load time and in `plan_next_batch`.

## [0.6.3] — 2026-12-14

A command that fails or refuses now exits with status 1 and says why on
stderr (shared_tools ticket DOE-016).

### Fixed

- `doe` caught a missing or unreadable config, invalid JSON and every
  `ValueError`, printed `Error: ...` on stdout and exited 0, so a script or
  CI job could not see the failure: `doe info --config missing.json; echo $?`
  printed 0. These now print `Error: ...` on stderr and exit 1. That covers
  the design refusals raised as `ValueError` too (Box-Behnken with fewer than
  three factors, an unknown `--factor`, `trend` with one session).
- The refusals that printed a message and returned also exit 1 with the
  message on stderr: `scaffold-config` and `scaffold-test` over an existing
  file, `init` refusing to overwrite `config.json` or `test.py` or an
  existing template directory, `init` with a bad `--factors` / `--budget` /
  `--categorical`, an unknown or ambiguous template, `record` with a bad or
  unknown `--run`, `power` with no `--sigma` to use or a saturated design,
  `sensitivity` with no numeric factor or an unknown `--response`, and
  `optimize --response` naming a response the config does not have.
- `analyze`, `optimize`, `report` and `next-batch` with no results yet print
  their "No results found" guidance on stderr and exit 1.
- Usage errors still exit 2 (argparse) and success 0. `docs/commands.md`
  lists the exit statuses.

### Changed

- `doe.optimize.recommend()` raises `ValueError` for a `response_name` the
  config does not have, instead of printing an error and returning.

## [0.6.2] — 2026-12-09

Settings are decoded over a factor's whole range, as the fit coded them
(shared_tools ticket DOE-008).

### Fixed

- `doe optimize`, `next-batch` and `augment` turned a coded value back into
  a setting with the factor's first two levels as its low and high end. The
  fit codes a factor from its lowest level to its highest, so for a factor
  with more than two levels every setting handed back was wrong, though the
  value predicted was right. On a full factorial over iodepth
  `["1", "4", "16", "32"]` and numjobs `["1", "2", "4", "8"]` whose surface
  peaks at iodepth 24, numjobs 6, `doe optimize` printed the peak's value at
  iodepth 3.22581, numjobs 1.71429; it now prints 24 and 6. A central
  composite factor `["100", "400", "1000"]` was decoded as if its high end
  were 400.
- `next-batch`: every strategy proposed points only between the first two
  levels (1..4 x 1..2 above), and `refine` proposed four copies of the best
  run, because its window came out upside down. They now cover the whole
  range. This covers `refine`, `explore`, `balanced`, `model_guided` and the
  Gaussian-process bounds of `bayesian` and `multi_objective`.
- `augment`: star and centre points sit on the factor's whole range (a
  `["100", "400", "1000"]` factor's centre is 550, not 250).
- `doe optimize --steepest`, the stationary point `doe analyze` reports,
  and the ranges `doe sensitivity` samples, the same.
- A two-level factor written high level first (`["32", "1"]`) was decoded
  mirrored: `doe optimize` printed iodepth 10.3 for an optimum at 22.7, and
  `refine` copied the best run. It is now decoded like `["1", "32"]`.
- A categorical factor whose levels are not written in sorted order
  (`["seqread", "randread"]`): `doe optimize` and `--steepest` printed the
  level the fit did not favour. They now take it in the sorted order the
  fit codes it by, as the stationary point and `next-batch` already did.
- `doe optimize --multi` searches a factor whose levels are written out of
  order (`["8", "1", "4"]`) over all of 1..8, not 8..4.

### Changed

- One place works out a numeric factor's range and coding:
  `rsm._factor_range` (its lowest and highest level), `_encode_factor_value`
  and its inverses `_decode_factor_value` and `_decode_categorical`. Every
  decoder above uses them.
- A two-level factor written low level first, and a categorical factor
  whose levels are written in sorted order, give byte-identical output to
  0.6.1 in every command above.

## [0.6.1] — 2026-12-09

`doe generate --seed N` reproduces a Latin hypercube design (shared_tools
ticket DOE-007).

### Fixed

- `latin_hypercube` ignored `--seed`: every run drew a new design. With
  iodepth 1..32 and numjobs 1..8 (`"dtype": "float"`) and `lhs_samples` 4,
  `doe generate --seed 1` gave iodepth 10.8, 29.1, 23.9, 4.6 one time and
  29.9, 20.1, 3.3, 15.2 the next. The seed was set on numpy's global
  random state, which pyDOE3 never reads; it now goes to pyDOE3 through
  `lhs`'s own `seed` argument. The same seed gives the same design in one
  process or many, different seeds give different designs, and no
  `--seed` still gives a fresh design each time. Every other design is
  unchanged for a given seed.
- Generating a Latin hypercube design no longer reseeds numpy's global
  random state as a side effect.

### Changed

- pyDOE3 1.5.0 or later is required (was 1.0.0): it is the first release
  whose `lhs` takes `seed`. A seed gives the same design on every pyDOE3
  from 1.5.0 to 1.6.2.
- A Latin hypercube design generated before this release cannot be
  generated again, because it was never reproducible. `design_matrix.json`
  keeps the design that was run, and `analyze`, `optimize`, `predict` and
  `next-batch` read it from there.

## [0.6.0] — 2026-12-09

`doe predict`: what the fitted model says at given settings, and how sure
it is (shared_tools ticket DOE-006).

### Added

- `doe predict --config FILE --at 'iodepth=16,numjobs=4'` prints the value
  of the model `doe optimize` uses for a response at each point, with a 95%
  prediction interval: where one new run there should land, which is what a
  confirmation run is checked against. `--grid F1,F2 [--steps N]` predicts
  over a grid of two factors' ranges instead. A factor a point does not
  name is held at `--hold F=V` or the middle of its range.
- `--interval LEVEL` sets the level (default 0.95); `--kind confidence`
  gives the confidence interval for the mean response instead, and
  `--kind both` gives both. The intervals are the ordinary least-squares
  ones, `ŷ ± t · s · √(1 + h)` and `ŷ ± t · s · √h`, with `h` the point's
  leverage.
- `--json` prints one object at full precision: the model, its terms and
  coefficients in coded units, how each factor is coded, the residual
  degrees of freedom and SD, and each point's settings, value, leverage,
  intervals and flags. Before this, a tool that wanted the surface
  (quarterdeck's contour plots) read `doe optimize`'s coefficients from
  text rounded to four decimals.
- A point outside the region the runs cover is predicted but flagged as an
  extrapolation: a numeric factor outside the runs' range, a categorical
  level no run used, or a point further from the runs than any run is
  (higher leverage) although each factor is inside its range. A point the
  runs cannot determine (a quadratic model on a two-level design with
  centre points cannot tell its squared terms apart) is given with no
  interval and a note.
- Errors (an unknown response, factor or level, no values, or no more runs
  than the model has independent terms) go to stderr with exit status 1,
  and only the predictions go to stdout.

### Changed

- `doe optimize`'s choice between the linear and quadratic models is now
  one function, `doe.optimize.choose_model` (with `better_model` and
  `quadratic_term_count`), which `doe predict` uses too. Its output is
  unchanged.

## [0.5.4] — 2026-12-08

Whole-number factors stay whole wherever doe computes a value for them
(shared_tools ticket DOE-005).

### Fixed

- `box_behnken` rounds a whole-number factor's middle level, as
  `central_composite` already did. With iodepth 1..32, numjobs 1..8 and bs
  4..128 (no `dtype`), it gave iodepth {1, 16.5, 32} and numjobs {1, 4.5, 8};
  it now gives {1, 16, 32} and {1, 4, 8}, the same levels as the central
  composite design. A tool given `--numjobs=4.5` refuses it or truncates it.
- `doe optimize` prints a whole number for a whole-number factor, inside
  its levels: the same reproduction's surface optimum was
  `numjobs = 3.14201`. The predicted value is now the surface's at the
  settings printed, not at the unrounded point. With several responses, the
  desirability grid is whole numbers too, and a whole number from 10,000 up
  is printed in full rather than as `3.686e+04`.
- `doe next-batch` proposes whole numbers for a whole-number factor in
  every strategy (`refine`, `explore`, `balanced`, `model_guided`,
  `bayesian`, `multi_objective`). They used to round only a factor with
  `"dtype": "int"`.
- `latin_hypercube`, `log_sweep`, `d_optimal`'s midpoints, centre points
  (`replicate_center`) and `doe augment`'s centre and star points round a
  whole-number factor too. `linear_sweep` rounds its points for a factor
  that is whole-number without `"dtype": "int"`, dropping a point that
  rounds onto another; with `"dtype": "int"` it still sweeps every whole
  number.

### Changed

- One rule, `doe.levels.is_whole_number`, decides which factors are
  whole-number, and every place above uses it: `"dtype": "int"`; or no
  `dtype` and every level a whole number, with a whole number strictly
  between the lowest and highest. That was the central composite design's
  rule, with one difference: a factor such as 0..1, whose only middle is
  0.5, is no longer whole-number. The central composite design used to put
  its middle on 0.
- **A factor whose levels are all whole numbers now gets whole numbers
  everywhere unless it says `"dtype": "float"`.** That includes a factor
  written in coded units (`["-1", "1"]`) and a continuous quantity whose
  ends happen to be whole (a temperature of `["20", "25"]` now has the
  middle 22, not 22.5). Before, only the central composite and definitive
  screening designs rounded such a factor.
- Steepest ascent (`doe optimize --steepest`) and the stationary point in
  `doe analyze` round a whole-number factor but no longer clamp it to its
  levels, even with `"dtype": "int"`: the path is meant to leave the
  region, and the stationary point can lie outside it. `augment`'s star
  points stay outside the range too.
- With `"dtype": "int"` and fractional levels, a value is kept to the whole
  numbers inside them (0.5..2.5 gives 1 or 2), where it used to round the
  ends first and could give 0.
- The mixture designs never round: their values are proportions.
- `docs/config.md` has a section, *Whole-number factors*, saying how a
  factor is taken to be whole-number, where it is rounded, and how to keep
  one continuous. `docs/cookbook.md` and the README say the same.

## [0.5.3] — 2026-12-08

A fix to `doe next-batch` for a response to minimise (shared_tools ticket
DOE-004).

### Fixed

- `refine` now centres the next batch on the best run for the response's
  direction: the lowest value for a response with `"optimize": "minimize"`,
  and the highest for `"maximize"`. It used to take the highest value
  whatever the response said, so for a response to minimise (latency, cost,
  retransmits) it sampled beside the worst run measured. In a two-factor
  central composite design over 0..10 with `cost = (x-1)^2 + (y-1)^2` to
  minimise, `doe next-batch --strategy refine --batch-size 4 --seed 3` put
  all four new points near (10, 10), cost 162; it now puts them near (0, 0),
  cost 2. The `balanced` strategy's refine half, and `model_guided` when its
  fit fails and it falls back to `refine` (including the `bayesian` and
  `multi_objective` fallbacks that reach it), are fixed with it. With several
  responses the direction is that of the response `next-batch` works on
  (`adaptive.response_name`, or the first).
- A response that gives no `optimize` is maximised, as before; its batches
  are unchanged. `docs/config.md`, `docs/strategies.md` and
  `docs/user_guide.md` now say so.

## [0.5.2] — 2026-12-08

`doe optimize` no longer withholds a good surface optimum, and no longer
prints a wrong one for a response measured in very small or very large
units. A patch release: the commands and their options are unchanged.

### Fixed

- **A good optimum withheld as "not converged"** (shared_tools ticket
  DOE-003). On some machines, scipy's L-BFGS-B ended a run on a surface with
  values in the hundreds of thousands (IOPS, for instance) with
  `ABNORMAL_TERMINATION_IN_LNSRCH` at the right point, and `doe optimize`
  printed no surface optimum at all. Of 50 random concave surfaces at
  10^5, 2 were withheld, with maxima that a grid search agreed with to
  0.0003%. Two causes, both fixed:
  - The restart kept was the one with the lowest value, and when several
    reached the same optimum which one was lowest was rounding, so a restart
    that had not converged could be kept over one that had. Among restarts
    that reach the same value, a converged one is now kept.
  - The solver's tolerances are absolute, so on the raw surface they meant
    something different for every response's units. It now minimises the
    surface without its intercept, divided by its largest coefficient, with
    the exact gradient. The same surface at 1, 10^3, 10^5 and 10^6 now gives
    the same settings.
- **A wrong optimum printed as converged for a response in very small or
  very large units.** The same absolute tolerances had two more effects on
  `main`. A response of about 10^-6 (a latency in seconds) has a gradient
  below the tolerance everywhere, so the solver stopped where it started and
  called it converged: of 50 surfaces at 10^-6, every optimum printed was
  wrong, the worst at about 2% of the true maximum. And on a small effect
  on a large baseline (values of 10^7 that the factors move by about 1),
  2 of 40 optima were withheld and 3 more were printed up to 0.002 below the
  maximum. Both now give the same settings as the surface at scale 1.

### Changed

- A run the solver did not finish cleanly is no longer discarded out of
  hand. Its point is accepted when it passes the solver's own convergence
  test computed exactly: its largest projected gradient (the gradient
  without the parts that push against a bound it is on) is within 10^-5 of
  the surface's scale, and it is not a saddle. `doe optimize` then prints the
  optimum as before, with a line of its own after the predicted value:
  `Note: L-BFGS-B stopped early (...), but the point passes the optimality
  check: ...`. The lines other tools read (`Surface optimum (via ...)`, the
  settings and `Predicted value:`) are unchanged.
- A point that fails the check is reported, where before nothing was
  printed: `Surface optimum not found (L-BFGS-B, <model> model):` and, on
  the next line, the reason.
- `optimize_surface` returns two more keys: `accepted` (the point is an
  optimum to report) and `reason` (why, in one sentence). `converged` is
  still the solver's own flag. The adaptive `model_guided` strategy now
  proposes the model's optimum only when it is accepted, as `doe optimize`
  prints it only then.
- `optimize_surface` is nearly three times as fast: with the exact gradient
  it needs about a quarter of the surface evaluations (48 against 199, for
  two factors).
- `doe optimize --steepest` and `--multi` use no solver and were already
  independent of the response's units; tests now hold them to that.

## [0.5.1] — 2026-11-25

The documentation build's requirements only; the package, its dependencies
and the `doe` command are unchanged.

### Fixed

- `docs/requirements.txt` asks for `mkdocs-material>=9.7.7` again, as 0.5.0
  says it does (#75). Merging #70 put back the `>=9.5` that #71 had raised it
  from: #70's branch was brought up to date with `main` by a merge that kept
  its own copy of the file.

### Changed

- The documentation build requires `mkdocs>=1.6.1` (#70). It was merged after
  0.5.0 without a version of its own, so it is recorded here.

## [0.5.0] — 2026-11-10

This release numbers the changes that built up under `[Unreleased]` since
0.4.5. It is a minor release because one of them is new for users: doehelper
now installs and runs on Python 3.9.

### Added
- **Every change moves the version** (shared_tools ticket BN-002). Each pull
  request into `main` now carries its own version bump, in `pyproject.toml`,
  `doe/__init__.py` and `CITATION.cff`, and its own numbered, dated section at
  the top of this file, never an `[Unreleased]` heading. `tests/check_version.sh`
  fails if those disagree, and a new **version** job in CI fails a pull request
  whose version is not greater than its base branch's. `CITATION.cff`, which
  was still at 0.4.0, now follows the package version. `CLAUDE.md`,
  `CONTRIBUTING.md`, `docs/RELEASE.md` and `docs/releasing.md` say the same.
- Read the Docs integration (MkDocs): `.readthedocs.yaml`, `mkdocs.yml` and a
  `docs/index.md` landing page.

### Changed

- CI's `test` job runs on `ubuntu-24.04`: `ubuntu-latest` became Ubuntu 26.04
  in November 2026, and `setup-python` has no Python 3.9 for it, so the 3.9
  entry of the matrix could not start.
- **Licensing and attribution are now identical across every repository in
  the suite.** The notice said the same thing eleven slightly different ways —
  different badge text, different `--version` wording, five styles of file
  header, and in places a different holder or even a different licence. All of
  it is now one form:
  - **Holder:** `Martin J. Gallagher` everywhere (several places said
    "Martin Gallagher", dropping the middle initial).
  - **Licence:** `GPL-3.0-or-later` everywhere, with `LICENSE` and
    `LICENSES/GPL-3.0-or-later.txt` the same verbatim FSF text in every repo.
  - **File headers:** the two-line SPDX pair
    (`SPDX-License-Identifier` then `SPDX-FileCopyrightText`), replacing the
    `Copyright (C) …` variants and the long inline GPL notices.
  - **`--version`:** the same five-line GNU-style block under every tool's own
    name and version.
  - **README:** the same licence badge and the same `## License` section.
  - **REUSE:** a `REUSE.toml` of the same shape in every repo; `reuse lint`
    passes in all of them.

### Removed
- **`merge.sh` and `split.sh`.** The canonical copies live in
  [shared_tools](https://github.com/MartinGallagher-code/shared_tools) under
  `scripts/`, and every repository now uses those rather than keeping its
  own. The pair removed here was the original 26-line version, several
  revisions behind: it had none of the multi-part splitting, per-file
  checksums, permission and symlink preservation, or path-traversal refusal
  that the canonical copy has gained since. Keeping private copies is
  precisely how that drift happened.

  Nothing in this repository referenced either script.
- `ROADMAP.md` and `QUESTION.md`.

### Changed
- Lowered the minimum supported Python from 3.10 to 3.9. The only 3.10-specific
  construct in the package was PEP 604 union syntax (`X | None`) in annotations;
  every module now carries `from __future__ import annotations`, so those are
  never evaluated at runtime. Installs that previously failed with
  "Could not find a version that satisfies the requirement doehelper" on a 3.9
  interpreter — pip filters on `Requires-Python` and reports an empty version
  list — now resolve. CI covers 3.9 alongside 3.10/3.11/3.12.
- CI: the repository-level gates (pip-audit, REUSE, ruff, bandit, mypy) run
  once, on 3.12; `codecov/codecov-action` 5 → 7; per-run artifacts are kept
  7 days rather than 90. The docs build requires `mkdocs-material>=9.7.7`.

## [0.4.5] — 2026-07-21

### Fixed
- `doe.__version__` (and therefore `doe --version`) was left at `0.4.3` when `pyproject.toml` was bumped to `0.4.4`, so the published 0.4.4 reported the wrong version and the `test_version_matches_pyproject` guard failed on `main`. Both are now synchronised to the release version.

## [0.4.4] — 2026-07-21

### Added
- Codecov integration: CI uploads the coverage report and the README carries a live coverage badge
- Explicit PyPI, GitHub repository, and release-download links in the README installation section

### Changed
- Test coverage of the `doe` package raised to 100%; CI now enforces `--cov-fail-under=100`
- Project website restored: `https://doehelper.com` is now the PyPI `Homepage` and is linked from the README header and installation section (aligning packaging metadata with the URL already declared in `CITATION.cff`)

## [0.4.3] — 2026-07-21

### Added
- REUSE.toml covering documentation, use-case data, templates, and repo configuration, making the whole repository REUSE-compliant (754/754 files); CI now runs full `reuse lint` instead of the doe/-scoped check

### Removed
- `training/` (slide decks and teaching materials) and `docs/book/` (LaTeX book sources and build artifacts) — maintained outside this repository

### Changed
- README modernised: install and quick start moved to the top, badges restyled with logos (also refreshing shields.io's stale pre-publish "not found" cache), contributing/security/conduct links moved into a Contributing section, and the dead doehelper.com link replaced with the in-repo use-cases directory

### Fixed
- docs/doe_fundamentals.md resource links: removed the deleted book PDF link and corrected the reactor-optimization use case path

## [0.4.2] — 2026-07-21

### Fixed
- README links are now absolute GitHub URLs so they work on the PyPI project page, where relative links (User Guide, Quick Start, docs, licence) went nowhere
- The auto-release publish job now runs on every trigger (idempotent via `skip-existing`), so a failed PyPI publish can be retried by manual dispatch or any pyproject.toml push — the previous gating skipped the retry when the tag already existed

### Added
- Changelog link in the PyPI project URLs

## [0.4.1] — 2026-07-21

### Changed
- ROADMAP.md current status updated to v0.4.0; Phase 1 (Production Hardening) marked complete
- Project Homepage and Documentation URLs point to the GitHub repository until the standalone website is deployed

### Fixed
- PyPI publishing now actually runs: the publish job moved into the auto-release workflow, because releases created with `GITHUB_TOKEN` never trigger the separate `on: release` publish workflow (which had zero runs)
- Auto-release workflow now extracts CHANGELOG notes for Keep-a-Changelog bracketed headings (`## [x.y.z]`), so releases no longer ship with an empty body
- CI upgrades `setuptools` alongside `pip` so `pip-audit` no longer fails on vulnerabilities in the runner's preinstalled copy (PYSEC-2026-3447)

## [0.4.0] — 2026-06-29

### Added
- CONTRIBUTING.md with development and PR guidelines
- SECURITY.md for responsible vulnerability disclosure
- CODE_OF_CONDUCT.md (Contributor Covenant v2.1)
- GitHub issue templates (bug report, feature request)
- GitHub pull request template
- Pre-commit configuration for code quality checks
- ROADMAP.md describing project vision and planned work
- docs/RELEASE.md documenting the semantic-versioning and release process
- docs/api.md documenting the public API surface and stability guarantees
- Integration tests covering end-to-end DOE workflows
- In-process CLI tests, raising overall coverage to ~90%

### Changed
- CHANGELOG now follows the Keep a Changelog format
- mypy strict type checking is enforced in CI (no longer advisory)
- CI enforces a minimum test-coverage threshold (`--cov-fail-under=80`)
- README adds REUSE, contributor, and security resource links

### Security
- Dependency vulnerability scanning via `pip-audit` in CI
- Static security analysis via `bandit` in CI
- REUSE license-compliance checking in CI
- SBOM (CycloneDX) generation and attachment on release

### Fixed
- Resolved all mypy strict type errors across the `doe` package

## [0.3.0] — 2026-05-09

### Added
- `doe scaffold-config`, `doe scaffold-test` — annotated starter files
- `doe init --factors --budget --goal [--with-test]` — bootstrap a working config
- `doe suggest` — print a recommended operation + run count + adaptive strategy
- `split_plot` operation with role-based whole-plot / subplot factors
- `--resolution N` knob on `fractional_factorial` with automatic bumping
- `--replicate-center N` for appending centre-point runs per block
- `Factor.dtype: "int"` support (rounded + clamped by all optimisers)
- `Factor.role: "whole_plot"` for split-plot designs
- Constraint expressions via AST allow-list parsing
- Runner formats: `--format sh|py`, `--parallel N`, `--executor slurm`
- `--session [PREFIX]` for timestamped result directories
- D-optimal candidate set enhancements and augmentation
- `doe simulate --func module:fn` for direct Python function driving
- ANOVA path auto-selection (pooled / replicates / Lenth's PSE / split-plot / blocked)
- Model adequacy checks: PRESS, predicted R², Shapiro-Wilk, Durbin-Watson, leverage, Cook's distance
- Stationary point classification from Hessian eigenvalues
- Achieved power retrospective from actual residual MS
- Cross-validation with k-fold predicted-vs-actual (RMSE, MAE, R²_cv)
- Alias structure detection for fractional factorial designs
- Scheffé canonical form for mixture designs
- `doe sensitivity` with Sobol indices and HTML visualizations
- `--no-rsm` flag to skip RSM refit for large designs
- HTML report with sticky table-of-contents
- Six adaptive strategies: `refine`, `explore`, `balanced`, `model_guided`, `bayesian`, `multi_objective`
- `doe calibrate` for parametric simulator fitting
- Adaptive state branching with `--state-name`
- `doe compare` with paired-run delta and Cohen's d
- `doe trend` with multi-session regression
- `doe archive` for tarball bundling with SHA-256 manifest
- `doe serve --root results/` for localhost browsing
- Comprehensive documentation: user_guide, commands, strategies, config, cookbook
- `doe analyze --filter-runs` to exclude outliers without file editing
- `doe init --template <name>` with inferred-goal rationale

### Changed
- README restructured around bootstrap workflow
- Design matrix generation defaults for 2-level factors

### Fixed
- Empty-string response values in `run_*.json` now provide actionable error messages
- Replicate detection made block-aware to prevent variance double-counting
- `_apply_blocks` now preserves `whole_plot_id` in ExperimentRun
- Cook's distance threshold changed from `4/n` to `F(0.5, p, n-p)` rule
- `runner_py.j2` no longer emits `SESSION_PREFIX = null` (now proper `None`)
- `doe next-batch --strategy` now accepts all six strategy options
- `_save_state()` call sites updated to preserve phase counters across sessions

## [0.1.0] — 2026-03-27

### Added
- Initial public release
- 11 design types: full-factorial, fractional-factorial, Plackett-Burman, Latin hypercube, central composite, Box-Behnken, definitive screening, Taguchi, D-optimal, mixture simplex-lattice, mixture simplex-centroid
- ANOVA analysis with F-tests and p-values
- Main effects and two-factor interaction estimation
- Response surface modeling and optimization
- Multi-objective optimization with desirability functions
- Runner script generation (Bash and Python)
- Interactive HTML report generation
- Design evaluation metrics (D/A/G-efficiency)
- Power analysis
- Design augmentation (fold-over, star points, center points)

[0.5.0]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.4.5...v0.5.0
[0.4.5]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.4.4...v0.4.5
[0.4.4]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/MartinGallagher-code/design_of_experiments/compare/v0.1.0...v0.3.0
[0.1.0]: https://github.com/MartinGallagher-code/design_of_experiments/releases/tag/v0.1.0
