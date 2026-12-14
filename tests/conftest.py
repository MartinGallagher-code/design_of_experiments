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


@pytest.fixture(autouse=True)
def _no_stray_results_dir():
    """Fail a test that creates ``./results`` in the directory it runs in."""
    before = os.path.exists("results")
    start = os.getcwd()
    yield
    path = os.path.join(start, "results")
    if not before and os.path.exists(path):
        pytest.fail(f"the test wrote '{path}': write into tmp_path instead")
