# Contributing to DOE Helper

Thank you for your interest in contributing to the Design of Experiments (DOE) Helper tool! This document provides guidelines and instructions for contributing.

## Code of Conduct

Please review our [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) before contributing. We are committed to providing a welcoming and inclusive environment for all contributors.

## The contributor licence agreement

This project is under the licence in its `LICENSE` file, and may also be
offered under commercial licences. So that a contribution can be offered
both ways, every pull request needs its author's agreement to the
[contributor licence agreement](CLA.md). You keep the copyright in your
work. Agree by leaving this line in the pull request's description (the
template has it):

> I have read CLA.md and agree to it for this contribution and my later ones.

Once is enough: it covers your later pull requests too. A pull request
without it is not merged. If you contribute for an employer, check first
that they allow it.

## Getting Started

### Development Setup

1. **Clone the repository**
   ```bash
   git clone https://github.com/MartinGallagher-code/design_of_experiments.git
   cd design_of_experiments
   ```

2. **Install in development mode with dependencies**
   ```bash
   pip install -e ".[dev]"
   ```

3. **Install pre-commit hooks**
   ```bash
   pip install pre-commit
   pre-commit install
   ```

   Pre-commit hooks run automatically on every commit and check for:
   - Trailing whitespace and line ending issues
   - YAML/TOML/JSON validity
   - Python syntax errors (compileall)
   - Code linting (ruff)

### Running Tests

Run the full test suite:
```bash
pytest tests/ -v
```

With coverage:
```bash
pytest tests/ --cov=doe --cov-report=html --cov-report=term-missing
```

Open `htmlcov/index.html` to view coverage details.

### Property and differential tests

