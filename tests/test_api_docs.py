# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Every code example in docs/api.md runs (DOE-025).

The page's Python blocks are one script: they share their names and run in
order, from a directory holding the page's first JSON block as
``config.json``. Until 0.6.3 several of them did not run: ``analyze`` and
``generate_report`` were called without the design matrix they take first,
and ``fit_rsm`` was handed a dict with ``...`` in it.

Hermetic: everything is written under tmp_path.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

API_MD = Path(__file__).resolve().parent.parent / "docs" / "api.md"
_FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.MULTILINE | re.DOTALL)


def _blocks(lang: str) -> list[str]:
    return [body for tag, body in _FENCE.findall(API_MD.read_text()) if tag == lang]


def test_api_md_has_examples() -> None:
    assert len(_blocks("python")) >= 8
    assert len(_blocks("json")) == 1


def test_api_md_examples_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import matplotlib
    matplotlib.use("Agg")

    monkeypatch.chdir(tmp_path)
    config = json.loads(_blocks("json")[0])
    (tmp_path / "config.json").write_text(json.dumps(config))

    namespace: dict[str, object] = {"__name__": "api_md"}
    for i, block in enumerate(_blocks("python")):
        try:
            exec(compile(block, f"docs/api.md python block {i + 1}", "exec"), namespace)  # noqa: S102
        except Exception as e:  # pragma: no cover - the failure message is the point
            pytest.fail(f"docs/api.md python block {i + 1} failed: {type(e).__name__}: {e}\n{block}")

    # What the examples promise they produced.
    assert os.path.isfile(tmp_path / "report.html")
    assert namespace["report_path"] == "report.html"
    report = namespace["report"]
    assert "yield" in report.results_by_response  # type: ignore[attr-defined]
    # The page's analysis block prints achieved power; the CCD leaves error df.
    assert report.results_by_response["yield"].achieved_power is not None  # type: ignore[attr-defined]
    optimum = namespace["optimum"]
    assert set(optimum) >= {"optimal_settings", "predicted_value", "converged", "accepted", "reason"}  # type: ignore[arg-type]
    model = namespace["model"]
    from doe.rsm import RSMModel
    assert isinstance(model, RSMModel)
    legacy = namespace["legacy_generate"]
    from doe.config import load_config
    with pytest.warns(DeprecationWarning):
        legacy(load_config("config.json"))  # type: ignore[operator]


def test_api_md_strict_keys_example(tmp_path: Path) -> None:
    """The page loads with strict_keys=True; an unknown key is then an error."""
    from doe.config import load_config

    config = json.loads(_blocks("json")[0])
    config["settings"]["operaton"] = "full_factorial"
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError, match="operaton"):
        load_config(str(path), strict_keys=True)
