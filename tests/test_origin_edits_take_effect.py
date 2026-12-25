"""Origin 导入图上「点了没反应」的两处修改（样本里实测出来的）。

1. 锚在柱顶的折线逐点拖（`points_frac`）：改完又被 `follow_series_anchors` 放回柱顶，画面不变；
2. 带箭头头部的连线整条拖（`pos_frac`）：量包围盒时向没有 `get_renderer` 的 canvas 要渲染器，422。
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tavotto.engine import chartprofile, originchart, svgchart
from tavotto.svgcompose import compose_native_scene

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _renderer(name):
    source, chart, edits, _ = originchart.import_page((FIXTURES / name).read_bytes(), ENGINE)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))

    def render(patches=()):
        result = svgchart.scaffold_fragment(
            chart["model"],
            dict(view_box=view, w_pt=view[2], h_pt=view[3]),
            patches=[*edits, *patches],
            legend=chart["binding"].get("legend", []),
            render_profile=chartprofile.NATIVE_PROFILE,
        )
        assert not result.get("warnings"), result["warnings"]
        return {e["gid"]: e for e in result["manifest"]["elements"]}

    return render


@pytest.mark.usefixtures("point_density_reader")
@pytest.mark.parametrize(
    ("sample", "gid", "prop", "points"),
    [
        ("3DConLine.opju", "axes_0.lines_1", "points_frac", True),
        ("TerDensity.opju", "axes_0.lines_2", "pos_frac", False),
    ],
)
def test_moving_the_line_moves_it(sample, gid, prop, points):
    render = _renderer(sample)
    element = render()[gid]
    before = element["line_points"]
    left, top, _, height = element["bbox"]  # pos_frac 是包围盒左下角（自上而下的分数）
    shift = (0.05, -0.05)
    value = (
        [v for x, y in before for v in (x + shift[0], y + shift[1])]
        if points
        else [left + shift[0], top + height + shift[1]]
    )
    after = render([{"gid": gid, "prop": prop, "value": value}])[gid]["line_points"]
    for (x0, y0), (x1, y1) in zip(before, after, strict=True):
        assert (x1 - x0, y1 - y0) == pytest.approx(shift, abs=0.005)


@pytest.mark.parametrize(
    ("sample", "gid", "value"),
    [
        # 区域要盖到中心点上面去
        ("ErrorRectangle.opju", "axes_0.fill_0", 4),
        # 页面上另有一处源图与原生次序不同；改的是没画出来的按钮文字 / 画出来的曲线
        ("TimeSeriesExplorer.opju", "fig.texts_5", 6),
        ("TimeSeriesExplorer.opju", "axes_0.lines_0", 9),
    ],
)
def test_restacking_composes(sample, gid, value):
    source, chart, edits, _ = originchart.import_page((FIXTURES / sample).read_bytes(), ENGINE)
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    frame = dict(view_box=view, w_pt=view[2], h_pt=view[3])
    result = svgchart.scaffold_fragment(
        chart["model"],
        frame,
        patches=[*edits, {"gid": gid, "prop": "zorder", "value": value}],
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )
    combined = compose_native_scene(source, chart["binding"], result, chart["model"])
    assert combined["composition"]["limitations"] == []