`tests/test_differential_stats.py` and `tests/test_design_properties.py` use
[hypothesis](https://hypothesis.readthedocs.io/) to generate designs (full
and fractional factorials, central composite, Box-Behnken, D-optimal,
mixtures, split plots, with blocks, centre points, replicated and missing
runs) and responses, and check doehelper's least-squares fits, ANOVA sums
of squares, residuals, R², adjusted R², lack of fit, Scheffé fits and power
against statsmodels, numpy and scipy, and properties every design must have
(sums of squares add to the total, coded values round-trip, a fraction
reaches its resolution in the fewest runs, a seeded run order repeats,
every run is within the factors' ranges and the constraints).
`tests/strategies.py` holds the generators. hypothesis and statsmodels are
test-only dependencies, in the `dev` extra.

`tests/conftest.py` loads the `doe` profile: `derandomize=True` (the
examples come from a fixed seed, so CI and every local run see the same
ones) and 100 examples per test, about ten seconds in all. For a longer,
random search before a release:

```bash
HYPOTHESIS_PROFILE=thorough pytest tests/test_differential_stats.py tests/test_design_properties.py
```

When one of them finds a disagreement, either fix doehelper (with a
regression test of the concrete case, as `tests/test_differential_regressions.py`
does) or, if doehelper's answer is the intended convention, say so in the
test's docstring and assert the convention.

### Code Style

This project enforces code quality through:

- **Linting**: `ruff check doe tests` (also runs in pre-commit)
- **Type checking**: `mypy doe --strict` (Python 3.12 in CI)
- **Formatting**: Follow PEP 8; ruff auto-fixes many issues with `ruff check --fix`

Pre-commit hooks automatically run ruff on each commit. If a check fails:
1. Fix the issues locally
2. Stage the changes again
3. Commit

## Feature freeze until 1.0

doehelper is at its release candidate, 1.0.0rc1, and its features are
frozen until 1.0.0 is released. Until then only fixes go in: a fault in
what doehelper already does, a wrong or unclear message, a docs error, a
test, or a CI or packaging fix. A new command, option, design, strategy,
output or config key waits until after 1.0 (a feature request is still
welcome as an issue). Each fix moves the version to the next release
candidate (1.0.0rc2, rc3, ...), not to a patch number; 1.0.0 itself is the
last release candidate with nothing changed but its number. What blocks
1.0 and what can wait for 1.0.1 is in
[docs/release-checklist.md](docs/release-checklist.md).

## Reporting Bugs

Found a bug? Please create an issue using the [bug report template](https://github.com/MartinGallagher-code/design_of_experiments/issues/new?template=bug_report.md).

Include:
- Your Python version and OS
- Steps to reproduce the issue
- Expected vs actual behavior
- A minimal reproducible example (if possible)
- Relevant output or error messages

## Suggesting Features

Have an idea? Please create an issue using the [feature request template](https://github.com/MartinGallagher-code/design_of_experiments/issues/new?template=feature_request.md).

Describe:
- The problem you're trying to solve
- Your proposed solution
- Alternative approaches you've considered
- Any additional context

## Pull Request Process

1. **Create a branch** from main using the naming convention `<type>/<description>`:
   ```bash
   git checkout -b fix/issue-title
   git checkout -b feature/new-capability
   git checkout -b docs/update-guides
   ```

2. **Make your changes** and commit with clear messages (see below)

3. **Move the version** in the same pull request, however small the change
   (see [Versioning](#versioning) below)

4. **Push to your fork** and open a pull request against `main`

5. **Fill out the PR template** with:
   - Link to related issue(s)
   - Description of changes
   - Type of change (bug fix, feature, refactor, docs)
   - Testing performed
   - Confirmation that tests pass and coverage doesn't decrease
   - The contributor licence agreement line, left in place (see
     [The contributor licence agreement](#the-contributor-licence-agreement))

6. **Address review feedback** — maintainers will review and may request changes

7. **Merge** — Once approved, the PR will be merged to main. Merging publishes
   it: the new version is tagged, released on GitHub and uploaded to PyPI
   (see [docs/releasing.md](docs/releasing.md))

### Versioning

Every pull request moves the version, whatever it changes: code, tests, docs
or CI. Dependabot's pull requests included.

- **Patch** (0.0.X) for fixes, docs, tests and CI; **minor** (0.X.0) for
  anything new a user can use; **major** (X.0.0) only when something that
  worked stops working the way it did. Until 1.0.0 is out, a fix moves the
  release candidate instead (1.0.0rc1 to 1.0.0rc2: see
  [Feature freeze until 1.0](#feature-freeze-until-10)).
- Write the new version in all three places: `pyproject.toml`,
  `doe/__init__.py`, and `CITATION.cff` (with its `date-released`).
- Add a `## [X.Y.Z] — YYYY-MM-DD` section at the top of `CHANGELOG.md` for it.
  There is no `[Unreleased]` section to add to.
- `bash tests/check_version.sh origin/main` checks all of that before you
  push; CI's **version** job runs the same check and fails a pull request whose
  version is not greater than its base branch's. If `main` moves while your
  pull request is open, rebase and bump again.

### Commit Message Conventions

Write clear, descriptive commit messages:

- **Prefix with a type**: `fix:`, `feat:`, `docs:`, `refactor:`, `test:`, `chore:`
- **Use imperative mood**: "Add feature" not "Added feature"
- **Keep first line under 50 characters**
- **Add detailed explanation in body if needed**

Examples:
```
fix: handle empty response values in result parsing

Previously empty strings in JSON results would raise opaque
"could not convert string to float" errors. Now we provide
a file-pointing ValueError with context.

feat: add --filter-runs flag to exclude outliers from analysis

Closes #123

docs: add example of mixture design usage
```

## Development Workflow

### Making Changes

1. Create a branch for your work
2. Make changes and add tests
3. Run tests locally: `pytest tests/ -v`
4. Run code checks: `ruff check doe tests` and `mypy doe --strict`
5. Move the version and check it: `bash tests/check_version.sh origin/main`
6. Pre-commit hooks will run automatically on commit

### Testing Guidelines

- Add tests for any new functionality
- Maintain or improve code coverage
- Cover edge cases and error conditions
- Use descriptive test names

Example test:
```python
def test_load_config_with_missing_file():
    """Should raise FileNotFoundError for non-existent config."""
    with pytest.raises(FileNotFoundError):
        load_config("nonexistent.json")
```

### Documentation

- Update docstrings for public functions/classes
- Update [docs/](docs/) markdown files for user-facing changes
- Update [README.md](README.md) for major changes
- Add your change to [CHANGELOG.md](CHANGELOG.md), under the new version's own dated section (see [Versioning](#versioning))

## Design Considerations

When adding new features or designs:

1. **Backward compatibility**: Don't break existing APIs without discussion
2. **Dependencies**: Minimize new external dependencies; lazy-import where possible
3. **Performance**: Test with larger designs (100+ factors)
4. **Error messages**: Provide actionable feedback to users
5. **Documentation**: Include examples and edge case notes

## Security

Found a security vulnerability? Please **do not** open a public issue. Instead, see [SECURITY.md](SECURITY.md) for responsible disclosure.

## Questions?

- Check existing [issues](https://github.com/MartinGallagher-code/design_of_experiments/issues) and [discussions](https://github.com/MartinGallagher-code/design_of_experiments/discussions)
- Open a [discussion](https://github.com/MartinGallagher-code/design_of_experiments/discussions) for questions
- Reach out to the maintainer

## License

By contributing, you agree that your contributions will be licensed under the [GPL-3.0-or-later](LICENSE) license, and, under the [contributor licence agreement](CLA.md), that the maintainer may also offer them under commercial licences.

---

Thank you for contributing to DOE Helper! 🙏
