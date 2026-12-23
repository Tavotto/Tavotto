"""Origin HTTP tests for axis typography, tick spacing, grids and line styles."""

from __future__ import annotations

from pathlib import Path

import pytest

from test_chart_native_api import (
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def _tick_text(view, axis):
    return [
        _values(item)["text"]
        for item in view["manifest"]["elements"]
        if item["gid"].startswith(f"axes_0.{axis}ticklabels_")
    ]


@pytest.mark.parametrize(
    "limits,expected",
    [
        ([1e-6, 0.01], ["1E-6", "1E-5", "1E-4", "0.001", "0.01"]),
        (
            [1e-6, 1e9],
            [
                "1E-6",
                "1E-5",
                "1E-4",
                "0.001",
                "0.01",
                "0.1",
                "1",
                "10",
                "100",
                "1000",
                "10000",
                "100000",
                "1000000",
                "1E7",
                "1E8",
                "1E9",
            ],
        ),
        ([1, 10], [str(i) for i in range(1, 11)]),
        ([0.034, 0.19], ["0.04", "0.06", "0.08", "0.1", "0.12", "0.14", "0.16", "0.18"]),
        ([1e4, 1e9], ["10000", "100000", "1000000", "1E7", "1E8", "1E9"]),
    ],
)
def test_origin_log_decades_reformat_when_the_user_changes_the_range(project, limits, expected):
    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    asset = client.post("/api/assets/import?name=log.opju", data=source).get_json()
    panel = asset["imported_chart"]
    patches = panel["overrides"] + [dict(gid="axes_0", prop="xlim", value=limits)]
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    assert [
        _values(item)["text"]
        for item in hot["manifest"]["elements"]
        if item["gid"].startswith("axes_0.xticklabels_")
    ] == expected
