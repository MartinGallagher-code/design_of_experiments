# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.3] — 2026-12-14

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
