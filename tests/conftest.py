# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Shared test fixtures.

Every test runs with the working directory it started in left as it was:
a test that writes ``results/`` (the default ``out_directory``) or an
``adaptive_state*.json`` into the current directory, rather than a
temporary one, fails (shared_tools DOE-028, DOE-034).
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


# What a test must not leave in the directory it runs in: the default
# results directory, and the adaptive state next-batch writes (DOE-034).
_STRAY = ("results", "adaptive_state.json")


@pytest.fixture(autouse=True)
def _no_stray_results_dir():
    """Fail a test that creates ``./results`` or ``./adaptive_state*.json``
    in the directory it runs in."""
    start = os.getcwd()

    def stray() -> set[str]:
        return {name for name in os.listdir(start)
                if name in _STRAY or (name.startswith("adaptive_state_")
                                      and name.endswith(".json"))}
    before = stray()
    yield
    for name in sorted(stray() - before):
        pytest.fail(f"the test wrote '{os.path.join(start, name)}': "
                    "write into tmp_path instead")
