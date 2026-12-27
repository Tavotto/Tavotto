"""瀑布图躺在底面的标题：换行、逐段样式、背景框、转角都过同一个投影，选中框圈住的就是画面墨迹。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project

SOURCE = Path(__file__).parent / "fixtures/origin/originlab/waterfallcolorfill.opju"
# 页面上的深度轴标题：模型里是 note2，画面元素是 fig.texts_1。
GID, TEXT_ID = "fig.texts_1", "note2"


def _open(client, data=None, name="w"):
    response = client.post(
        f"/api/assets/import?name={name}.opju&page=Graph1", data=data or SOURCE.read_bytes()
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"], response.get_json()["imported_chart"]


def _group(svg, gid):
    """``<g id=gid>`` 连同子组的全文。"""
    start = svg.index(f'<g id="{gid}"')
    depth = 0
    for tag in re.finditer(r"<(/?)g\b[^>]*?(/?)>", svg[start:]):
        if tag.group(2):
            continue
        depth += -1 if tag.group(1) else 1
        if not depth:
            return svg[start : start + tag.end()]
    raise AssertionError(f"unclosed group {gid}")


def _ink(svg, gid):
    """组内全部路径坐标的外框（画布 pt，y 向下）；平面排版的 ``<text>`` 不该出现。"""
    group = _group(svg, gid)
    assert "<text" not in group
    values = [
        float(v)
        for d in re.findall(r'\sd="([^"]*)"', group)
        for v in re.findall(r"-?\d+(?:\.\d+)?", d)
    ]
    xs, ys = values[::2], values[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def _box(result, svg):
    width, height = map(float, re.search(r'viewBox="0 0 (\S+) (\S+)"', svg).groups())
    x, y, w, h = next(e["bbox"] for e in result["manifest"]["elements"] if e["gid"] == GID)
    return x * width, y * height, (x + w) * width, (y + h) * height


def _styled(chart):
    item = next(t for t in chart["model"]["texts"] if t["id"] == TEXT_ID)
    name = item["text"]
    item["runs"] = dict(
        lines=[[dict(text=name[:5]), dict(text=name[5:], underline=True, scale=0.7)]],
        color="#000000",
        follow=False,
    )


@pytest.mark.parametrize(
    "case, edits",
    [
        ("plain", {}),
        ("two_lines", {"text": "Depth title\nsecond line"}),
        ("styled_runs", {}),
        (
            "background",
            {
                "bbox_visible": True,
                "bbox_facecolor": "#ffcc00",
                "bbox_edgecolor": "none",
                "bbox_pad": 0.6,
            },
        ),
        ("turned_two_lines", {"text": "Depth title\nsecond line", "rotation": 30}),
        (
            "everything",
            {
                "text": "Depth\ntitle",
                "bbox_visible": True,
                "bbox_edgecolor": "none",
                "rotation": 40,
            },
        ),
    ],
)
def test_the_selection_box_is_the_ink_on_the_floor(project, case, edits):
    client, _ = project
    asset, imported = _open(client)
    chart = imported["chart"]
    if case == "styled_runs":
        _styled(chart)
    patches = imported["overrides"] + [dict(gid=GID, prop=k, value=v) for k, v in edits.items()]
    result = _render(client, chart, patches, file=asset)
    assert result["svg"].count(f'<g id="{GID}"') == 1
    ink, box = _ink(result["svg"], GID), _box(result, result["svg"])
    # 外框按贝塞尔控制点量，比曲线本身略大。
    assert ink == pytest.approx(box, abs=1.0)
    if "bbox_visible" in edits:
        # 原生 Origin 2027 的底框是套住斜字的正矩形：四个角只有两个 x、两个 y。
        rect = re.search(r'<path d="([^"]*)"[^>]*style="fill: #', _group(result["svg"], GID))
        values = re.findall(r"-?\d+(?:\.\d+)?", rect.group(1))
        assert len(set(values[::2])) == len(set(values[1::2])) == 2


def test_a_background_on_the_floor_title_survives_a_saved_copy(project):
    client, _ = project
    asset, imported = _open(client)
    chart = imported["chart"]
    edits = imported["overrides"] + [
        dict(gid=GID, prop="bbox_visible", value=True),
        dict(gid=GID, prop="bbox_facecolor", value="#ffcc00"),
    ]
    hot = _render(client, chart, edits, file=asset)
    assert "fill: #ffcc00" in _group(hot["svg"], GID)
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    again, reopened = _open(client, read_origin_copy(saved.get_json()), "again")
    cold = _render(client, reopened["chart"], reopened["overrides"], file=again)
    assert "fill: #ffcc00" in _group(cold["svg"], GID)
    assert _box(cold, cold["svg"]) == pytest.approx(_box(hot, hot["svg"]), abs=0.5)


@pytest.mark.parametrize("text", ["Depth title\nsecond line", "Depth\na much longer line\nthree"])
def test_a_floor_title_of_several_lines_is_written(project, text):
    client, _ = project
    asset, imported = _open(client)
    chart = imported["chart"]
    edits = imported["overrides"] + [dict(gid=GID, prop="text", value=text)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    assert "not_saved" not in saved.get_json(), saved.get_json()["not_saved"]
    assert not saved.get_json().get("nothing_written")
    again, reopened = _open(client, read_origin_copy(saved.get_json()), "again")
    cold = _render(client, reopened["chart"], reopened["overrides"], file=again)
    element = next(e for e in cold["manifest"]["elements"] if e["gid"] == GID)
    assert {f["prop"]: f.get("value") for f in element["editable"]}["text"] == text
    assert _box(cold, cold["svg"]) == pytest.approx(_box(hot, hot["svg"]), abs=0.5)
