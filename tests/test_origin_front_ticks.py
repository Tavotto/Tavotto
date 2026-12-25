"""瀑布图正面坐标轴按来源存的刻度长度画刻度、摆数字。"""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import chartmodel, chartprofile, originchart, originreplay, svgchart

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _page():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "2YsWaterfall3D.opju").read_bytes(), ENGINE, page="Graph1"
    )
    return source, chart, edits


def _number_x(chart, source, edits, text):
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    fragment = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )["fragment"].decode()
    found = re.findall(rf'<(?:\w+:)?text [^>]*? x="([0-9.]+)"[^>]*>{text}<', fragment)
    assert found
    return min(map(float, found))


def test_front_numbers_follow_the_stored_tick_length():
    source, chart, edits = _page()
    camera = chart["model"]["axes"][0]["depth_projection"]["camera"]
    assert camera["front_ticks"] == {"length": 8, "clearance": 14}
    chartmodel.validate_model(chart["model"])
    older = {
        **chart,
        "model": {**chart["model"], "axes": [dict(a) for a in chart["model"]["axes"]]},
    }
    plain = {k: v for k, v in camera.items() if k != "front_ticks"}
    older["model"]["axes"][0]["depth_projection"] = {"camera": plain} | {
        k: v for k, v in chart["model"]["axes"][0]["depth_projection"].items() if k != "camera"
    }
    # 左轴数字右端、右轴数字左端各离轴线一段：比旧画法远 4.5 磅左右。
    assert _number_x(older, source, edits, "4000") - _number_x(chart, source, edits, "4000") == (
        pytest.approx(5, abs=1)
    )
    assert _number_x(chart, source, edits, "140") - _number_x(older, source, edits, "140") == (
        pytest.approx(5, abs=1)
    )


def test_saved_charts_without_front_ticks_are_read_the_old_way():
    _, chart, _ = _page()
    options = originreplay.archive_options(chart, chart["model"])
    assert options["native_front_ticks"]
    del chart["model"]["axes"][0]["depth_projection"]["camera"]["front_ticks"]
    assert not originreplay.archive_options(chart, chart["model"])["native_front_ticks"]


def test_a_fresh_read_is_drawn_like_the_archived_chart():
    _, chart, _ = _page()
    projection = chart["model"]["axes"][0]["depth_projection"]
    older = {k: v for k, v in projection["camera"].items() if k != "front_ticks"}
    like = {
        **chart["model"],
        "axes": [
            {**chart["model"]["axes"][0], "depth_projection": {**projection, "camera": older}},
            *chart["model"]["axes"][1:],
        ],
    }
    drawn = originreplay.drawn_like(chart, like)["model"]["axes"][0]["depth_projection"]["camera"]
    assert drawn == older
    assert "front_ticks" in projection["camera"]


@pytest.mark.parametrize(
    ("sample", "page"), [("waterfallcolorfill", "Graph1"), ("waterfallinset", "Graph2")]
)
def test_waterfall_x_title_sits_close_to_its_tick_numbers(sample, page):
    data = (FIXTURES / (sample + ".opju")).read_bytes()
    _, chart, _, _ = originchart.import_page(data, ENGINE, page=page)
    policy = chart["model"]["axes"][0]["xlabel_tick_clearance"]
    assert policy["lift_em"] == 0.49
    chartmodel.validate_model(chart["model"])
    older = {k: v for k, v in policy.items() if k != "lift_em"}
    like = {**chart["model"], "axes": [dict(a) for a in chart["model"]["axes"]]}
    like["axes"][0]["xlabel_tick_clearance"] = older
    drawn = originreplay.drawn_like(chart, like)["model"]["axes"][0]
    assert drawn["xlabel_tick_clearance"] == older


def test_waterfall_depth_numbers_follow_the_stored_shift():
    data = (FIXTURES / "waterfallinset.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(data, ENGINE, page="Graph2")
    edges = chart["model"]["axes"][0]["depth_projection"]["edges"]
    assert edges["far"]["label_shift_em"] == [0.3, -0.15]
    assert "label_shift_em" not in edges["near"]
    chartmodel.validate_model(chart["model"])
    assert originreplay.archive_options(chart, chart["model"])["native_depth_label_shift"]
    older = {side: dict(edge) for side, edge in edges.items()}
    del older["far"]["label_shift_em"]
    like = {**chart["model"], "axes": [dict(a) for a in chart["model"]["axes"]]}
    projection = like["axes"][0]["depth_projection"]
    like["axes"][0]["depth_projection"] = {**projection, "edges": older}
    drawn = originreplay.drawn_like(chart, like)["model"]["axes"][0]["depth_projection"]
    assert drawn["edges"] == older
