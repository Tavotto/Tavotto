"""Ordinary tick groups backed by different generations of native axis records."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import read_origin_copy
from tavotto.engine import opju, originaxisstyle, originchart, originwrite
from test_chart_native_api import NS, project as native_project

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _read(raw, page):
    (_, _, [layer], stop), *_ = originchart.select_page(raw, page)
    return originaxisstyle.read(raw, layer, stop)


@pytest.mark.parametrize(
    "name,page,dim,version,size",
    [
        ("BarStyle", "Graph1", "y", 10, 16),
        ("gradbars", "Graph1", "y", 11, 16),
        ("WindVectorStick", "Graph1", "y", 13, 21),
        ("Climate", "Graph4", "x", 10, 23),
        ("TriContourNoLine", "Graph1", "y", 13, 23),
        ("DistributionArea", "Graph2", "x", 10, 34),
        ("ErrorRectangle", "Graph2", "y", 10, 34),
        ("RngLabelsHisto", "Graph1", "y", 13, 35),
    ],
)
def test_native_pen_insert_preserves_axis_version_display_and_other_edges(
    name, page, dim, version, size
):
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    original = _read(raw, page)
    key = (dim, "near")
    edge = original.edges[key]
    assert edge.version == bytes([version, 4])
    assert len(edge.membership) == size
    assert edge.value("major") == edge.value("minor") == originaxisstyle.AUTO
    assert edge.tick_ink("major") == originaxisstyle.INHERITED_INK

    # First insert just one colour. A subsequent save can grow the same
    # packet again without shifting a display setting or another edge.
    inks = {"major": bytes.fromhex("a9234501"), "minor": bytes.fromhex("17648301")}
    source = original
    for edits in (
        {"tick_inks": {"major": inks["major"]}},
        {"major": 1600, "minor": 900, "minor_length": 55, "tick_inks": {"minor": inks["minor"]}},
    ):
        span, packet = source.write(raw, {key: edits}, opju.encode_varint)
        raw = originwrite._assemble(raw, {span: packet})
        source = _read(raw, page)
        current = source.edges[key]
        assert current.version == edge.version
        assert current.suffix == edge.suffix
        assert current.tick_ink("major") == inks["major"]
        assert current.scalars.get(91) == edge.scalars.get(91)
        for other, previous in original.edges.items():
            if other != key:
                copied = source.edges[other]
                assert (
                    source.body[copied.start : copied.end]
                    == original.body[previous.start : previous.end]
                )
    assert current.tick_ink("minor") == inks["minor"]
    assert [current.value(prop) for prop in ("major", "minor", "minor_length")] == [1600, 900, 55]


@pytest.mark.parametrize("values", [b"", b"\x80", b"\x01", b"\x00\x00"])
def test_unresolved_short_control_is_not_a_writable_pen(values):
    mask = bytes(15) + b"\x01"
    assert originaxisstyle._compact_edge(b"\x0a\x04", mask, [120], values, 0, 1) is None


def _upload(client, raw, name, page):
    result = client.post(
        "/api/assets/import", query_string={"name": name + ".opju", "page": page}, data=raw
    )
    assert result.status_code == 201, result.json
    panel = result.json["imported_chart"]
    return dict(
        id=result.json["id"],
        chart=panel["chart"],
        chart_source=panel["chart_source"],
        patches=panel["overrides"],
        origin_source=panel["origin_source"],
    )


def _render(client, body):
    response = client.post("/api/engine/render", json={**body, "inline_svg": True})
    assert response.status_code == 200, response.json
    return response.json


def _save(client, body, hot):
    return client.post(
        "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
    )


@pytest.mark.parametrize(
    "name,page,dim,counts",
    [
        # Visible red major and blue minor segments in Viewer Copy Page.
        ("BarStyle", "Graph1", "y", (8, 8)),
        ("gradbars", "Graph1", "x", (8, 31)),
        ("HorBox", "Graph2", "y", (5, 0)),
        ("BoxHist", "Graph2", "y", (7, 0)),
        ("Gantt", "Graph1", "x", (6, 5)),
        ("RngLabelsHisto", "Graph1", "y", (5, 5)),
        ("TriContourNoLine", "Graph1", "y", (5, 5)),
    ],
)
def test_shared_tick_edits_match_native_visible_marks_and_replay(project, name, page, dim, counts):
    client, root = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _upload(client, raw, name, page)
    original = (root / body["id"]).read_bytes()
    gid = "axes_0." + dim + "ticks"
    axis = body["chart"]["model"]["axes"][0]
    assert axis["tick_marks"][dim + "_major"]["color"] == "spine"
    if name in ("HorBox", "BoxHist", "Gantt"):
        # Gantt's lower bound maps to the top edge. The first population
        # panel has a reversed X scale, putting the upper bound on the left.
        side = "bottom" if name == "Gantt" else "left"
        if name != "HorBox":
            body["patches"].append(dict(gid="axes_0", prop="spine_" + side, value=True))
        body["patches"].append(dict(gid="axes_0", prop="ticks_" + side, value=True))
    edits = dict(
        width=3.2,
        minor_width=1.8,
        mark_color="#A92345",
        minor_mark_color="#176483",
        minor_length=5.5,
    )
    body["patches"].extend(dict(gid=gid, prop=k, value=v) for k, v in edits.items())
    hot = _render(client, body)
    svg = ET.fromstring(hot["svg"])
    for colour, count in zip(("#a92345", "#176483"), counts, strict=True):
        assert sum(colour in use.get("style", "").lower() for use in svg.iter(NS + "use")) == count
    res = _save(client, body, hot)
    assert res.status_code == 201, res.json
    copy = read_origin_copy(res.json)
    cold = _upload(client, copy, name + "Reopened", page)
    model = cold["chart"]["model"]
    assert model["dataset"] == body["chart"]["model"]["dataset"]
    marks = model["axes"][0]["tick_marks"]
    for level, prefix in (("major", ""), ("minor", "minor_")):
        assert marks[dim + "_" + level]["color"].upper() == edits[prefix + "mark_color"]
        assert marks[dim + "_" + level]["width"] == edits[prefix + "width"]
    assert marks[dim + "_minor"]["length"] == 5.5
    assert _render(client, cold)["svg"] == hot["svg"]
    assert (root / body["id"]).read_bytes() == original


@pytest.mark.parametrize("name", ["BarStyle", "WindVectorStick", "YSharedDoubleX"])
def test_archived_tick_controls_upgrade_only_on_preview_and_retain_user_edits(
    project, monkeypatch, name
):
    client, root = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    with monkeypatch.context() as old:
        old.setattr(originaxisstyle, "_compact_edge", lambda *_: None)
        body = _upload(client, raw, name, "Graph1")
    original = (root / body["id"]).read_bytes()
    assert "width" not in body["chart"]["model"]["axes"][0]["tick_marks"]["y_major"]
    body["patches"].append(dict(gid="axes_0.yticks", prop="width", value=2.8))
    preview = _save(client, body, _render(client, body))
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_axis_layout"
    params = preview.json["params"]
    assert params["patches"] == []
    body.update(chart=params["chart"], chart_source=params["source"])
    axis = body["chart"]["model"]["axes"][0]
    assert axis["minor_tick_length_ratio"]["y"] == 0.5
    assert axis["tick_marks"]["x_major"]["width"] == 1.5
    assert axis["tick_marks"]["y_major"]["width"] == 1.5
    assert axis["tick_marks"]["y_major"]["color"] == "spine"
    hot = _render(client, body)
    res = _save(client, body, hot)
    assert res.status_code == 201, res.json
    copy = read_origin_copy(res.json)
    cold = _upload(client, copy, "Reopened", "Graph1")
    assert cold["chart"]["model"]["axes"][0]["tick_marks"]["y_major"]["width"] == 2.8
    assert _render(client, cold)["svg"] == hot["svg"]
    assert (root / body["id"]).read_bytes() == original


@pytest.mark.parametrize("name,page,side", [("Gantt", "Graph1", "top")])
def test_bound_tick_inks_follow_the_displayed_spine_after_axis_reversal(project, name, page, side):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _upload(client, raw, name, page)
    body["patches"].append(dict(gid="axes_0", prop=f"spine_{side}_color", value="#00BB32"))
    hot = _render(client, body)
    ticks = next(e for e in hot["manifest"]["elements"] if e["gid"] == "axes_0.xticks")
    inks = {
        f["prop"]: f["value"].upper()
        for f in ticks["editable"]
        if f["prop"] in ("mark_color", "minor_mark_color")
    }
    assert inks == {"mark_color": "#00BB32", "minor_mark_color": "#00BB32"}
    res = _save(client, body, hot)
    assert res.status_code == 201, res.json
    copy = read_origin_copy(res.json)
    cold = _upload(client, copy, "Reopened", page)
    marks = cold["chart"]["model"]["axes"][0]["tick_marks"]
    assert marks["x_major"]["color"] == marks["x_minor"]["color"] == "spine"
    assert _render(client, cold)["svg"] == hot["svg"]
