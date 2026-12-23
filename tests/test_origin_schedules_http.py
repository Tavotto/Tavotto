"""Origin HTTP tests for calendar selections, arrows and task schedules."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from test_chart_native_api import (
    NS,
    _render,
    project as _native_project,
)

project = _native_project


def test_arrow_row_labels_follow_the_tick_arm_across_directions_and_fonts(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/arrow.opju").read_bytes()
    imported = client.post("/api/assets/import?name=labels.opju", data=raw)
    assert imported.status_code == 201, imported.get_json()
    asset = imported.get_json()
    panel = asset["imported_chart"]
    # The Viewer EMF stores the start and all character advances of each text run.
    # Their sum gives the right-aligned anchor, independently of local font choice.
    for direction, length, fontsize, visible, native_end in (
        ("out", 8, 18, True, 1035),
        ("out", 8, 30, True, 1035),
        ("out", 3, 18, True, 1108),
        ("out", 12, 18, True, 977),
        ("in", 8, 30, True, 1077),
        ("in", 12, 18, True, 1039),
        ("inout", 8, 18, True, 1094),
        ("out", 12, 18, False, 1039),
    ):
        patches = [
            *panel["overrides"],
            dict(gid="axes_0.yticks", prop="direction", value=direction),
            dict(gid="axes_0.yticks", prop="length", value=length),
            dict(gid="axes_0.yticks", prop="fontsize", value=fontsize),
            dict(gid="axes_0", prop="ticks_left", value=visible),
        ]
        page = _render(client, panel["chart"], patches, file=asset["id"])
        labels = [
            node
            for group in ET.fromstring(page["svg"]).iter()
            if group.get("id", "").startswith("axes_0.yticklabels_")
            for node in group.findall(NS + "text")
        ]
        assert len(labels) == 15
        assert all(
            float(node.get("x")) == pytest.approx(native_end * 0.12, abs=0.061) for node in labels
        )


def test_date_midpoints_follow_the_edited_interval_and_undo():
    from matplotlib.figure import Figure

    from tavotto.engine import chartcalendar, tickmodel

    ax = Figure().subplots()
    ax.set_xlim(0, 42)
    policy = dict(unix_day=0, interval="days", label="mdy", step_days=21, midpoint=True)
    chartcalendar.install(ax.xaxis, policy)
    cfg = tickmodel.tick_cfg(ax, "x")
    for step, expected in ((14, [7, 21, 35]), (None, [10.5, 31.5])):
        cfg.update(major_mode="step" if step else None, major_step=step)
        tickmodel.apply_tick_model(ax, "x")
        assert list(ax.xaxis.get_minorticklocs()) == expected
