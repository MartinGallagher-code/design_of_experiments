# The 1.0 release checklist

doehelper 1.0.0rc1 is the release candidate for 1.0.0: the version that
should become 1.0.0 unless something is found wrong with it. Its features
are frozen. Until 1.0.0 only fixes go in (see
[CONTRIBUTING.md](https://github.com/MartinGallagher-code/design_of_experiments/blob/main/CONTRIBUTING.md#feature-freeze-until-10)),
each one as the next release candidate (1.0.0rc2, rc3, ...). How a version
is made and published is in [Releasing](releasing.md) and
[Release Process](RELEASE.md); this page is what has to be true before the
last candidate becomes 1.0.0.

## Installing the release candidate

A release candidate is published to PyPI like any other version, but as a
pre-release: PyPI marks it so because its version has `rc` in it (PEP 440),
and its GitHub release is marked as a pre-release too (`release.yml` does
that for any version with `a`, `b`, `rc` or `dev` in it). pip skips
pre-releases unless asked for one, so `pip install doehelper` and
`pip install --upgrade doehelper` keep installing 0.9.3 and nobody gets the
candidate by accident. To get it:

```bash
pip install --pre doehelper==1.0.0rc1
doe --version          # doe 1.0.0rc1
```

(`doehelper==1.0.0rc1` alone is enough, since naming a pre-release
exactly allows it; `--pre` with no version gets the newest pre-release.)
To go back: `pip install doehelper==0.9.3`.

## The criteria for 1.0

The readiness plan (shared_tools tickets DOE-030 to DOE-041) set out what
1.0 means. Each line is met on the release candidate's own commit, with
nothing changed since but the version number:

| Criterion | Where it was done | Status at 1.0.0rc1 |
|---|---|---|
| The statistics match textbook examples, NIST's certified values and R | DOE-030: `tests/reference/`, [Validation](validation.md) | met; runs in CI on every pull request |
| Differential and property tests against statsmodels, numpy and scipy | DOE-031: `tests/test_differential_stats.py`, `tests/test_design_properties.py` | met; in CI |
| Mutation testing of the statistical core, with no open survivors | DOE-032 and DOE-040: 91.9% of 14,925 mutants killed; each of the 1,213 left recorded as equivalent, presentation or search in `docs/mutation-survivors.txt` | met |
| Every shipped template run end to end, and the config and CLI fuzzed, with no traceback | DOE-033: `tests/end_to_end.py`, `tests/test_fuzz.py` (a sample in every test job, all of it in CI's full-size job) | met |
| An adversarial review by fresh reviewers, every finding fixed | DOE-034: 63 confirmed findings (17 high, 31 medium, 15 low), each fixed with a test that failed before its fix (0.8.16 to 0.9.1) | met |
| CI green: Python 3.9 to 3.12, 100% coverage on 3.10 and up, ruff, mypy, bandit, reuse, pip-audit, the version check, the docs build | `.github/workflows/ci.yml` | met on this pull request |
| Feature freeze | DOE-035: this page, CONTRIBUTING.md | from 1.0.0rc1 |
| The doehelper book re-recorded against the release candidate, with no new fault found | DOE-035, in the books repository (`test.mjs`) | after 1.0.0rc1 is on PyPI |
| The owner has used the release candidate on one or two real experiments and found nothing that blocks 1.0 (below) | DOE-036 | after 1.0.0rc1 is on PyPI |
| The stability promise documented: semantic versioning from 1.0, and how something is deprecated before it is removed | DOE-036 | in the 1.0.0 pull request |

When every line is met, 1.0.0 is a pull request that changes the version to
`1.0.0` in the usual places, adds the stability promise, and opens
`CHANGELOG.md` with a `## [1.0.0]` section saying it is 1.0.0rc*N*
unchanged. The decision to merge it is the owner's (DOE-036).

## Trying the release candidate on a real experiment

The tests check what doehelper was written to do. A real experiment checks
whether that is what someone running one needs. One or two are enough:
ideally one you have already analysed some other way, so its answers can be
compared, and one new.

1. Install it in a fresh virtual environment, as above, and check
   `doe --version` says `doe 1.0.0rc1`.
2. Start from your own `config.json`, or from `doe init` (`doe init --list`
   shows the templates). Run `doe info --config config.json` and read what
   it says about the design: runs, resolution, aliases, power.
3. `doe generate --config config.json`, then run the experiment with the
   runner it writes, or enter results by hand with `doe record`. Check
   `doe status` along the way.
4. `doe analyze`, `doe optimize` and `doe report`. Read the numbers as a
   sceptic: do the effects, the ANOVA and the recommended settings agree
   with what you know about the process, or with your earlier analysis?
   Is every setting it recommends one you could actually use?
5. If the experiment goes on: `doe next-batch` or `doe augment`, run the
   new runs, and analyse again.
6. If you have them, re-run an old experiment's saved results with the
   release candidate and compare its output with 0.9.3's.

What counts as odd: a traceback, a wrong or implausible number, a message
that is unclear or points to the wrong fix, a recommendation you could not
set, a runner that runs the wrong settings, a result file lost or
overwritten, output that changed from 0.9.3 without the changelog saying
so, or anything the documentation says that doehelper does not do.

To report one, open an issue with the
[bug report template](https://github.com/MartinGallagher-code/design_of_experiments/issues/new?template=bug_report.md),
or tell Claude in a doehelper session, which opens a ticket. Include
`doe --version`, the config (or the smallest one that shows it), the
command, and what it printed. Result files can be left out if they are
private; say what kind of data they are.

## What blocks 1.0, and what can wait for 1.0.1

A fault blocks 1.0, and is fixed in the next release candidate, when it
could lead someone to a wrong conclusion or lose their work:

- a statistic that is wrong (it disagrees with a reference, with R or
  statsmodels, or with a hand calculation);
- a crash or traceback on input doehelper accepts, or one that should get a
  clean `Error:`;
- results lost, overwritten or attached to the wrong run; a runner that
  runs settings other than the design's;
- a recommendation that cannot be used (outside the factor's range, or
  breaking a constraint) without a word saying so;
- a documented behaviour that does not happen, where a user relying on it
  would go wrong;
- doehelper failing to install or run on a supported Python (3.9 to 3.12);
- a security problem (see SECURITY.md);
- a new fault found by the book's re-record.

These can wait for 1.0.1 (and are fixed then as patch releases, under the
usual rule that every change moves the version):

- the wording of a message or a page of documentation that is unclear but
  not wrong;
- the look of the HTML report or of a plot;
- speed, where the answer is right;
- tests and CI that add checks without finding a fault;
- the mutation survivors already recorded with their reasons.

A new feature waits for 1.1, whatever its size.
