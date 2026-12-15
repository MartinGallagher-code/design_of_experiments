# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""DOE-033: shipped templates, end to end (see tests/end_to_end.py).

The normal suite runs one template per design operation, between them
using every way of getting results (bash, Python and parallel runners and
'doe simulate') and building plots and the HTML report for two. With
``DOE_E2E_ALL=1`` it runs every template instead; the ``end-to-end`` CI
job runs them all with ``python tests/end_to_end.py``, several at a time.
"""

from __future__ import annotations

import os

import pytest

from tests.end_to_end import RESULT_MODES, jobs_for, run_template, template_names

#: One template per design operation in the shipped set.
SAMPLE = [
    "reactor_optimization",          # box_behnken
    "webapp_ab_testing",             # full_factorial
    "ml_hyperparameter_screening",   # fractional_factorial
    "database_performance_tuning",   # plackett_burman, constraints
    "material_formulation",          # latin_hypercube
    "distillation_column",           # central_composite
    "laser_cutting_parameters",      # definitive_screening
    "ceramic_glaze_firing",          # taguchi
    "pharmaceutical_tablet",         # d_optimal
    "concrete_admixture_blend",      # mixture_simplex_lattice
    "essential_oil_blend",           # mixture_simplex_centroid
]

if os.environ.get("DOE_E2E_ALL"):
    JOBS = jobs_for(template_names())
else:
    JOBS = [(name, RESULT_MODES[i % len(RESULT_MODES)], i < 2)
            for i, name in enumerate(SAMPLE)]


@pytest.mark.parametrize("name, mode, plots", JOBS, ids=[j[0] for j in JOBS])
def test_template_end_to_end(name, mode, plots, tmp_path):
    result = run_template(name, str(tmp_path), mode, plots)
    assert not result.failures, "\n".join(result.failures)
    assert result.commands >= 20


def test_sample_covers_every_operation_and_mode():
    import json
    from importlib.resources import files as pkg_files

    root = pkg_files("doe").joinpath("use_cases")
    ops = set()
    for entry in root.iterdir():
        if entry.joinpath("config.json").is_file():
            ops.add(json.loads(entry.joinpath("config.json").read_text())
                    ["settings"]["operation"])
    by_name = {}
    for entry in root.iterdir():
        head, _, tail = entry.name.partition("_")
        if entry.joinpath("config.json").is_file():
            by_name[tail] = json.loads(entry.joinpath("config.json").read_text())
    sample_ops = {by_name[n]["settings"]["operation"] for n in SAMPLE}
    assert sample_ops == ops
    assert {RESULT_MODES[i % len(RESULT_MODES)] for i in range(len(SAMPLE))} \
        == set(RESULT_MODES)
    assert len(template_names()) == len(by_name)
