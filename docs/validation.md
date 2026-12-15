# Validation against published results

doehelper's statistics are checked against examples printed in textbooks,
against NIST's certified values and against R. The checks are the test
suite in `tests/reference/`, which runs in CI on every pull request:

```bash
pytest tests/reference -v
```

Each data set is a file in `tests/reference/data/` with the data, the book
or page it comes from, and the values printed there. The same quantities
computed by R are in `tests/reference/r_values.json`, written by
`tests/reference/r/reference.R`, so CI does not need R. Published figures
are matched to the precision they are printed with; R's to a relative
1e-9 (1e-7 for a stationary point, 1e-6 for p-values).

## What is checked against what

| Area | Data set | Source | What is compared |
|------|----------|--------|------------------|
| One-factor ANOVA | `montgomery_ex3_1_etch_oneway` | Montgomery, *Design and Analysis of Experiments*, 10th ed. (2020), Example 3.1, Table 3.1 | SS, df, F against the book; SS, F, p against R `anova(lm())` |
| ANOVA accuracy | `nist_strd_sirstv`, `nist_strd_smls01`, `nist_strd_smls04`, `nist_strd_smls07`, `nist_strd_atmwtag` | NIST Statistical Reference Datasets, Analysis of Variance (lower, average and higher difficulty) | SS, MS and F against the certified values, in correct digits (below) |
| Effects, ANOVA with pure error | `montgomery_ex6_1_plasma_etch` | Montgomery, Example 6.1, Table 6.4 | every main effect and 2FI, SS, df and F against the book; F and p against R; the effects' standard error |
| Effects, pooled-residual ANOVA, Lenth | `montgomery_ex6_2_filtration` | Montgomery, Example 6.2, Table 6.10 | effects against the book; the main-effects-and-2FI ANOVA against R `lm(y ~ (A+B+C+D)^2)`; Lenth's PSE, ME and SME on all 15 effects against Lenth's (1989) formulas in R, and the active effects (A, C, D, AC, AD) |
| Fractional factorial, aliases, Lenth | `montgomery_ex8_1_half_fraction` | Montgomery, Example 8.1, Table 8.3 (2^(4-1), D = ABC) | the aliased effects (AB+CD = -1.0, AC+BD = -18.5, AD+BC = 19.0), Resolution IV and the alias pairs against the book and FrF2's `aliases()`; Lenth on the saturated fit against R |
| Effects with a categorical factor | `bhh_pilot_plant` | Box, Hunter and Hunter, *Statistics for Experimenters*, 2nd ed. (2005), Section 5.4, pilot plant (p. 177 on) | T = 23.0, C = -5.0, K = 1.5, TC = 1.5, TK = 10.0, CK = 0.0 |
| Response surface | `montgomery_ex11_2_ccd` | Montgomery, Example 11.2, Table 11.6 | coefficients (79.94, 0.995, 0.515, 0.25, -1.376, -1.001), stationary point (0.389, 0.306; 80.21; a maximum), canonical eigenvalues, against the book; R², adjusted R², PRESS, lack of fit and pure error against R `rsm` |
| Response surface in blocks | `rsm_chemreact_blocked` | Myers, Montgomery and Anderson-Cook, *Response Surface Methodology*, 3rd ed. (2009), Table 7.6; analysed in Lenth (2009), *J. Statistical Software* 32(7) | stationary point (0.37, 0.33), Time 87, Temp 177, a maximum; coefficients, block shift, lack of fit against R `rsm` |
| Mixture (Scheffé) | `montgomery_ex11_5_yarn` | Montgomery, Example 11.5, Table 11.19 (Cornell's yarn elongation) | the six coefficients against the book; standard errors, residual MS and R² against R `lm(y ~ -1 + (x1+x2+x3)^2)` |
| Split plot | `montgomery_sec14_4_split_plot` | Montgomery, Section 14.4, Table 14.16 | every SS and df against the book; F and p against R `aov(y ~ Rep + pulp*temp + Error(Rep:pulp))` |
| Power and sample size | (in `r_values.json`) | Montgomery, Section 3.7.1 (the least favourable non-centrality); Cohen (1988), Exercise 8.1, p. 357 | power and the minimum detectable effect against R `pwr.anova.test` and `pwr.t.test` for 2, 3 and 4 levels; Cohen's exercise, 0.51 |
| Fraction choice and resolution | (in `r_values.json`) | FrF2's catalogue of minimum-aberration designs (Chen, Sun and Wu, 1993) | runs, resolution and word-length pattern of the fraction built for 4 to 11 factors at Resolution III, IV and V; and (`frf2_catalogue.json`) for 4 to 32 factors at Resolution III to VII up to 128 runs |
| Plackett-Burman aliasing | (in `r_values.json`) | the 12-run design's known +-1/3 correlation of each main effect with every 2FI not containing it, checked with DoE.base `pb(12)` | the alias report's correlations |
| Definitive screening designs | (in `daewr_dsd.json`) | Jones and Nachtsheim (2011), *J. Quality Technology* 43(1), 1-15, as stored in daewr's `DefScreen` | for 4, 6, 8 and 10 factors the design is theirs (the same runs once factors are relabelled, signs switched and runs reordered); for every factor count from 3 to 50, main effects orthogonal to each other and to every squared and two-factor-interaction column (`tests/test_definitive_screening.py`) |
| The command line | `montgomery_ex6_2_filtration` | as above | `doe generate` then `doe analyze`: the printed ANOVA table and main effects |

The data for the Montgomery examples are as transcribed in the
MontgomeryDAE R package (E. Hassler, version 10.1, for the 10th edition).

### NIST StRD: correct digits

The log relative error (the number of correct significant digits) of
doehelper's between-treatment SS, and what the suite requires:

| Data set | Difficulty | doehelper | required | R `lm` |
|----------|------------|-----------|----------|--------|
| SiRstv | lower | 14.0 | 12 | 12.8 |
| SmLs01 | lower | 15.0 | 13 | 15.0 |
| SmLs04 | average | 10.1 | 9 | 10.1 |
| SmLs07 | higher | 4.0 | 3.5 | 4.0 |
| AtmWtAg | average | 10.2 | 9.5 | 9.5 |

SmLs07's responses are 1e12 plus a tenth or so; a double holds such a
number to about 1e-4, so no double-precision program gets more than about
four digits of its sums of squares.

## Where doehelper differs from the books

Each of these is a convention: the numbers agree once it is allowed for,
and the tests check them that way.

- **Three-factor and higher interactions are Lack of Fit.** doehelper's
  ANOVA model has the main effects and the two-factor interactions (and
  squares where there are three levels). In a replicated 2^3 the ABC
  interaction Montgomery lists (Example 6.1: SS 126.56, F 0.06) is
  doehelper's Lack of Fit row, with the same SS and F; in an unreplicated
  2^4 the 3- and 4-factor interactions are its pooled Error (5 df), which
  is the R fit `y ~ (A+B+C+D)^2`.
- **Effects listed.** `doe analyze` lists main effects and two-factor
  interactions; it does not list three-factor and higher interactions.
- **Stationary-point eigenvalues are the Hessian's.** doehelper reports
  the eigenvalues of the Hessian of the fitted surface (the HTML report
  says so), which are twice the lambda_i of the canonical form
  y = y_s + sum lambda_i w_i^2 that Montgomery and R's `canonical()`
  print: Example 11.2's -1.41 and -0.96 are doehelper's -2.83 and -1.93.
  The classification (maximum, minimum, saddle, ridge) is the same.
- **The stationary point's natural units are rounded like the factor.**
  A factor whose levels are whole numbers is reported at whole numbers:
  Example 11.2's 86.95 min and 176.53 degrees are shown as 87 and 177. The
  coded location is not rounded.
- **Block coefficients are deviations.** In a blocked response surface
  doehelper codes the blocks as deviations from their mean; R's `rsm`
  gives block 2's shift from block 1, which with two blocks is twice the
  doehelper coefficient (with the opposite sign convention). The factor
  coefficients are the same.
- **Minimum detectable effect is solved more tightly than pwr's.** pwr
  solves for the effect size with `uniroot`'s default tolerance (about
  1e-4); doehelper's MDE gives power 0.8 to 1e-6, so the two agree to
  about 1e-4 relative.
