# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Shared test fixtures.

Every test runs with the working directory it started in left as it was:
a test that writes ``results/`` (the default ``out_directory``) into the
current directory, rather than a temporary one, fails (shared_tools
DOE-028).
"""

from __future__ import annotations

import os

import pytest
from hypothesis import HealthCheck, settings

# The property and differential tests (DOE-031) run the same examples on
# every machine: derandomize draws them from a fixed seed, so CI never
# meets an example a local run did not, and max_examples bounds the time.
settings.register_profile(
    "doe",
    derandomize=True,
    max_examples=100,
    deadline=None,
    print_blob=True,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)
# A longer, random search for local use: HYPOTHESIS_PROFILE=thorough.
settings.register_profile(
    "thorough",
    max_examples=1000,
    deadline=None,
    print_blob=True,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "doe"))


@pytest.fixture(autouse=True)
def _no_stray_results_dir():
    """Fail a test that creates ``./results`` in the directory it runs in."""
    before = os.path.exists("results")
    start = os.getcwd()
    yield
    path = os.path.join(start, "results")
    if not before and os.path.exists(path):
        pytest.fail(f"the test wrote '{path}': write into tmp_path instead")
