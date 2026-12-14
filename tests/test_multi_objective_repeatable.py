# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""`doe optimize --multi` on more than three factors samples its search grid
at random; the sample is seeded, so the same data give the same
recommendation every time (DOE-027)."""

import json
import os

import numpy as np

from doe.design import generate_design
from doe.models import DOEConfig, Factor, ResponseVar
from doe.optimize import multi_objective


def _study(tmp_path):
    cfg = DOEConfig(
        factors=[Factor(name=n, levels=["0", "10"], type="continuous") for n in "abcd"],
        fixed_factors={},
        responses=[ResponseVar(name="r1", optimize="maximize"),
                   ResponseVar(name="r2", optimize="minimize")],
        block_count=1,
        test_script="test.sh",
        operation="central_composite",
        processed_directory="",
        out_directory=str(tmp_path),
    )
    matrix = generate_design(cfg, seed=42)
    for run in matrix.runs:
        v = {k: float(x) for k, x in run.factor_values.items()}
        # Both optima lie inside the region, where only the grid looks.
        result = {"r1": 100 - (v["a"] - 6) ** 2 - (v["b"] - 4) ** 2,
                  "r2": (v["c"] - 3) ** 2 + (v["d"] - 7) ** 2}
        with open(os.path.join(tmp_path, f"run_{run.run_id}.json"), "w") as f:
            json.dump(result, f)
    return matrix, cfg


def test_multi_objective_sampled_grid_is_repeatable(tmp_path, capsys):
    matrix, cfg = _study(tmp_path)
    outputs = []
    for global_seed in (1, 2):
        np.random.seed(global_seed)  # the global state must not matter
        multi_objective(matrix, cfg, results_dir=str(tmp_path))
        outputs.append(capsys.readouterr().out)
    assert "Recommended settings:" in outputs[0]
    assert outputs[0] == outputs[1]