- **The fraction is minimum aberration.** doehelper builds each
  fractional factorial from FrF2's catalogue (`catlg`, Chen, Sun and Wu
  1993 to 32 runs; Block and Mee 2005 and Xu 2009 beyond), stored in
  `doe/data/ma_catalogue.json` by `tests/reference/r/ma_catalogue.R`: for
  every request from 4 to 11 factors at Resolution III, IV and V, and from
  4 to 32 factors at Resolution III to VII up to 128 runs
  (`tests/reference/frf2_catalogue.json`), the fraction has the
  catalogue's runs and word-length pattern, and its generators are the
  catalogue's (the 5-factor, 8-run fraction is Montgomery's D = AB,
  E = AC). Where the
  catalogue has no design for a run size and number of factors (more than
  80 factors in 256 runs, for example), doehelper falls back to its own
  search and constructions, which reach the highest resolution but not
  always minimum aberration. (Before 0.8.10 the 9- and 10-factor
  Resolution IV fractions in 32 runs had 10 and 16 words of length four,
  against the catalogue's 6 and 10.)
- **Definitive screening designs are conference-matrix designs.**
  doehelper builds a DSD as C, -C and a centre run from a conference
  matrix C (Paley's construction, or the doubling of an antisymmetric
  one), so its main effects are exactly orthogonal to each other and to
  the second-order terms: 2m + 1 runs for an even number of factors m,
  2m + 3 for an odd m (the matrix of order m + 1 with a column dropped,
  Xiao, Lin and Bai 2012). Jones and Nachtsheim's designs for an odd m
  and for 12 factors came from a computer search and have 2m + 1 runs
  but slightly correlated main effects, so doehelper's differ there. Where
  doehelper cannot build a conference matrix of the order needed (22 and
  34 do not exist; 36 and 46 need other constructions), it uses the next
  order it can: 21 and 22 factors take 49 runs, 33 to 36 take 77 and 45
  and 46 take 97. A two-level categorical factor cannot sit at 0 (Jones
  and Nachtsheim 2013, *J. Quality Technology* 45(2), 121-129): in its
  column the 0 of each fold-over pair becomes +1 in C and -1 in -C, and
  the centre run becomes two, with the categorical factors at +1 in one
  and -1 in the other. Every main effect stays orthogonal to every squared
  and two-factor-interaction column; a categorical main effect is then
  slightly correlated with the others (|r| = 0.26 with 3 or 4 factors,
  0.17 with 5 or 6, 0.13 with 7 or 8).
- **Power is for the least favourable arrangement.** `doe power` and the
  achieved-power table take a difference delta between two level means and
  give the power for the arrangement of means that is hardest to detect
  (two means delta apart, the rest at their midpoint), the bound
  Montgomery derives in Section 3.7.1. A power for a particular set of
  means (Example 3.1's 575, 600, 650, 675) is not something doehelper
  computes.

## What this validation changed

- **Split-plot blocks.** With `block_count` above 1, the split-plot ANOVA
  now has a `Block` row in the whole-plot stratum, and Whole-Plot Error is
  what is left between whole plots of the same level in the same block.
  Before, the blocks' SS was part of Whole-Plot Error: on Montgomery's
  tensile-strength data (Section 14.4) the pulp test was F = 3.38 on
  (2, 6) df, p = 0.10, where the book and R give F = 7.08 on (2, 4) df,
  p = 0.049.
- **ANOVA accuracy with a large offset.** The sums of squares are now
  computed from the deviations of the responses from their mean, which
  changes nothing for ordinary data but keeps a large common offset from
  costing digits: on NIST's SmLs07 the between-treatment SS went from 3.0
  to 4.0 correct digits, as many as R gets.

## Regenerating the R values

The R values only need regenerating when a data set or a reference is
added. From the repository root, with Docker:

```bash
docker run --rm -v "$PWD/tests/reference:/ref" rocker/r-ver:4.4 bash -c '
  apt-get update -qq && apt-get install -y -qq libgmp-dev libglpk-dev >/dev/null &&
  Rscript -e "install.packages(c(\"jsonlite\",\"rsm\",\"pwr\",\"FrF2\",\"DoE.base\"),
              repos=\"https://cloud.r-project.org\")" >/dev/null &&
  Rscript /ref/r/reference.R /ref'
```

The file records the R and package versions it was made with
(`generated_by`).

The minimum-aberration catalogue doehelper ships (`doe/data/ma_catalogue.json`)
and its reference word-length patterns (`tests/reference/frf2_catalogue.json`)
come from FrF2's `catlg`, written by a second script; it was made with FrF2
2.3.5:

```bash
docker run --rm -v "$PWD:/repo" rocker/r-ver:4.4 bash -c '
  apt-get update -qq && apt-get install -y -qq libgmp-dev libglpk-dev >/dev/null &&
  Rscript -e "install.packages(c(\"jsonlite\",\"FrF2\"),
              repos=\"https://cloud.r-project.org\")" >/dev/null &&
  Rscript /repo/tests/reference/r/ma_catalogue.R /repo'
```

The published definitive screening designs (`tests/reference/daewr_dsd.json`)
come from daewr's `DefScreen`, made with daewr 1.2.11. The script is read
from standard input and the JSON written to standard output, so nothing is
mounted:

```bash
docker run --rm -i rocker/r-ver:4.4 bash -c '
  Rscript -e "install.packages(c(\"jsonlite\",\"daewr\"),
              repos=\"https://cloud.r-project.org\")" >/dev/null 2>&1 &&
  cat > /tmp/dsd.R && Rscript /tmp/dsd.R' \
  < tests/reference/r/dsd.R > tests/reference/daewr_dsd.json
```

## Mutation testing of the statistical core (DOE-032)

Line coverage says which lines the tests run, not whether they check what
those lines compute. Mutation testing asks the second question: it makes one
small change to the code at a time (a `+` for a `-`, `<=` for `<`, a constant
off by one, an argument dropped) and runs the tests that reach it. A change
the tests notice is *killed*; one they do not is a *survivor*, and either the
change makes no difference (an *equivalent* mutant) or the tests are not
checking that line's result.

DOE-032 ran [mutmut](https://github.com/boxed/mutmut) over the eight modules
that compute the statistics, then added tests with hand-worked values for the
survivors and fixed the faults they pointed to.

### How to rerun it

mutmut is a development dependency (Python 3.10 and later) and is configured
in `pyproject.toml` (`[tool.mutmut]`). It is **not** run in CI: the whole run
is about 13,000 mutants and takes hours. Run it one module at a time, with at
most half the machine's CPUs:

```bash
pip install -e ".[dev]"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MPLBACKEND=Agg
mutmut run --max-children 5 "doe.power.*"      # one module; 5 = half of 10 CPUs
mutmut results --all true > mutmut-results.txt  # every mutant and its status
mutmut show doe.power.x_achieved_power__mutmut_12   # one mutant's diff
```

The modules are `analysis`, `rsm`, `power`, `aliasing`, `design`,
`optimize`, `adaptive` and `mixture`. To count one module's results:

```bash
grep "^ *doe\.power\." mutmut-results.txt | awk '{print $2}' | sort | uniq -c
```

mutmut works in a `mutants/` copy of the tree (ignored by git). It reruns a
mutant only when its function or the tests change.

### Scores

The score is the share of mutants killed (a timeout counts as killed: the
mutant made the tests hang). *Before* is the suite and code of 0.8.8, every
mutant run. *After* is DOE-032's tests and fixes, run before the branch took
in 0.8.9 to 0.8.14: all of `design` again (its code changed), and in the
other modules every mutant the before run did not kill (adding tests cannot
revive a killed one).

| Module | Mutants before | Score before | Mutants after | Killed after | Survived after | Not run after | Score after (of those run) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 3760 | 62.7% | 3760 | 2472 | 314 | 974 | 88.7% |
| `rsm` | 2277 | 77.4% | 2277 | 2007 | 201 | 69 | 90.9% |
| `power` | 470 | 87.7% | 470 | 445 | 25 | 0 | 94.7% |
| `aliasing` | 472 | 83.7% | 472 | 417 | 17 | 38 | 96.1% |
| `design` | 2276 | 78.3% | 2285 | 1692 | 271 | 322 | 86.2% |
| `optimize` | 1646 | 65.1% | 1646 | 1315 | 331 | 0 | 79.9% |
| `adaptive` | 1834 | 76.3% | 1834 | 1534 | 300 | 0 | 83.6% |
| `mixture` | 436 | 80.0% | 436 | 401 | 35 | 0 | 92.0% |
| **all eight** | 13171 | 72.4% | 13180 | 10283 | 1494 | 1403 | 87.3% |

*Not run* are mutants whose after result is missing: the tree was being
merged with 0.8.14 while they ran, so their tests failed to collect and
mutmut marked them suspicious; there was no time for another pass. All of
them outside `design` survived the before run; most are in the plotting
functions (`plot_diagnostics`, `plot_rsm_surface`, `plot_normal_effects`,
...), `analyze` and `generate_design`. Counting them as survivors, the
after score is 10,283 of 13,180, 78.0% (72.4% before). `design` has 9 more
mutants after because its Taguchi and fold-over code grew; the mutants of
DOE-032's own conference-matrix helpers are left out, because 0.8.12's
`doe/conference.py` (not one of the eight modules) replaced them in the
merge.

### Faults found

Each fault is fixed in 0.8.15 with a test that fails on the old code:

- **A-efficiency** (`evaluate_design`, shown by `doe info`) was
  `p / trace((X'X)^-1)`, a number that grew with the run count (8.0 for a
  2^3 factorial whose D and G read 100%). It is now the percentage
  `100 p / (n trace((X'X)^-1))`: 100% for an orthogonal two-level design.
- **Taguchi** judged an orthogonal array by its largest level, so in a mixed
  array (L18 is 6^1 3^6) a factor with 4 to 6 levels could land in a 3-level
  column and never reach its other levels. Each factor now gets a column
  with enough levels (`_taguchi_columns`), and the smallest array where that
  works is used.
- **Fold-over** (`doe augment --type fold_over`) turned every setting that
  was not the low level into the low level, so a centre run became a
  corner. It now mirrors each setting about the middle of the range
  (`_fold_level`).
- **A Latin hypercube of one sample** failed with a numpy error: the maximin
  criterion needs two points, so it is not asked for with one.
- **Definitive screening** was an identity matrix with random signs: its
  main effects were correlated. DOE-032 found it and built the design from
  Paley conference matrices; 0.8.12 (DOE-038) fixed the same fault with
  `doe/conference.py`, which this release keeps. DOE-032's tests of the
  design (orthogonality, the three centre settings per factor, the fold-over)
  run against it.

### The survivors that are left

`docs/mutation-survivors.txt` lists every survivor of the after run,
grouped by function, with the reason the function's survivors are left.
Of the 1,494:

- **Presentation** (266): `export_csv`, the printed notes of the response
  surface and of the constrained mixture optimum. The mutants change text,
  titles or layout, not a computed value.
- **Search** (346): the adaptive strategies, the Gaussian-process proposal,
  the D-optimal exchanges, the Latin hypercube and the response-surface
  and simplex optimisers. Their mutants change seeds, start points,
  candidate counts, iteration limits and tie-breaks; the tests pin the
  optimum each search reaches, which these do not move.
- **Equivalent** (362): the smaller groups, from the triage of the before
  run's survivors. The kinds:
    - run and block ids set by a generator that `_apply_blocks` or
      `_randomize_run_order` then overwrites;
    - `getattr` defaults for attributes that always exist, `dtype=float`
      or `None`, the arguments of `typing.cast`, `float("INF")`;
    - model-type strings other than `"quadratic"`, which is the only one
      `_build_design_matrix` treats specially;
    - a positive rescaling of an objective (`2.0` or `-2.0` for `1.0` /
      `-1.0`), and the seeds and start points of local searches;
    - `uniform(-1, size)` where `size` is 1, and `>=` for `>` at ties of
      measure zero;
    - an affine recoding, or another reference level, in
      `_anova_model_terms`: a sequential sum of squares depends only on the
      span a term adds;
    - in `_sequential_fit`, a first-pass change the second pass undoes, and
      its tolerance constants;
    - the direction signs of the pattern search, which tries both;
    - `n_columns - 2` in `_d_optimal` (2k always dominates) and
      `len(candidates) < n_runs` (the same set either way);
    - `max_iters` of 100 or 101, `combinations(range(4), 5)` (empty either
      way), a loop over `j` that a symmetric matrix makes redundant;
    - Taguchi's array list, which is sorted by run count, so the first
      array that fits is also the smallest;
    - the run order passed to the stationary-point step (the fit keeps it),
      `has_blocks >= 1` for a single block key, a pure-error `len >= 1`
      (a singleton adds nothing), and `clamp=None` where `False` is meant.
- **Open** (520): `optimize.multi_objective` (191), `recommend` (60),
  `_multi_objective_mixture` (44), `_recommend_mixture`, `model_quality`
  and `adaptive.plan_next_batch` mix printed report text with values, and
  their survivors were not triaged one by one. The values the tests pin
  are killed; the rest are left for a follow-up ticket.
