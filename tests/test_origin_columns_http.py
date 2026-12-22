"""Origin HTTP tests for column widths, stacks, anchors and fill patterns."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from test_chart_native_api import (
    NUMBER,
    _preview_on_white,
    _render,
    project as _native_project,
)

project = _native_project


def test_straight_column_hatches_remain_continuous_between_the_edges(project):
    import numpy as np

    client, _ = project
    data = (Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackColLine.opju").read_bytes()
    asset = client.post("/api/assets/import?name=columns.opju", data=data).get_json()
    file, panel = asset["id"], asset["imported_chart"]
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_0", prop="hatch", value="--"),
        dict(gid="axes_0.barseries_2", prop="hatch", value="||"),
    ]
    rendered = _render(client, panel["chart"], edits, file=file)
    page = ET.fromstring(rendered["svg"])
    _, _, w, h = map(float, page.get("viewBox").split())
    image = _preview_on_white(client, file, panel["chart"], edits, width=1600)
    red = np.asarray(image)[:, :, 0]
    scale_x, scale_y = red.shape[1] / w, red.shape[0] / h
    for group, horizontal in ((0, True), (2, False)):
        bar = page.find(f".//*[@id='axes_0.barseries_{group}.bar_0']/{{*}}path")
        pts = np.array([float(n) for n in NUMBER.findall(bar.get("d"))]).reshape(-1, 2)
        # Transposing lets the same scan measure a vertical or horizontal stroke.
        channel, along, across = red, scale_x, scale_y
        if not horizontal:
            pts, channel, along, across = pts[:, ::-1], red.T, scale_y, scale_x
        left, top = pts.min(axis=0)
        right = pts[:, 0].max()
        section = slice(round(left * along) + 5, round(right * along) - 5)
        # The middle-density native brush has 47 dots between lines at 600 dpi.
        pitch = 47 * 72 / 600
        y = round((top + 0.25 + 2 * pitch) * across)
        background = channel[round(y + pitch * across / 2), section]
        stroke = channel[y - 1 : y + 2, section].min(axis=0)
        assert len(stroke) > 30
        assert int(background.min()) - int(stroke.max()) > 15
        assert np.ptp(stroke) <= 1


def test_removed_column_fill_or_outline_survives_the_source_opacity(project):
    client, _ = project
    data = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()
    asset = client.post("/api/assets/import?name=columns.opju", data=data).get_json()
    file, panel = asset["id"], asset["imported_chart"]

    def styles(*edits):
        rendered = _render(client, panel["chart"], [*panel["overrides"], *edits], file=file)
        page = ET.fromstring(rendered["svg"])
        result = []
        for index in range(2):
            path = page.find(f".//*[@id='axes_0.barseries_0.bar_{index}']/{{*}}path")
            result.append(dict(item.split(": ") for item in path.get("style").split("; ")))
        return result

    source = styles()
    assert source[0]["fill"] != "none" and float(source[0]["fill-opacity"]) < 1
    for gid in ("axes_0.barseries_0", "axes_0.barseries_0.bar_0"):
        whole = gid.endswith("barseries_0")
        for index, style in enumerate(styles(dict(gid=gid, prop="facecolor", value="none"))):
            # An SVG path without a fill declaration paints black.
            expected = "none" if whole or index == 0 else source[index]["fill"]
            assert style.get("fill") == expected
        for index, style in enumerate(styles(dict(gid=gid, prop="edgecolor", value="none"))):
            assert style["fill"] == source[index]["fill"]
            assert ("stroke" not in style) == (whole or index == 0)
