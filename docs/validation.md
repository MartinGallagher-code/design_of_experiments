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

## Mutation testing of the statistical core (DOE-032, DOE-040)

Line coverage says which lines the tests run, not whether they check what
those lines compute. Mutation testing asks the second question: it makes one
small change to the code at a time (a `+` for a `-`, `<=` for `<`, a constant
off by one, an argument dropped) and runs the tests that reach it. A change
the tests notice is *killed*; one they do not is a *survivor*, and either the
change makes no difference (an *equivalent* mutant) or the tests are not
checking that line's result.

DOE-032 ran [mutmut](https://github.com/boxed/mutmut) over the eight modules
that compute the statistics, then added tests with hand-worked values for the
survivors and fixed the faults they pointed to. DOE-040 ran it again from
scratch on 0.8.15's code, added tests for the report functions DOE-032 had
left open, fixed the fault they found and triaged every survivor.

### How to rerun it

mutmut is a development dependency (Python 3.10 and later) and is configured
in `pyproject.toml` (`[tool.mutmut]`). It is **not** run in CI: the whole run
is about 13,400 mutants and takes many hours on a laptop. Run it one module
at a time, with at most half the machine's CPUs, from a fresh `mutants/`
directory:

```bash
pip install -e ".[dev]"
rm -rf mutants
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MPLBACKEND=Agg
mutmut run --max-children 5 "doe.power.*"      # one module; 5 = half of 10 CPUs
mutmut results --all true > mutmut-results.txt  # every mutant and its status
mutmut show doe.power.x_achieved_power__mutmut_12   # one mutant's diff
```

The thread variables matter: without them numpy's BLAS threads crash the
first test pass on macOS. Do not merge, rebase or switch branches in the
tree while mutmut runs: a test file that changes under it fails to collect,
and every mutant tested meanwhile is marked suspicious.

The modules are `analysis`, `rsm`, `power`, `aliasing`, `design`,
`optimize`, `adaptive` and `mixture`. To count one module's results:

```bash
grep "^ *doe\.power\." mutmut-results.txt | awk '{print $2}' | sort | uniq -c
```

mutmut works in a `mutants/` copy of the tree (ignored by git). It reruns a
mutant only when its function or the tests change; naming mutants on the
command line (`mutmut run "doe.optimize.x_recommend__mutmut_*"`) reruns them
whatever their stored result.

`pyproject.toml` sets `process_isolation = "forkserver"`. With mutmut's
default, each mutant's tests run in a process forked from mutmut's main
process, which has already run the whole suite once and so holds its
leftovers: the minimum-aberration catalogue already read, the working
directory changed. In DOE-040's first pass that made 728 mutants
*suspicious* (each, run on its own, was killed) and let the catalogue
reader's mutants survive. Forked from a server that has only imported the
package, the workers start clean.

### Scores

The score is the share of mutants killed (a timeout counts as killed: the
mutant made the tests hang).

DOE-032: *before* is the suite and code of 0.8.8, every mutant run. *After*
is DOE-032's tests and fixes, run before the branch took in 0.8.9 to 0.8.14
(see the [0.8.15 changelog](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/CHANGELOG.md)).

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

DOE-040: a fresh `mutants/` directory on 0.8.15's code with DOE-040's tests
and fix. It ran in passes, in the time the ticket had: first the
functions DOE-032 left open and all of `optimize`, then every mutant that
had survived or come out suspicious there again with the newest tests (a
test added later cannot revive a killed mutant, so a kill stands), then
the mutants not yet run, smallest modules first.

| Module | Mutants | Killed | Survived | Not run | Score (of those run) |
|---|---:|---:|---:|---:|---:|
| `analysis` | 3696 | 694 | 268 | 2734 | 72.1% |
| `rsm` | 2383 | 821 | 112 | 1450 | 88.0% |
| `power` | 470 | 444 | 26 | 0 | 94.5% |
| `aliasing` | 472 | 443 | 29 | 0 | 93.9% |
| `design` | 2496 | 1642 | 229 | 625 | 87.8% |
| `optimize` | 1640 | 1491 | 149 | 0 | 90.9% |
| `adaptive` | 1834 | 1551 | 283 | 0 | 84.6% |
| `mixture` | 436 | 401 | 35 | 0 | 92.0% |
| **all eight** | 13427 | 7487 | 1131 | 4809 | 86.9% |

None is left suspicious; the 17 timeouts count as killed. `optimize` rose from DOE-032's 79.9% to 90.9%, every
mutant run: `multi_objective`'s survivors fell from 191 to 84,
`_multi_objective_mixture`'s from 44 to 9. `adaptive` rose from 83.6% to
84.6%. `analysis` reads low because the part that ran is mostly
`export_csv`, whose 237 survivors are all presentation.

**Not run: 4,809 mutants**, all in `analysis` (2,734), `rsm` (1,450) and
`design` (625); every mutant of the other five modules ran. The ticket's
time ran out before them. By function, the largest are `analyze` (454),
`plot_rsm_surface` (399), `_compute_anova` (286), `rsm._optimize_coded`
(285), `compute_cross_validation` (270), `plot_diagnostics` (249),
`fit_rsm` (190), `_compute_ordinal_trends` (187), `generate_design` (181),
`plot_normal_effects` (158), `rsm._optimize_levels` (153),
`_compute_main_effects` (143), `plot_half_normal_effects` (141),
`design._d_optimal` (138), `steepest_ascent` (129) and `_check_size` (124),
then 41 smaller functions. Their last results are DOE-032's, on older code
(most were killed there).
Finish the run with

```bash
mutmut run --max-children 5 "doe.analysis.*" "doe.rsm.*" "doe.design.*"
```

which runs only the mutants that have no result yet.

### Faults found

DOE-032's faults are fixed in 0.8.15 with a test that fails on the old code:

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

DOE-040's fault is fixed in 0.8.19 with a test that fails on 0.8.15:

- **`doe optimize --multi` with a response that has no data** searched no
  grid at all. The response was skipped for the observed runs, as the
  warning says, but every grid point was ruled out for lacking a
  prediction for it, so the recommendation silently fell back on the best
  observed run. The grid now skips it too, as the mixture version did.

### The survivors that are left

`docs/mutation-survivors.txt` lists every survivor of DOE-040's run,
grouped by function, with the category and the reason for that function's
survivors; each reason was written after reading every one of the
function's diffs. Of the 1,131:

- **Presentation** (254): `export_csv` (237), the state file's
  indentation, the wording of two notes and of the constrained mixture
  optimum and the mixture recommendation. The mutants change text, titles
  or layout, not a computed value.
- **Search** (300): the adaptive strategies, the Gaussian-process proposal
  and its candidate set, the D-optimal augment, the Latin hypercube, the
  constrained response-surface search, the simplex optimiser and the
  minimum-detectable-effect bisection. Their mutants change seeds, start
  points, candidate counts, iteration limits, tolerances and tie-breaks;
  the tests pin the result each search reaches, which these do not move.
- **Equivalent** (301): mutants that cannot change a result. The kinds:
    - run and block ids set by a generator that `_apply_blocks` or
      `_randomize_run_order` then overwrites;
    - `getattr` defaults for attributes that always exist, `dtype=float`
      or `None`, the arguments of `typing.cast`, `float("INF")`, `/` for
      `//` on an even product;
    - model-type strings other than `"quadratic"`, the only one
      `_build_design_matrix` treats specially, and response names used only
      in labels;
    - `<=` for `<` at ties of measure zero, and guards at 0 or 1 that the
      values never come near (column norms of `sqrt(n)`, a design's
      determinant);
    - on +-1 columns, `/` for `*`, a swapped sign coding, `< 1` for `< 0`;
    - a positive rescaling of an objective, or a desirability of 2 that is
      clipped to 1;
    - the catalogue's file name in upper case, which the case-insensitive
      macOS file system of the run still finds;
    - Taguchi's array list, sorted by run count, so the first array that
      fits is also the smallest.
- **Open** (276): test gaps left for a follow-up ticket, each named in the
  file: `optimize.multi_objective` (84) and `recommend` (34), whose
  remaining survivors are partly equivalent (cast arguments, model-type
  strings) and partly unchecked defaults and rare-branch messages;
  `rsm.compute_model_adequacy` (36: the outlier and Durbin-Watson
  thresholds), `optimize_surface` (24: the dictionaries of its early
  returns) and `characterize_stationary_point` (23: the no-quadratic return
  and the eigenvalue boundaries); `analysis._compute_split_plot_anova` (25:
  the row labels and 0-df guards) and `design.augment_design` (25: error
  wording and run ids); `adaptive.plan_next_batch` (18: the default
  directory, a message, strategy names whose misspelling falls to a
  strategy with the same runs in the tests), and 7 in the adaptive state
  file (`stop_reason` is not checked to survive a save and load, among
  them).
