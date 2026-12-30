"""Shared colour scale edits compared with Origin Viewer page geometry."""

import hashlib
import json
import math
import struct
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import noted_origin_copy, read_origin_copy
from tavotto import app
from tavotto.engine import chartmodel, opju, originchart, originscaleaxis, originwrite
from test_chart_native_api import (
    NS,
    NUMBER,
    _native_graph_preview,
    _render,
    project as native_project,
)

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
UNIT = 72 / 600


def _import(client, raw, page="Graph1", *, reused_id=None):
    result = client.post("/api/assets/import?name=scale.opju&page=" + page, data=raw)
    assert result.status_code == (200 if reused_id else 201), result.json
    if reused_id:
        assert result.json["reused"] and result.json["id"] == reused_id
    panel = result.json["imported_chart"]
    assert panel["origin_source"]["sha256"] == hashlib.sha256(raw).hexdigest()
    return dict(
        id=result.json["id"],
        chart=panel["chart"],
        patches=panel["overrides"],
        origin_source=panel["origin_source"],
    )


def _save(client, body):
    hot = _render(client, body["chart"], body["patches"], file=body["id"])
    res = client.post(
        "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
    )
    return hot, res


def _copy(response):
    assert response.status_code == 201, response.json
    return read_origin_copy(response.json)


@pytest.mark.parametrize(
    ("name", "page"), [("HeatmapGroup", "Graph1"), ("PeriodicTable", "Graph1")]
)
def test_outline_color_changes_only_the_scale_frame_and_survives_hiding(project, name, page):
    client, _ = project
    path = FIXTURES / (name + ".opju")
    raw = path.read_bytes()
    panel = _import(client, raw, page)
    gid = "axes_1.colorbar"
    ink = "#B33F65"

    def scale(body):
        series = next(s for s in body["chart"]["model"]["series"] if s.get("cbar_node"))
        return chartmodel.series_color_scale(series)

    def settings(data):
        fields = {}
        originchart.import_page(data, panel["chart"]["model"]["engine"], page=page, fields=fields)
        (begin, end), _, _ = next(
            field for (_, prop), field in fields.items() if prop == "outline_visible"
        )
        return opju.lz4_object(data, begin, end, limit=8192)

    old = scale(panel)
    assert old["colorbar_style"]["outline_visible"]
    before = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    patches = [*panel["patches"], dict(gid=gid, prop="outline_color", value=ink)]
    hot, response = _save(client, {**panel, "patches": patches})
    frame = next(el for el in hot["manifest"]["elements"] if el["gid"] == gid)
    color = next(field for field in frame["editable"] if field["prop"] == "outline_color")
    assert color["type"] == "color" and color["value"].upper() == ink
    assert color["value_original"].upper() == old["colorbar_style"]["outline_color"]
    assert ink.lower() in hot["svg"].lower() and ink.lower() not in before["svg"].lower()
    copy = _copy(response)
    original = settings(raw)
    assert settings(copy) == original[:40] + bytes.fromhex("b33f6501") + original[44:]
    saved = _import(client, copy, page)
    assert scale(saved) == {
        **old,
        "colorbar_style": {**old["colorbar_style"], "outline_color": ink},
    }
    assert saved["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert _render(client, saved["chart"], saved["patches"], file=saved["id"])["svg"] == hot["svg"]
    hidden = [*panel["patches"], dict(gid=gid, prop="outline_visible", value=False)]
    off, response = _save(client, {**panel, "patches": [*hidden, patches[-1]]})
    muted = _import(client, _copy(response), page)
    assert not scale(muted)["colorbar_style"]["outline_visible"]
    assert scale(muted)["colorbar_style"]["outline_color"] == ink
    assert ink.lower() not in off["svg"].lower()
    muted["patches"].append(dict(gid=gid, prop="outline_visible", value=True))
    restored, response = _save(client, muted)
    assert _copy(response) == copy
    assert restored["svg"] == hot["svg"]
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    ("name", "axis"),
    [("HeatmapGroup", "y"), ("PeriodicTable", "x"), ("csunburst", "y")],
)
def test_hidden_scale_row_can_be_shown_after_native_reopen(project, name, axis):
    client, _ = project
    path = FIXTURES / (name + ".opju")
    raw = path.read_bytes()
    body = _import(client, raw)
    gid = f"axes_1.{axis}ticks"
    hide = dict(gid=gid, prop="visible", value=False)

    def render(panel):
        return _render(client, panel["chart"], panel["patches"], file=panel["id"])

    def tick_text(frame):
        axes = ET.fromstring(frame["svg"]).find(f".//*[@id='axes_1.{axis}axis']")
        return [t.text for t in axes.iter(NS + "text")]

    def settings(data):
        fields = {}
        originchart.import_page(data, body["chart"]["model"]["engine"], fields=fields)
        span, _, _ = fields[gid, "visible"]
        return opju.lz4_object(data, *span, limit=8192)

    initial = render(body)
    assert tick_text(initial)
    hot, response = _save(client, {**body, "patches": [*body["patches"], hide]})
    saved = _copy(response)
    assert not tick_text(hot)
    assert _strip(initial["svg"], axis == "x") == _strip(hot["svg"], axis == "x")
    # The tick pen, the unseen edge and the counted format must survive unchanged.
    delta = [a ^ b for a, b in zip(settings(raw), settings(saved), strict=True) if a != b]
    assert delta == [8]  # bit 17 in the third seven-bit group
    cold = _import(client, saved)
    assert hide in cold["patches"]
    assert body["chart"]["model"]["dataset"] == cold["chart"]["model"]["dataset"]
    replay = render(cold)
    assert replay["svg"] == hot["svg"]
    row = next(e for e in replay["manifest"]["elements"] if e["gid"] == gid)
    assert {f["prop"]: f["value"] for f in row["editable"]} == {"visible": False}
    assert row["bbox"] == [0, 0, 0, 0] and row["geometry"]["paths"] == []
    # Both the explicit Show action and resetting an imported override use
    # the original side, even on the horizontal guide with two pen records.
    cold["patches"].remove(hide)
    if axis == "x":
        cold["patches"].append(dict(gid=gid, prop="visible", value=True))
    shown, response = _save(client, cold)
    assert shown["svg"] == initial["svg"]
    assert settings(_copy(response)) == settings(raw)
    assert path.read_bytes() == raw


def test_scale_hide_and_number_format_share_the_resized_edge(project):
    client, _ = project
    body = _import(client, (FIXTURES / "HeatmapGroup.opju").read_bytes())
    gid = "axes_1.yticks"
    body["patches"].extend(
        dict(gid=gid, prop=key, value=value)
        for key, value in (("format", "%.3f"), ("mark_color", "#893147"), ("color", "#006881"))
    )
    reference = _render(client, body["chart"], body["patches"], file=body["id"])
    assert ">0.010</text>" in reference["svg"]
    body["patches"].append(dict(gid=gid, prop="visible", value=False))
    _, response = _save(client, body)
    cold = _import(client, _copy(response))
    cold["patches"].append(dict(gid=gid, prop="visible", value=True))
    shown, response = _save(client, cold)
    _copy(response)
    assert shown["svg"] == reference["svg"]


def test_scale_visibility_rejects_ambiguous_sides_and_non_booleans():
    from dataclasses import replace

    raw = (FIXTURES / "ColormapLine.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, dict(tavotto="t", matplotlib="m", numpy="n"), fields=fields)
    span, edges, _ = fields["axes_1.yticks", "visible"]
    original = opju.lz4_object(raw, *span, limit=8192)
    body = bytearray(original)
    with pytest.raises(opju.OriginFormatError, match="label visibility"):
        originscaleaxis.write_edges(body, edges, {"visible": 1})
    left = edges["left"]
    both = dict(edges, left=replace(left, flags=left.flags | (1 << 17)))
    with pytest.raises(opju.OriginFormatError, match="label visibility"):
        originscaleaxis.write_edges(body, both, {"visible": False})
    assert body == original


def _strip(svg, horizontal):
    scale = ET.fromstring(svg).find(".//*[@id='axes_1.colorbar.solids']")
    points = [
        v
        for path in scale.iter(NS + "path")
        for v in list(map(float, NUMBER.findall(path.get("d"))))[int(horizontal) :: 2]
    ]
    return min(points), max(points)


@pytest.mark.parametrize(
    ("name", "page", "group", "size", "width", "bounds"),
    [
        # Near/far edges in the edited Copy Page metafiles at 600 dpi. The
        # horizontal worksheet colour scale grows upwards, the polar guide down.
        ("ColormapLine", "Graph1", "yticks", 16, 2.5, (5418, 5746)),
        ("HeatmapLabel", "Graph2", "yticks", 16.8, 2.1, (5173, 5433)),
        ("PeriodicTable", "Graph1", "xticks", 9, 2.5, (379, 508)),
        ("PolarHeatmap", "Graph1", "xticks", 16, None, (4405, 4700)),
    ],
)
def test_scale_size_and_pen_share_the_live_tick_group(
    project, name, page, group, size, width, bounds
):
    client, _ = project
    path = FIXTURES / (name + ".opju")
    raw = path.read_bytes()
    body = _import(client, raw, page)
    before = body["chart"]["model"]["dataset"]
    ticks = "axes_1." + group
    edits = [dict(gid="axes_1.colorbar", prop="tick_fontsize", value=size)]
    if width is not None:
        edits.extend(
            [
                dict(gid=ticks, prop="mark_color", value="#AC2834"),
                dict(gid=ticks, prop="width", value=width),
            ]
        )
    if name == "ColormapLine":
        edits.extend(
            [
                dict(gid=ticks, prop="length", value=10),
                dict(gid="axes_1.colorbar", prop="outline_width", value=1.5),
            ]
        )
    hot, res = _save(client, {**body, "patches": body["patches"] + edits})
    assert _strip(hot["svg"], group == "xticks") == pytest.approx(
        [i * UNIT for i in bounds], abs=1e-5
    )
    cold = _import(client, _copy(res), page)
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert hot["svg"] == replay["svg"]
    assert cold["chart"]["model"]["dataset"] == before
    assert edits[0] in cold["patches"]
    if width is not None:
        series = next(sr for sr in cold["chart"]["model"]["series"] if sr.get("cbar_node"))
        style = chartmodel.series_color_scale(series)["colorbar_style"]
        for edge in style["edges"].values():
            assert edge["width"] == width and edge["color"] == "#AC2834"
            if name == "ColormapLine":
                assert edge["length"] == 10 and style["outline_width"] == 1.5
    if name == "HeatmapLabel":
        # A second save through the tick group starts from the resized native object.
        cold["patches"].append(dict(gid=ticks, prop="fontsize", value=9.24))
        hot, res = _save(client, cold)
        assert _strip(hot["svg"], False) == pytest.approx([5173 * UNIT, 5316 * UNIT])
        again = _import(client, _copy(res), page)
        assert dict(gid="axes_1.colorbar", prop="tick_fontsize", value=9.24) in again["patches"]
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    ("name", "group", "length", "dual_bounds"),
    [
        ("ColormapLine", "yticks", 8, (5418, 5666)),
        ("PeriodicTable", "xticks", 3 * 72 / 70, (395, 495)),
        ("HeatmapGroup", "yticks", 8, (4711, 4959)),
        ("TriContourNoLine", "yticks", 8, (5209, 5499)),
    ],
)
def test_scale_tick_direction_preserves_total_length_and_hidden_edges(
    project, name, group, length, dual_bounds
):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _import(client, raw)

    def pens(panel):
        sr = next(sr for sr in panel["chart"]["model"]["series"] if sr.get("cbar_node"))
        return chartmodel.series_color_scale(sr)["colorbar_style"]["edges"]

    before = pens(body)
    source_id = body["id"]
    for direction in ("inout", "out"):
        body["patches"].append(dict(gid="axes_1." + group, prop="direction", value=direction))
        hot, res = _save(client, body)
        if direction == "inout":
            # Inspect the ink bounds measured in independent Copy Page records.
            # A visible left arm moves the strip with or without a layer anchor.
            assert _strip(hot["svg"], group == "xticks") == pytest.approx(
                [v * UNIT for v in dual_bounds], abs=1e-5
            )
        # Restoring all the original directions reuses the initial SVG asset.
        restored = all(
            not edge["visible"] or edge["direction"] == direction for edge in before.values()
        )
        body = _import(client, _copy(res), reused_id=source_id if restored else None)
        for side, edge in pens(body).items():
            assert edge["length"] == pytest.approx(length)
            assert edge == (
                {**before[side], "direction": direction} if edge["visible"] else before[side]
            )
        assert _render(client, body["chart"], body["patches"], file=body["id"])["svg"] == hot["svg"]


@pytest.mark.parametrize("implicit", [False, True])
def test_two_sided_tick_length_preview_uses_the_destination_direction(project, implicit):
    client, _ = project
    body = _import(client, (FIXTURES / "ColormapLine.opju").read_bytes())
    size = dict(gid="axes_1.yticks", prop="length", value=8.1)
    body["patches"].append(size)
    if implicit:
        # The previous single-arm length is stored in the file. No explicit
        # length override accompanies this direction edit.
        _, res = _save(client, body)
        body = _import(client, _copy(res))
    existing = set(app.project_export_dir().glob("*.opju"))
    body["patches"].append(dict(gid="axes_1.yticks", prop="direction", value="inout"))
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_scale_tick_length", res.json
    assert set(app.project_export_dir().glob("*.opju")) == existing
    assert res.json["params"]["patches"] == [{**size, "value": 8.2}]
    body["patches"].extend(res.json["params"]["patches"])
    hot, res = _save(client, body)
    cold = _import(client, _copy(res))
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_native_scale_preview_uses_the_effective_font_when_both_controls_are_set(project):
    client, _ = project
    body = _import(client, (FIXTURES / "ColormapLine.opju").read_bytes())
    body["patches"].extend(
        [
            dict(gid="axes_1.colorbar", prop="tick_fontsize", value=17.3),
            dict(gid="axes_1.yticks", prop="fontsize", value=10.2),
        ]
    )
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_font", res.json
    preview = res.json["params"]["patches"]
    assert preview == [dict(gid="axes_1.yticks", prop="fontsize", value=10)]
    body["patches"].extend(preview)
    hot, res = _save(client, body)
    cold = _import(client, _copy(res))
    assert dict(gid="axes_1.colorbar", prop="tick_fontsize", value=10) in cold["patches"]
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_native_scale_steps_require_a_preview_before_writing(project):
    client, _ = project
    path = FIXTURES / "HeatmapLabel.opju"
    raw = path.read_bytes()
    body = _import(client, raw, "Graph2")
    for gid, prop, value, code, expected in (
        ("axes_1.colorbar", "tick_fontsize", 15.3, "axis_font", 15.12),
        ("axes_1.yticks", "width", 1, "scale_tick_width", 0.9996),
    ):
        change = dict(gid=gid, prop=prop, value=value)
        _, res = _save(client, {**body, "patches": [*body["patches"], change]})
        assert res.status_code == 409 and res.json["code"] == "origin_copy_" + code, res.json
        patches = res.json["params"]["patches"]
        assert patches == [{**change, "value": expected}]
        assert not list(app.project_export_dir().glob("*.opju"))
        body["patches"] += patches
    hot, res = _save(client, body)
    cold = _import(client, _copy(res), "Graph2")
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    ("name", "unstyled"),
    [("PeriodicTable", False), ("HeatmapGroup", False), ("HeatmapGroup", True)],
)
def test_archived_scale_rebinds_without_overwriting_the_original(
    project, monkeypatch, name, unstyled
):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    # Simulate the previous importer before rendering, so the persisted SVG
    # also has the archived precision and layout.
    read = originchart.import_view

    def archived(*args, **kwargs):
        if unstyled:
            return read(*args, **{**kwargs, "native_colorbar_style": False})
        result = read(*args, **kwargs)
        spec = chartmodel.series_color_scale(result[1]["model"]["series"][0])
        if name == "HeatmapGroup":
            del spec["colorbar_decimal_places"], spec["colorbar_trim_zeros"]
        del spec["colorbar_style"]["label_cell"]
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        body = _import(client, raw)
    body["patches"].append(dict(gid="axes_1.colorbar", prop="tick_fontsize", value=9))
    old, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_layout", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    series = body["chart"]["model"]["series"][0]
    fields = res.json["params"]["scales"][series["id"]]
    chartmodel.series_color_scale(series).update(fields)
    hot, res = _save(client, body)
    horizontal = name == "PeriodicTable"
    assert _strip(old["svg"], horizontal) != _strip(hot["svg"], horizontal)
    if name == "HeatmapGroup":
        assert fields["colorbar_decimal_places"] == 3 and fields["colorbar_trim_zeros"] is True
        axis = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1.yaxis']")
        assert [t.text for t in axis.iter(NS + "text")] == [
            "-0.98",
            "-0.782",
            "-0.584",
            "-0.386",
            "-0.188",
            "0.01",
            "0.208",
            "0.406",
            "0.604",
            "0.802",
            "1",
        ]
    assert _copy(res) != raw


@pytest.mark.parametrize(
    ("name", "page", "caps", "ticks"),
    [("Climate", "Graph4", "both", (893, 3460)), ("csunburst", "Graph1", "max", (1511, 4079))],
)
def test_restore_end_swatches_without_rescaling_values(
    project, monkeypatch, name, page, caps, ticks
):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        result = read(*args, **kwargs)
        scale = chartmodel.series_color_scale(result[1]["model"]["series"][0])
        scale["colorbar_extend"] = "neither"
        scale["colorbar_style"]["label_cell"].pop("left_tick_scale", None)
        # Those panels also predate layer-relative placement of ring scales.
        scale["colorbar_style"].pop("layer_anchor", None)
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        body = _import(client, raw, page)
    body["patches"].append(dict(gid="axes_1.yticks", prop="mark_color", value="#AD2531"))
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_layout", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    series = body["chart"]["model"]["series"][0]
    fields = res.json["params"]["scales"][series["id"]]
    assert fields["colorbar_extend"] == caps
    scale = chartmodel.series_color_scale(series)
    scale.update(fields)
    hot, res = _save(client, body)
    # The numbered range excludes the extra swatches. Compare its upper
    # and lower edges with the two extreme tick positions in Viewer.
    assert _strip(hot["svg"], True) == pytest.approx([v * UNIT for v in ticks], abs=UNIT / 2)
    cold = _import(client, _copy(res), page)
    assert (
        chartmodel.series_color_scale(cold["chart"]["model"]["series"][0])["levels"]
        == scale["levels"]
    )
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


@pytest.mark.parametrize("value", [True, 0, -1, float("inf"), float("nan"), 65536])
def test_invalid_scale_units_cannot_reach_the_native_writer(value):
    for convert in (originscaleaxis.font_sizes, originscaleaxis.tick_widths):
        with pytest.raises(opju.OriginFormatError):
            convert(value, 1)


@pytest.mark.parametrize(
    ("name", "group", "size"), [("ColormapLine", "yticks", 16), ("PeriodicTable", "xticks", 9)]
)
def test_both_scale_colour_controls_write_the_displayed_font(project, name, group, size):
    client, _ = project
    path = FIXTURES / (name + ".opju")
    raw = path.read_bytes()
    body = _import(client, raw)
    ticks = "axes_1." + group
    original = body["chart"]["model"]["dataset"]
    for first in (True, False):
        face = (
            dict(fontfamily="Times New Roman", weight="bold", style="italic")
            if first
            else dict(fontfamily="Arial", weight="normal", style="normal")
        )
        ink = "#186A83" if first else "#C22856"
        # The tick group wins even when the broader broadcast comes last.
        if first:
            body["patches"].append(dict(gid=ticks, prop="color", value=ink))
        else:
            body["patches"].append(dict(gid="axes_1.colorbar", prop="tick_fontsize", value=size))
        body["patches"].append(
            dict(gid="axes_1.colorbar", prop="tick_color", value="#FA1020" if first else ink)
        )
        body["patches"].extend(dict(gid=ticks, prop=k, value=v) for k, v in face.items())
        if group == "yticks":
            body["patches"].append(dict(gid=ticks, prop="mark_color", value="#962182"))
        hot, res = _save(client, body)
        candidate = _copy(res)
        fields = {}
        originchart.import_page(
            candidate, {"tavotto": "test", "matplotlib": "test", "numpy": "test"}, fields=fields
        )
        span = fields[ticks, "weight"][0]
        settings = opju.lz4_object(candidate, *span, limit=8192)
        # Native split family words surround the separate size/rotation fields.
        assert settings[76:78] + settings[82:84] == bytes.fromhex(
            "696eb345" if first else "e96c2022"
        )
        assert settings[89] & 10 == (10 if first else 0)
        assert opju.color(settings, 92) == ink
        body = _import(client, candidate)
        assert body["chart"]["model"]["dataset"] == original
        assert dict(gid="axes_1.colorbar", prop="tick_color", value=ink) in body["patches"]
        if group == "yticks":
            spec = chartmodel.series_color_scale(body["chart"]["model"]["series"][0])
            assert spec["colorbar_style"]["edges"]["right"]["color"] == "#962182"
        replay = _render(client, body["chart"], body["patches"], file=body["id"])
        assert replay["svg"] == hot["svg"]
    assert path.read_bytes() == raw


def _scale_text(svg, gid):
    group = ET.fromstring(svg).find(f".//*[@id='axes_1.{gid}']")
    return [(t.text, float(t.get("x")), float(t.get("y"))) for t in group.iter(NS + "text")]


def test_colour_scale_title_rejects_foreign_expressions_and_invalid_offsets():
    from dataclasses import replace

    raw = (FIXTURES / "WindVectorStick.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, {"tavotto": "t", "matplotlib": "m", "numpy": "n"}, fields=fields)
    span, title, _ = fields["axes_1.title", "text"]
    assert title.displayed("Speed", reference="%(1R)") == "Speed"
    foreign = replace(title, text="%(?R,@LM)")
    with pytest.raises(opju.OriginFormatError, match="expression"):
        foreign.displayed("Speed", reference="%(1R)")
    settings = bytearray(opju.lz4_object(raw, *span, limit=8192))
    original = bytes(settings)
    for edits in (
        {"text": "%(1R)"},
        {"text": "$(data)"},
        {"offset_counts": None},
        {"offset_counts": [-32769, 0]},
        {"offset_counts": [0, 32768]},
    ):
        with pytest.raises(opju.OriginFormatError):
            title.write(settings, edits)
        assert settings == original
    title.write(settings, {"offset_counts": [-32768, 32767]})
    assert originscaleaxis.read_title(settings).offset_cells == [-3.2768, 3.2767]
    with pytest.raises(opju.OriginFormatError, match="worksheet"):
        foreign.displayed(None)
    # A v11 title can supply its own text even without a worksheet title.
    literal = replace(title, version=b"\x0b\x04", text=r"\f:g(Δ)A", mask=title.mask | 1 << 55)
    changed = bytearray(original)
    literal.write(changed, {"fontsize": 12})
    reopened = originscaleaxis.read_title(changed)
    assert reopened.displayed(None) == "ΔA" and reopened.text == literal.text
    with pytest.raises(opju.OriginFormatError, match="expression"):
        replace(reopened, text=r"\f:g(X)").displayed(None)


def test_end_labelled_title_tracks_its_own_font_and_keeps_the_worksheet_reference(project):
    client, _ = project
    path = FIXTURES / "WindVectorStick.opju"
    raw = path.read_bytes()
    body = _import(client, raw)
    spec = chartmodel.series_color_scale(body["chart"]["model"]["series"][0])
    title = spec["colorbar_style"]["title"]
    assert title["cell"]["offset"] == [0.2404, -0.2404]
    assert (title["fontfamily"], title["fontsize"]) == ("Arial", 14)
    before = _render(client, body["chart"], body["patches"], file=body["id"])
    # Origin Viewer Copy Page. Native text begins at the left of each run.
    # The SVG anchors the title at its centre, to within half a device unit.
    assert _scale_text(before["svg"], "xaxis") == [("0.03", 144.24, 78.36), ("3.66", 249.12, 78.36)]
    ((label, x, y),) = _scale_text(before["svg"], "title")
    assert label == "ws (mm/s)"
    assert (x, y) == pytest.approx((200.94, 60.6), abs=UNIT / 2 + 1e-6)
    body["patches"].extend(
        [
            dict(gid="axes_1.title", prop="fontsize", value=20),
            dict(gid="axes_1.title", prop="color", value="#BB3399"),
            dict(gid="axes_1.colorbar", prop="tick_fontsize", value=10),
        ]
    )
    hot, res = _save(client, body)
    assert _scale_text(hot["svg"], "title") == [(label, 202.56, 56.88)]
    copy = _copy(res)
    fields = {}
    originchart.import_page(copy, body["chart"]["model"]["engine"], fields=fields)
    saved = fields["axes_1.title", "text"][1]
    assert saved.text == "%(1R)" and saved.size == 400
    assert saved.offset_cells == title["cell"]["offset"]
    cold = _import(client, copy)
    assert cold["chart"]["model"]["dataset"] == body["chart"]["model"]["dataset"]
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    assert path.read_bytes() == raw


@pytest.mark.usefixtures("point_density_reader")
@pytest.mark.parametrize(
    ("name", "size", "page", "position", "literal"),
    [
        ("WindVectorStick", 16, (6049, 2749), (1615, 469), "Wind speed (mm/s)"),
        ("TriContourNoLine", 18, (6432, 4923), (5000, 401), None),
        ("flights", 16, (6432, 4923), (5426, 398), None),
        ("TerDensity", 18, (6432, 4923), (2871, 4559), "Density"),
    ],
)
def test_scale_title_drag_uses_the_final_mesh_and_the_edited_type_size(
    project, name, size, page, position, literal
):
    client, _ = project
    path = (FIXTURES.parent if name == "flights" else FIXTURES) / (name + ".opju")
    raw = path.read_bytes()
    panel = _import(client, raw)
    gid = "axes_1.title"
    panel["patches"].extend(
        [
            dict(
                gid=gid, prop="pos_frac", value=[n / d for n, d in zip(position, page, strict=True)]
            ),
            dict(gid=gid, prop="fontsize", value=size),
            dict(gid=gid, prop="color", value="#146473"),
            dict(gid="axes_1.colorbar", prop="outline_width", value=3),
        ]
    )
    if literal:
        panel["patches"].append(dict(gid=gid, prop="text", value=literal))
    hot, res = _save(client, panel)
    ((actual, x, y),) = _scale_text(hot["svg"], "title")
    if literal:
        assert actual == literal
    assert (x, y) == pytest.approx([unit * UNIT for unit in position], abs=1e-6)
    copy = _copy(res)
    fields = {}
    originchart.import_page(copy, panel["chart"]["model"]["engine"], fields=fields)
    title = fields[gid, "text"][1]
    assert title.text == (literal if literal else None if name == "flights" else "%(?R,@LM)")
    assert title.size == size * 20
    assert all(title.offset_cells)
    cold = _import(client, copy)
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    assert path.read_bytes() == raw


def test_scale_title_drag_previews_device_rounding_and_rejects_excessive_offsets(project):
    client, _ = project
    path = FIXTURES / "WindVectorStick.opju"
    raw = path.read_bytes()
    body = _import(client, raw)
    drag = dict(gid="axes_1.title", prop="pos_frac", value=[0.24523, 0.1437])
    body["patches"].append(drag)
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_title_position", res.json
    (nearest,) = res.json["params"]["patches"]
    assert nearest["value"] == pytest.approx([1483 / 6049, 395 / 2749])
    drag["value"] = [0.95, 395 / 2749]
    _, res = _save(client, body)
    noted_origin_copy(res, ("axes_1.title", "pos_frac", "unsupported"))
    assert not list(app.project_export_dir().glob("*.opju"))
    body["patches"].append(nearest)
    hot, res = _save(client, body)
    cold = _import(client, _copy(res))
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    assert path.read_bytes() == raw


def test_bubble_guide_uses_both_native_pens_and_preserves_the_size_key(project):
    client, _ = project
    path = FIXTURES / "MatrixBubble.opju"
    raw = path.read_bytes()
    body = _import(client, raw, "Graph2")
    model = body["chart"]["model"]
    scale = model["series"][0]["point_scale"]
    edges = scale["colorbar_style"]["edges"]
    assert edges["right"] == dict(
        direction="out", length=8, width=1, color="#000000", labels=True, visible=True
    )
    assert not edges["left"]["visible"]
    before = _render(client, body["chart"], body["patches"], file=body["id"])
    assert _scale_text(before["svg"], "yaxis")[-1][1] == pytest.approx(699, abs=0.3)
    body["patches"].extend(
        dict(gid="axes_1.yticks", prop=k, value=v)
        for k, v in dict(width=2, length=14, mark_color="#12AB45").items()
    )
    hot, res = _save(client, body)
    assert _scale_text(hot["svg"], "yaxis")[-1][1] == pytest.approx(705.12, abs=0.41)
    cold = _import(client, _copy(res), "Graph2")
    saved = cold["chart"]["model"]
    assert saved["dataset"] == model["dataset"]
    after = saved["series"][0]["point_scale"]
    assert after["size_key"] == scale["size_key"]
    for side, edge in after["colorbar_style"]["edges"].items():
        assert edge == dict(edges[side], length=14, width=2, color="#12AB45")
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    assert path.read_bytes() == raw


@pytest.mark.usefixtures("point_density_reader")
@pytest.mark.parametrize(
    ("name", "page"),
    [
        ("WindVectorStick", "Graph1"),
        ("TerDensity", "Graph1"),
        ("MatrixBubble", "Graph2"),
    ],
)
def test_archived_scale_text_and_pens_wait_for_the_layout_preview(project, monkeypatch, name, page):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        result = read(*args, **kwargs)
        spec = chartmodel.series_color_scale(result[1]["model"]["series"][0])
        style = spec["colorbar_style"]
        if name == "WindVectorStick":
            del style["title"], style["label_cell"]["center_end_labels"]
        elif name == "TerDensity":
            del style["title"]["cell"]
            style["title"]["gap"] = 2 * style["label_pad"] + style["outline_width"] / 2
        else:
            del style["edges"]
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        body = _import(client, raw, page)
    body["patches"].append(dict(gid="axes_1.colorbar", prop="outline_width", value=3))
    old, response = _save(client, body)
    assert response.status_code == 409 and response.json["code"] == "origin_copy_axis_layout", (
        response.json
    )
    assert not list(app.project_export_dir().glob("*.opju"))
    series = body["chart"]["model"]["series"][0]
    chartmodel.series_color_scale(series).update(response.json["params"]["scales"][series["id"]])
    hot, res = _save(client, body)
    assert hot["svg"] != old["svg"]
    cold = _import(client, _copy(res), page)
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_matrix_guide_keeps_the_inherited_title_until_edited(project):
    client, _ = project
    path = FIXTURES.parent / "flights.opju"
    raw = path.read_bytes()
    body = _import(client, raw)
    dataset = body["chart"]["model"]["dataset"]
    axis = body["chart"]["model"]["axes"][0]
    assert axis["mirrored_axis_pens"] == {
        dim: dict(source="near", tick_widths=["minor"]) for dim in "xy"
    }
    assert all(not mark["far"] for mark in axis["tick_marks"].values())
    for side in ("top", "right"):
        assert dict(gid="axes_0", prop="spine_" + side, value=True) in body["patches"]
    before = _render(client, body["chart"], body["patches"], file=body["id"])["svg"]
    assert _strip(before, False) == pytest.approx([5467 * UNIT, 5715 * UNIT])
    axis = ET.fromstring(before).find(".//*[@id='axes_1.yaxis']")
    assert [item.text for item in axis.iter(NS + "text")] == [
        "104.0",
        "190.3",
        "276.7",
        "363.0",
        "449.3",
        "535.7",
        "622.0",
    ]
    body["patches"].extend(
        [
            dict(gid="axes_1.title", prop="fontsize", value=16),
            dict(gid="axes_1.title", prop="color", value="#A17C25"),
            dict(gid="axes_0", prop="spine_bottom_color", value="#904126"),
            dict(gid="axes_0", prop="spine_left_linewidth", value=3),
            dict(gid="axes_1.colorbar", prop="tick_fontsize", value=16),
        ]
    )
    for text in (None, "Flight Count"):
        if text:
            body["patches"].append(dict(gid="axes_1.title", prop="text", value=text))
            body["patches"].append(dict(gid="axes_0", prop="spine_right", value=False))
        hot, res = _save(client, body)
        assert _strip(hot["svg"], False) == pytest.approx([5467 * UNIT, 5795 * UNIT])
        candidate = _copy(res)
        fields = {}
        originchart.import_page(
            candidate, {"tavotto": "test", "matplotlib": "test", "numpy": "test"}, fields=fields
        )
        title = fields["axes_1.title", "text"][1]
        assert title.text == text and title.size == 16 * 20
        body = _import(client, candidate)
        assert body["chart"]["model"]["dataset"] == dataset
        spec = body["chart"]["model"]["series"][0]["image_spec"]
        frame = {p["prop"]: p["value"] for p in body["patches"] if p["gid"] == "axes_0"}
        assert frame["spine_bottom_color"] == frame["spine_top_color"] == "#904126"
        assert frame["spine_left_linewidth"] == frame["spine_right_linewidth"] == 3
        assert frame["spine_right"] is (text is None)
        assert spec["colorbar_title"] == (text or "Passengers")
        assert spec["colorbar_style"]["title"]["color"] == "#A17C25"
        assert _render(client, body["chart"], body["patches"], file=body["id"])["svg"] == hot["svg"]
    assert path.read_bytes() == raw


def test_archived_relief_scale_recovers_both_native_edges_without_changing_terrain(
    project, monkeypatch
):
    client, _ = project
    raw = (FIXTURES / "RaisedReliefMap.opju").read_bytes()
    with monkeypatch.context() as mp:
        mp.setattr(originscaleaxis, "_read_edge", lambda *args: None)
        body = _import(client, raw)
    body["patches"].append(dict(gid="axes_0.xticks", prop="direction", value="in"))
    old, response = _save(client, body)
    assert response.status_code == 409 and response.json["code"] == "origin_copy_axis_layout", (
        response.json
    )
    assert not list(app.project_export_dir().glob("*.opju"))
    (preview,) = response.json["params"]["scales"].values()
    spec = body["chart"]["model"]["series"][0]["image_spec"]
    assert "edges" not in spec["colorbar_style"]
    assert "colorbar_decimal_places" not in spec and preview["colorbar_decimal_places"] == 0
    edges = preview["colorbar_style"]["edges"]
    assert edges["right"] == dict(
        visible=True, labels=True, direction="in", length=3, width=1, color="#000000"
    )
    assert edges["left"] == dict(edges["right"], labels=False)
    spec.update(preview)
    # Original 3D Copy Page rasters at six native label sizes. The right
    # outline moves with the font, leaving the left attachment fixed.
    cell = spec["colorbar_style"]["label_cell"]
    for size, pixels in ((8, 28), (10, 35), (12, 41), (16, 55), (20, 71), (24, 84)):
        width = chartmodel.colorbar_cell_dimensions(cell, size)[0]
        assert width * 1856 / 714.72 == pytest.approx(pixels, abs=2)
    edits = dict(direction="inout", length=8, width=1.5, mark_color="#BC168A")
    body["patches"].extend(dict(gid="axes_1.yticks", prop=k, value=v) for k, v in edits.items())
    hot, response = _save(client, body)
    # The 0b04 edges in Viewer 10.4 are centred at x=1632 and x=1667 on
    # its 1856 pixel page. The attachment remains at the outer left tip.
    assert _strip(hot["svg"], False) == pytest.approx(
        [1632 * 714.72 / 1856, 1667 * 714.72 / 1856], abs=0.4
    )
    assert old["svg"] != hot["svg"]
    cold = _import(client, _copy(response))
    series = cold["chart"]["model"]["series"][0]
    for side, edge in series["image_spec"]["colorbar_style"]["edges"].items():
        assert edge == dict(edges[side], direction="inout", length=8, width=1.5, color="#BC168A")
    assert cold["chart"]["model"]["dataset"] == body["chart"]["model"]["dataset"]
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_archived_matrix_scale_previews_its_new_layout_before_saving(project, monkeypatch):
    client, _ = project
    raw = (FIXTURES.parent / "flights.opju").read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        result = read(*args, **{**kwargs, "native_colorbar_style": False})
        del result[1]["model"]["axes"][0]["mirrored_axis_pens"]
        for p in result[2]:
            if p["prop"] in ("spine_top", "spine_right"):
                p["value"] = False
            if p["prop"] in ("spine_top_linewidth", "spine_right_linewidth"):
                p["value"] = 1.5
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        body = _import(client, raw)
    body["patches"].append(dict(gid="axes_1.yticks", prop="color", value="#186A83"))
    body["patches"].append(dict(gid="axes_0", prop="spine_bottom_linewidth", value=3))
    old, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_layout", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    preview = res.json["params"]
    assert {(p["gid"], p["prop"]): p["value"] for p in preview["patches"]} == {
        ("axes_1.colorbar", "tick_fontsize"): 12,
        ("axes_0", "spine_top"): True,
        ("axes_0", "spine_right"): True,
        ("axes_0", "spine_top_linewidth"): 3,
        ("axes_0", "spine_right_linewidth"): 2.2,
    }
    body.update(chart=preview["chart"], chart_source=preview["source"])
    body["patches"].extend(preview["patches"])
    hot = client.post("/api/engine/render", json={**body, "inline_svg": True})
    assert hot.status_code == 200, hot.json
    assert _strip(old["svg"], False) != _strip(hot.json["svg"], False)
    res = client.post(
        "/api/assets/origin-copy", json={**body, "chart_revision": hot.json["chart_revision"]}
    )
    cold = _import(client, _copy(res))
    assert (
        _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot.json["svg"]
    )


def test_archived_scale_bold_face_requires_preview_and_unknown_font_never_publishes(
    project, monkeypatch
):
    client, _ = project
    raw = (FIXTURES / "csunburst.opju").read_bytes()
    with monkeypatch.context() as mp:
        mp.setattr(originscaleaxis, "label_style", lambda _: {})
        body = _import(client, raw)
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_font", res.json
    assert res.json["params"]["patches"] == [dict(gid="axes_1.yticks", prop="weight", value="bold")]
    body["patches"].extend(res.json["params"]["patches"])
    unknown = dict(gid="axes_1.yticks", prop="fontfamily", value="DejaVu Sans")
    _, res = _save(client, {**body, "patches": [*body["patches"], unknown]})
    noted_origin_copy(res, ("axes_1.yticks", "fontfamily", "unsupported"))
    assert not list(app.project_export_dir().glob("*.opju"))
    hot, res = _save(client, body)
    _copy(res)
    group = next(e for e in hot["manifest"]["elements"] if e["gid"] == "axes_1.yticks")
    assert next(f["value"] for f in group["editable"] if f["prop"] == "weight") == "bold"


def test_scale_thickness_uses_the_matching_device_cell_when_the_family_changes(
    monkeypatch, tmp_path
):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from fontTools import ttLib

    from tavotto.engine import chartmanifest

    # A synthetic device table makes this independent of installed fonts.
    # The 12 pt Times New Roman control in Viewer spans 256 units at 600 dpi.
    vdmx = SimpleNamespace(
        ratRanges=[
            dict(yStartRatio=2, yEndRatio=2, xRatio=1, groupIndex=0),
            dict(yStartRatio=1, yEndRatio=1, xRatio=1, groupIndex=1),
        ],
        groups=[{100: (95, -32)}, {100: (92, -22)}],
    )
    monkeypatch.setattr(ttLib, "TTFont", lambda *a, **kw: nullcontext({"VDMX": vdmx}))
    cell = dict(unit_pt=UNIT, strip_percent=200, pad_percent=30)

    def measure(em):
        return chartmanifest._device_cell(tmp_path / "metric.ttf", 0, em)

    assert chartmodel.colorbar_cell_dimensions(cell, 12, measure=measure)[0] == pytest.approx(
        256 * UNIT
    )
    assert chartmodel.colorbar_cell_dimensions(cell, 12)[0] == pytest.approx(248 * UNIT)
    assert chartmanifest._device_cell(tmp_path / "metric.ttf", 0, 100, include_leading=False) == 114
    assert chartmodel.colorbar_cell_dimensions(
        cell, 16, measure=measure
    ) == chartmodel.colorbar_cell_dimensions(cell, 16)


def test_unknown_scale_records_are_not_offered_as_editable_font_fields():
    fields = {}
    raw = (FIXTURES / "ColormapLine.opju").read_bytes()
    originchart.import_page(
        raw, {"tavotto": "test", "matplotlib": "test", "numpy": "test"}, fields=fields
    )
    span = fields["axes_1.yticks", "weight"][0]
    body = bytearray(opju.lz4_object(raw, *span, limit=8192))
    body[76:78] = b"\xff\xff"
    assert "fontfamily" not in originscaleaxis.label_style(body)
    assert "weight" in originscaleaxis.label_style(body)
    body[60] ^= 1
    assert originscaleaxis.label_style(body) == {}


def _position(view):
    axis = next(el for el in view["manifest"]["elements"] if el["gid"] == "axes_1")
    return next(f["value"] for f in axis["editable"] if f["prop"] == "position")


def _rectangle(page, left, top, right, bottom):
    w, h = page
    return [left / w, 1 - bottom / h, (right - left) / w, (bottom - top) / h]


def _assert_attachment(copy, body, expected):
    # Reading only the cached annotation would miss a copy that looks correct
    # here but snaps back in Viewer. Check both independent native records.
    fields = {}
    originchart.import_page(
        copy, body["chart"]["model"]["engine"], fields=fields, page=body["origin_source"]["page"]
    )
    (a, z), placement, _ = fields["axes_1", "position"]
    header = opju.sparse(copy[a:z], 0, 41)
    cache = struct.unpack_from("<4h", header, 3)
    length, base = opju.varint(copy, z + 2)
    attachment = opju.sparse(copy[base : base + length], 0, 30)
    fw, fh = struct.unpack_from("<II", attachment, 22)
    assert struct.unpack_from("<HH", attachment, 1) == (fw, fh)
    fx, fy = struct.unpack_from("<dd", header, 19)
    x, y, r, b = placement.layer_box
    left = round(x + fx * (r - x))
    top = round(y + fy * (b - y))
    assert cache == (
        left,
        top,
        left + round(fw * (r - x) / 10000),
        top + round(fh * (b - y) / 10000),
    )
    assert cache == expected


@pytest.mark.usefixtures("point_density_reader")
@pytest.mark.parametrize(
    ("name", "page_size", "bounds", "native"),
    [
        ("flights", (6432, 4923), (5341, 682, 5631, 4003), (5341, 682, 6341, 4003)),
        ("PeriodicTable", (4016, 2216), (615, 532, 2113, 657), (615, 476, 2113, 657)),
        ("WindVectorStick", (6049, 2749), (1098, 699, 1694, 798), (1098, 682, 1694, 815)),
        ("TerDensity", (6432, 4923), (1610, 4111, 4286, 4285), (1610, 4111, 4286, 4285)),
        # Copy Page of the same three native copies that exposed the 1–3
        # unit discrepancy when only the final font height was rounded.
        ("PolarHeatmap", (6432, 4923), (4140, 4281, 5157, 4493), (4140, 4281, 5157, 4468)),
        ("pColormapLine", (6432, 4923), (5224, 628, 5514, 4058), (5224, 628, 6067, 4058)),
        ("triHeatmap", (6432, 4923), (5105, 681, 5358, 3851), (5105, 681, 5621, 3851)),
    ],
)
def test_scale_position_writes_visible_strip_and_attached_annotation(
    project, name, page_size, bounds, native
):
    client, _ = project
    path = (FIXTURES.parent if name == "flights" else FIXTURES) / (name + ".opju")
    raw = path.read_bytes()
    body = _import(client, raw)
    target = _rectangle(page_size, *bounds)
    body["patches"].append(dict(gid="axes_1", prop="position", value=target))
    hot, res = _save(client, body)
    copy = _copy(res)
    assert _position(hot) == pytest.approx(target, abs=1e-12)
    _assert_attachment(copy, body, native)
    cold = _import(client, copy)
    assert cold["chart"]["model"]["dataset"] == body["chart"]["model"]["dataset"]
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert _position(replay) == pytest.approx(target, abs=1e-12)
    for dim in (True, False):
        assert _strip(hot["svg"], dim) == pytest.approx(_strip(replay["svg"], dim), abs=1e-5)
    assert path.read_bytes() == raw


def test_nonrepresentable_strip_width_previews_before_copy_and_invalid_bounds_never_publish(
    project,
):
    client, _ = project
    raw = (FIXTURES / "HeatmapLabel.opju").read_bytes()
    body = _import(client, raw, "Graph2")
    page = (6432, 4923)
    body["patches"].append(
        dict(gid="axes_1", prop="position", value=_rectangle(page, 5047, 967, 5296, 3836))
    )
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_viewport", res.json
    (patch,) = res.json["params"]["patches"]
    assert (patch["gid"], patch["prop"]) == ("axes_1", "position")
    assert patch["value"] == pytest.approx(_rectangle(page, 5047, 967, 5295, 3836))
    assert not list(app.project_export_dir().glob("*.opju"))
    body["patches"].append(patch)
    _, res = _save(client, body)
    copy = _copy(res)
    _assert_attachment(copy, body, (5047, 967, 5608, 3836))
    cold = _import(client, copy, "Graph2")
    cold["patches"].append(dict(gid="axes_1", prop="position", value=[6, 0.3, 0.05, 0.5]))
    _, error = _save(client, cold)
    noted_origin_copy(error, ("axes_1", "position", "unsupported"))
    assert [p.read_bytes() for p in app.project_export_dir().glob("*.opju")] == [copy]


@pytest.mark.usefixtures("point_density_reader")
def test_ternary_vertices_follow_resized_axes_and_a_separately_positioned_scale(project):
    client, _ = project
    raw = (FIXTURES / "TerDensity.opju").read_bytes()
    body = _import(client, raw)
    page = (6432, 4923)
    # A non-integral triangle height must snap only once. The enclosing layer
    # has a different aspect and supplies the scale's attachment coordinates.
    target = _rectangle(page, 1694, 4046, 4472, 4212)
    body["patches"].extend(
        [
            dict(gid="axes_1", prop="position", value=target),
            dict(gid="axes_0", prop="position", value=_rectangle(page, 1555, 316, 4757, 3557)),
            dict(gid="axes_1.colorbar", prop="outline_width", value=2.5),
        ]
    )
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_viewport", res.json
    (patch,) = res.json["params"]["patches"]
    assert patch["gid"] == "axes_0"
    assert patch["value"][3] == pytest.approx(0.658270782238751)
    body["patches"].append(patch)
    hot, res = _save(client, body)
    copy = _copy(res)
    _assert_attachment(copy, body, (1694, 4046, 4472, 4212))
    cold = _import(client, copy)
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert _position(replay) == pytest.approx(target)
    for gid in ("fig.texts_3", "fig.texts_4", "fig.texts_5", "axes_1.title"):

        def anchor(view):
            return next(el["anchor"] for el in view["manifest"]["elements"] if el["gid"] == gid)

        assert anchor(hot) == pytest.approx(anchor(replay), abs=1e-10)


def test_fixed_scale_keeps_page_position_when_only_the_plot_is_resized(project):
    client, _ = project
    raw = (FIXTURES / "ColormapLine.opju").read_bytes()
    body = _import(client, raw)
    body["patches"].append(
        dict(gid="axes_0", prop="position", value=_rectangle((6432, 4923), 854, 618, 5088, 4083))
    )
    hot, res = _save(client, body)
    copy = _copy(res)
    _assert_attachment(copy, body, (5418, 584, 6139, 4180))
    assert _position(hot) == pytest.approx(_rectangle((6432, 4923), 5418, 584, 5666, 4180))


@pytest.mark.parametrize(
    ("name", "measurements"),
    [
        (
            "ColormapLine",
            [
                (29, 298),
                (31, 319),
                (34, 349),
                (35, 360),
                (38, 391),
                (41, 421),
                (43, 443),
                (47, 484),
                (52, 536),
                (53, 544),
            ],
        ),
        ("triHeatmap", [(8, 70), (15, 130), (17, 150), (18, 157), (19, 165), (20, 176)]),
        ("waterfallcolorfill", [(8, 54), (11, 73), (15, 101), (18, 120), (22, 148), (23, 153)]),
    ],
)
def test_scale_font_grid_matches_viewer_after_layer_scaling(name, measurements):
    # Each pair comes from a separate Viewer Copy Page at 100% strip width.
    # Measure the coloured boxes directly, not the font used to draw a tick.
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    fields = {}
    _, chart, _, _ = originchart.import_page(
        raw, {"tavotto": "test", "matplotlib": "test", "numpy": "test"}, fields=fields
    )
    series = next(sr for sr in chart["model"]["series"] if sr.get("cbar_node"))
    cell = chartmodel.series_color_scale(series)["colorbar_style"]["label_cell"]
    factor = fields["axes_1.colorbar", "tick_fontsize"][1]
    for nominal, units in measurements:
        width = chartmodel.colorbar_cell_dimensions(
            {**cell, "strip_percent": 100}, nominal * factor
        )[0]
        assert width == pytest.approx(units * UNIT), nominal


def test_archived_font_grid_preserves_the_old_scale_until_preview(project, monkeypatch):
    client, _ = project
    raw = (FIXTURES / "PolarHeatmap.opju").read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        result = read(*args, **kwargs)
        spec = chartmodel.series_color_scale(result[1]["model"]["series"][0])
        spec["colorbar_rect"][3] = 185 * UNIT
        del spec["colorbar_style"]["label_cell"]["em_scale"]
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        body = _import(client, raw)
    body["patches"].append(dict(gid="axes_1.colorbar", prop="outline_width", value=2.5))
    old, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_layout", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    series = body["chart"]["model"]["series"][0]
    spec = chartmodel.series_color_scale(series)
    spec.update(res.json["params"]["scales"][series["id"]])
    hot, res = _save(client, body)
    cold = _import(client, _copy(res))
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert _position(old)[3] == pytest.approx(185 / 4923)
    assert _position(hot)[3] == pytest.approx(187 / 4923)
    assert _position(replay) == _position(hot)
    assert cold["chart"]["model"]["dataset"] == body["chart"]["model"]["dataset"]


@pytest.mark.parametrize(
    ("name", "page", "gid", "low", "high", "ticks"),
    [
        (
            "ColormapLine",
            "Graph1",
            "axes_0.collections_0",
            -2,
            2,
            ["−2.000", "−1.500", "−1.000", "−0.5000", "0.000", "0.5000", "1.000", "1.500", "2.000"],
        ),
        (
            "TriContourNoLine",
            "Graph1",
            "axes_0.fill_0",
            -200,
            200,
            ["−200.0", "−150.0", "−100.0", "−50.00", "0.000", "50.00", "100.0", "150.0", "200.0"],
        ),
        # The v4 tick group stores a separate compressed step and ten labels.
        ("Climate", "Graph4", "axes_0.images_0", -45, 45, [f"{i}.0" for i in range(-45, 46, 10)]),
    ],
)
def test_numeric_scale_updates_ink_ticks_and_native_breaks(
    project, name, page, gid, low, high, ticks
):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _import(client, raw, page)
    model = body["chart"]["model"]
    before = chartmodel.series_color_scale(model["series"][0])
    edits = [
        dict(gid=gid, prop="vmin", value=low),
        dict(gid="axes_1.colorbar", prop="vmax", value=high),
    ]
    if name == "Climate":
        edits.append(dict(gid="axes_1.yticks", prop="mark_color", value="#186A83"))
    hot, res = _save(client, {**body, "patches": body["patches"] + edits})
    root = ET.fromstring(hot["svg"])
    labels = root.find(".//*[@id='axes_1.yaxis']")
    assert [t.text for t in labels.iter(NS + "text")] == ticks
    paths = root.find(f".//*[@id='{gid}']").findall(".//" + NS + "path")
    if name == "ColormapLine":
        # Copy Page uses the middle 36 of the original 72 pens after doubling
        # the range. The same 499 segments still come from the third column.
        assert len(paths) == 499
        inks = {p.get("style").split("stroke: ")[1].split(";")[0].upper() for p in paths}
        assert inks == set(before["colors"][18:54])
    if name == "TriContourNoLine":
        # Moving the cuts leaves only 69 occupied intervals in the mesh.
        assert len(paths) == 69 < len(before["colors"])
    cold = _import(client, _copy(res), page)
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert replay["svg"] == hot["svg"]
    assert cold["chart"]["model"]["dataset"] == model["dataset"]
    after = chartmodel.series_color_scale(cold["chart"]["model"]["series"][0])
    n = len(before["colors"])
    assert after["levels"] == [low + i * (high - low) / n for i in range(n + 1)]
    for key in ("colors", "under", "over", "missing_color", "palette"):
        assert after.get(key) == before.get(key)
    if name == "Climate":
        # A different byte count in the step must not shift the two edge records.
        assert after["colorbar_tick_count"] == 10
        assert all(e["color"] == "#186A83" for e in after["colorbar_style"]["edges"].values())


@pytest.mark.parametrize("positions", [None, [1200, 1350, 1725, 1800]])
def test_disjoint_range_and_palette_follow_the_shared_waterfall_scale(project, positions):
    client, _ = project
    body = _import(client, (FIXTURES / "waterfallcolorfill.opju").read_bytes())
    # The first setter alone would invert the original [-30, 1125] interval.
    body["patches"].extend(
        [
            dict(gid="axes_0.collections_5", prop="vmin", value=1200),
            dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
            dict(gid="axes_0.fill_2", prop="vmax", value=1800),
        ]
    )
    if positions:
        body["patches"].append(dict(gid="axes_1.yticks", prop="major_values", value=positions))
    hot, res = _save(client, body)
    shared = {
        e["gid"]: {
            f["prop"]: f["value"] for f in e["editable"] if f["prop"] in ("vmin", "vmax", "cmap")
        }
        for e in hot["manifest"]["elements"]
        if any(f["prop"] == "vmin" for f in e["editable"])
    }
    assert len(shared) == 7
    assert all(v == dict(cmap="viridis", vmin=1200, vmax=1800) for v in shared.values())
    cold = _import(client, _copy(res))
    scale = cold["chart"]["model"]["series"][1]["stroke_scale"]
    assert scale["colorbar_ticks"] == (positions or list(range(1200, 1801, 75)))
    assert scale["palette"] == "viridis"
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_one_limit_preserves_the_other_and_an_invalid_pair_never_publishes(project):
    client, _ = project
    path = FIXTURES / "ColormapLine.opju"
    raw = path.read_bytes()
    body = _import(client, raw)
    bar = "axes_1.colorbar"
    hot, res = _save(
        client, {**body, "patches": [*body["patches"], dict(gid=bar, prop="vmax", value=0.75)]}
    )
    saved = _copy(res)
    cold = _import(client, saved)
    levels = cold["chart"]["model"]["series"][0]["stroke_scale"]["levels"]
    assert (levels[0], levels[-1]) == (-1, 0.75)
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert replay["svg"] == hot["svg"]
    for low in (0.75, 2):
        invalid = {**cold, "patches": [*cold["patches"], dict(gid=bar, prop="vmin", value=low)]}
        render = client.post("/api/engine/render", json={**invalid, "inline_svg": True})
        assert render.status_code == 422 and render.json["code"] == "chart_manifest_patches_invalid"
        error = client.post(
            "/api/assets/origin-copy", json={**invalid, "chart_revision": replay["chart_revision"]}
        )
        assert error.status_code == 409 and error.json["code"] == "origin_copy_unavailable"
    assert [f.read_bytes() for f in app.project_export_dir().glob("*.opju")] == [saved]
    assert path.read_bytes() == raw


def test_unused_colour_break_must_survive_native_replay(project, monkeypatch):
    from tavotto.engine import originmatrix

    client, _ = project
    body = _import(client, (FIXTURES / "ColormapLine.opju").read_bytes())
    body["patches"].extend(
        [
            dict(gid="axes_1.colorbar", prop="vmin", value=-2),
            dict(gid="axes_1.colorbar", prop="vmax", value=2),
        ]
    )
    write = originmatrix.PaletteTable.set_levels

    def shift_an_unused_break(self, packet, levels):
        write(self, packet, levels)
        # No data or tick at this boundary. The swatch heights on the uniform
        # colourbar and every rendered line segment stay exactly the same.
        struct.pack_into("<d", packet, self.first + 64 + 8, levels[1] + 0.01)

    monkeypatch.setattr(originmatrix.PaletteTable, "set_levels", shift_an_unused_break)
    _, res = _save(client, body)
    noted_origin_copy(
        res, ("axes_1.colorbar", "vmin", "unsupported"), ("axes_1.colorbar", "vmax", "unsupported")
    )
    assert not list(app.project_export_dir().glob("*.opju"))


def test_scale_end_switches_preserve_layout_border_and_dormant_bits():
    # Viewer shows neither end when the master switch is off, including
    # records where only one end was enabled before switching it off.
    for byte, extend in ((0x20, "both"), (0x60, "max"), (0xA0, "min"), (0xE0, "neither")):
        original = bytes(range(24)) + bytes([0x33, byte, 0, 16]) + bytes(range(32))
        obj = bytearray(original)
        assert originscaleaxis.scale_flags(obj) == (0x13, bytes.fromhex("200010"), extend)
        originscaleaxis.set_extensions(obj, extend)
        assert obj == original
        originscaleaxis.set_extensions(obj, "neither")
        assert obj[24] == (0x33 if extend == "neither" else 0x73)
        assert obj[25] == byte
        assert originscaleaxis.scale_flags(obj)[2] == "neither"
        for target, flags in (("max", 0x60), ("min", 0xA0), ("both", 0x20)):
            originscaleaxis.set_extensions(obj, target)
            assert obj == original[:25] + bytes([flags]) + original[26:]
    with pytest.raises(opju.OriginFormatError):
        originscaleaxis.set_extensions(bytearray(27), "min")
    with pytest.raises(opju.OriginFormatError):
        originscaleaxis.set_extensions(bytearray(28), "unknown")


@pytest.mark.parametrize(
    ("name", "extend", "horizontal", "interval"),
    [
        # Copy Page at 600 dpi. The numbered interval excludes rectangular
        # swatches of one bin and triangular ends of a fixed physical length.
        ("ColormapLine", "both", False, (633, 4131)),
        ("ColormapLine", "min", False, (584, 4131)),
        ("ColormapLine", "max", False, (633, 4180)),
        ("TriContourNoLine", "min", False, (558, 4052)),
        ("TriContourNoLine", "neither", False, (558, 4092)),
        ("WindVectorStick", "min", True, (1268, 2054)),
        ("WindVectorStick", "max", True, (1224, 2010)),
        ("PolarHeatmap", "min", True, (4292, 5517)),
    ],
)
def test_native_scale_ends_keep_the_numbered_ticks_and_outer_title(
    project, name, extend, horizontal, interval
):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _import(client, raw)
    model = body["chart"]["model"]
    scale = chartmodel.series_color_scale(next(sr for sr in model["series"] if sr.get("cbar_node")))
    before = _render(client, body["chart"], body["patches"], file=body["id"])
    body["patches"].append(dict(gid="axes_1.colorbar", prop="extend", value=extend))
    if name == "ColormapLine":
        body["patches"].append(dict(gid="axes_1.colorbar", prop="outline_visible", value=False))
    hot, res = _save(client, body)
    assert _strip(hot["svg"], not horizontal) == pytest.approx(
        [v * UNIT for v in interval], abs=UNIT / 2
    )

    def text_positions(view, role):
        axis = ET.fromstring(view["svg"]).find(f".//*[@id='axes_1.{role}']")
        return [(t.text, t.get("x"), t.get("y")) for t in axis.iter(NS + "text")]

    if horizontal:
        assert text_positions(hot, "xaxis") == text_positions(before, "xaxis")
    if name in ("TriContourNoLine", "WindVectorStick"):
        assert text_positions(hot, "title") == text_positions(before, "title")
    if name == "TriContourNoLine":
        axis = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1.yaxis']")
        assert len(list(axis.iter(NS + "use"))) == 2 * len(scale["colorbar_ticks"])
    cold = _import(client, _copy(res))
    saved = cold["chart"]["model"]
    assert saved["dataset"] == model["dataset"]
    reopened = chartmodel.series_color_scale(
        next(sr for sr in saved["series"] if sr.get("cbar_node"))
    )
    expected = {**scale, "colorbar_extend": extend}
    if name == "ColormapLine":
        expected["colorbar_style"] = {**scale["colorbar_style"], "outline_visible": False}
    assert reopened == expected
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_one_sided_ring_scale_follows_its_layer_even_when_switching_ends(project):
    client, _ = project
    body = _import(client, (FIXTURES / "csunburst.opju").read_bytes())
    # A 201-unit layer shift moves the originally upper-only guide by the
    # same amount in Viewer, even with an unchanged annotation cache.
    body["patches"].extend(
        [
            dict(
                gid="axes_0", prop="position", value=_rectangle((5421, 4682), -300, 334, 4709, 4335)
            ),
            dict(gid="axes_1.colorbar", prop="extend", value="min"),
        ]
    )
    hot, res = _save(client, body)
    assert _strip(hot["svg"], False) == pytest.approx([4407 * UNIT, 4605 * UNIT])
    cold = _import(client, _copy(res))
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_old_ring_panel_previews_recovered_attachment_when_its_layer_moves(project, monkeypatch):
    client, _ = project
    read = originchart.import_view

    def archived(*args, **kwargs):
        result = read(*args, **kwargs)
        scale = chartmodel.series_color_scale(result[1]["model"]["series"][0])
        del scale["colorbar_style"]["layer_anchor"]
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_view", archived)
        body = _import(client, (FIXTURES / "csunburst.opju").read_bytes())
    series = body["chart"]["model"]["series"][0]
    scale = chartmodel.series_color_scale(series)
    body["patches"].extend(
        [
            dict(
                gid="axes_0", prop="position", value=_rectangle((5421, 4682), -300, 334, 4709, 4335)
            ),
            dict(gid="axes_1.colorbar", prop="extend", value="min"),
        ]
    )
    _, res = _save(client, body)
    assert res.status_code == 409 and res.json["code"] == "origin_copy_axis_layout", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    fields = res.json["params"]["scales"][series["id"]]
    assert fields["colorbar_rect"] == scale["colorbar_rect"]
    scale["colorbar_style"]["layer_anchor"] = fields["colorbar_style"]["layer_anchor"]
    hot, res = _save(client, body)
    cold = _import(client, _copy(res))
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def _selected_boundaries(raw, first):
    _, at = opju.varint(raw, first.span[0])
    packet = opju.sparse(raw[at : first.span[1]], 0, first.expanded_size)
    indices = (0, first.count // 3, 3 * first.count // 4, first.count)
    values = [struct.unpack_from("<d", packet, first.first + 64 * i + 8)[0] for i in indices]
    return indices, values


@pytest.mark.parametrize(
    ("name", "dimension", "labels"),
    [
        # Four selected boundaries, as drawn by Copy Page at 600 dpi.
        ("ColormapLine", "y", ["−1.000", "−0.3333", "0.5000", "1.000"]),
        ("PeriodicTable", "x", ["0.0", "1276.7", "2872.5", "3830.0"]),
        ("csunburst", "y", ["10.00", "16.80", "25.19", "30.40"]),
    ],
)
def test_scale_tick_selection_uses_the_existing_fixed_locator(project, name, dimension, labels):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _import(client, raw)
    gid = f"axes_1.{dimension}ticks"

    def tables(data):
        fields = {}
        originchart.import_page(
            data, dict(tavotto="t", matplotlib="m", numpy="n"), page="Graph1", fields=fields
        )
        _, (sid, table), _ = fields[gid, "major_values"]
        if name == "csunburst":
            _, rings, kind = fields["colorbar:" + sid, "cmap"]
            assert kind == "ring_palettes" and rings[0] == table and len(rings) == 3
            return rings
        return (table,)

    first, *unused = tables(raw)
    indices, values = _selected_boundaries(raw, first)
    # No mode change: the manifest already has the list editor open.
    body["patches"].append(dict(gid=gid, prop="major_values", value=values))
    hot, res = _save(client, body)
    axis = ET.fromstring(hot["svg"]).find(f".//*[@id='axes_1.{dimension}axis']")
    assert [t.text for t in axis.iter(NS + "text")] == labels
    saved = _copy(res)
    selected, *untouched = tables(saved)
    assert selected.tick_slots == indices
    assert [saved[slice(*t.span)] for t in untouched] == [raw[slice(*t.span)] for t in unused]
    cold = _import(client, saved)
    assert cold["chart"]["model"]["dataset"] == body["chart"]["model"]["dataset"]
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


@pytest.mark.parametrize(
    ("name", "page", "values", "expected"),
    [
        ("ColormapLine", "Graph1", [-2, -1.01, 0, 2], [-2, -1, 0, 2]),
        ("Climate", "Graph4", [-2, -0.4, 0, 0.4, 2], [-2, -1, 0, 1, 2]),
    ],
)
def test_scale_tick_preview_uses_final_limits_and_requires_acceptance(
    project, name, page, values, expected
):
    client, _ = project
    body = _import(client, (FIXTURES / (name + ".opju")).read_bytes(), page)
    gid = "axes_1.yticks"
    bar = "axes_1.colorbar"
    body["patches"].extend(
        [dict(gid=bar, prop="vmin", value=-2), dict(gid=bar, prop="vmax", value=2)]
    )
    if name == "ColormapLine":
        body["patches"].extend(
            [
                dict(gid=bar, prop="extend", value="both"),
                dict(gid=bar, prop="cmap", value="viridis"),
            ]
        )
    else:
        body["patches"].append(dict(gid=gid, prop="mark_color", value="#186A83"))
        body["patches"].append(dict(gid=gid, prop="format", value="%.3f"))
    proposed = dict(gid=gid, prop="major_values", value=values)
    hot, res = _save(client, {**body, "patches": [proposed, *body["patches"]]})
    assert res.status_code == 409 and res.json["code"] == "origin_copy_scale_ticks", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    preview = res.json["params"]["patches"]
    assert preview == [
        dict(gid=gid, prop="major_mode", value="fixed"),
        dict(gid=gid, prop="major_step", value=0),
        dict(gid=gid, prop="major_values", value=expected),
    ]
    shown, res = _save(client, {**body, "patches": [*body["patches"], *preview]})
    assert shown["svg"] != hot["svg"]
    cold = _import(client, _copy(res), page)
    scale = chartmodel.series_color_scale(cold["chart"]["model"]["series"][0])
    if name == "Climate":
        assert scale["colorbar_tick_count"] == 5
        assert scale["colorbar_decimal_places"] == 3
        assert all(e["color"] == "#186A83" for e in scale["colorbar_style"]["edges"].values())
    else:
        assert scale["colorbar_ticks"] == expected
        assert scale["colorbar_extend"] == "both" and scale["palette"] == "viridis"
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == shown["svg"]


def test_scale_tick_step_excludes_invisible_ticks_and_rejects_collisions(project):
    client, _ = project
    body = _import(client, (FIXTURES / "ColormapLine.opju").read_bytes())
    gid = "axes_1.yticks"
    for values in ([0, 0.001], [-3, 0], [0.5, 0]):
        _, res = _save(
            client,
            {
                **body,
                "patches": [*body["patches"], dict(gid=gid, prop="major_values", value=values)],
            },
        )
        noted_origin_copy(res, (gid, "major_values", "unsupported"))
    _, res = _save(
        client,
        {
            **body,
            "patches": [
                *body["patches"],
                dict(gid=gid, prop="major_mode", value="step"),
                dict(gid=gid, prop="major_step", value=0.5),
            ],
        },
    )
    assert res.status_code == 409 and res.json["code"] == "origin_copy_scale_ticks", res.json
    assert not list(app.project_export_dir().glob("*.opju"))
    patches = res.json["params"]["patches"]
    assert patches[-1]["value"] == [-1, -0.5, 0, 0.5, 1]
    _, res = _save(client, {**body, "patches": [*body["patches"], *patches]})
    cold = _import(client, _copy(res))
    assert (
        cold["chart"]["model"]["series"][0]["stroke_scale"]["colorbar_ticks"]
        == patches[-1]["value"]
    )


def test_scale_tick_preview_keeps_rounded_endpoints_and_excludes_step_overflow():
    gid = "axes_1.yticks"
    key = (gid, "major_values")
    fields = {key: (None, ("ring", None), "scale_ticks")}
    # The original first boundary in csunburst is one double above 10.
    levels = [math.nextafter(10, math.inf), 16.8, 25.186666666666667, 30.4]
    for mode, ticks in [
        ("fixed", [10, 16.8, 25.19, 30.4]),
        ("step", [9, 10, 16.8, 25.19, 30.4, 32]),
    ]:
        requested = {key: ticks, (gid, "major_mode"): mode}
        result = originscaleaxis.tick_selection_preview(
            fields, requested, {"ring": dict(levels=levels, ticks=ticks)}
        )
        assert result[-1] == dict(gid=gid, prop="major_values", value=levels)
    assert not originscaleaxis.tick_selection_preview(
        fields, {key: levels}, {"ring": dict(levels=levels, ticks=levels)}
    )


def test_counted_scale_tick_selection_preserves_both_pens_across_varint_sizes():
    raw = (FIXTURES / "Climate.opju").read_bytes()
    fields = {}
    _, chart, _, _ = originchart.import_page(
        raw, dict(tavotto="t", numpy="n", matplotlib="m"), page="Graph4", fields=fields
    )
    span, interval, _ = next(f for f in fields.values() if f[2] == "scale_interval")
    body = bytearray(opju.lz4_object(raw, *span, limit=8192))
    levels = chartmodel.series_color_scale(chart["model"]["series"][0])["levels"]
    original = bytes(body[interval.end :])
    for count in (128, 2, 129, 10):
        ticks = chartmodel.evenly_spaced_ticks(levels, count)
        interval.write(body, levels, ticks)
        scale = {"levels": levels}
        coordinates = {}
        assert originscaleaxis.read(body, numeric_scale=scale, coordinates=coordinates, older=True)
        interval = coordinates["scale_interval"]
        assert scale["colorbar_tick_count"] == interval.count == count
        assert body[interval.end :] == original


@pytest.mark.parametrize(
    ("name", "axis", "places", "labels"),
    [
        # Strings from Origin Viewer Copy Page. The quarter steps distinguish
        # decimal half-up from Python's default ties-to-even rounding.
        (
            "ColormapLine",
            "y",
            1,
            ["−1.0", "−0.8", "−0.5", "−0.3", "0.0", "0.3", "0.5", "0.8", "1.0"],
        ),
        (
            "HeatmapGroup",
            "y",
            3,
            [
                "-0.980",
                "-0.782",
                "-0.584",
                "-0.386",
                "-0.188",
                "0.010",
                "0.208",
                "0.406",
                "0.604",
                "0.802",
                "1.000",
            ],
        ),
        ("PolarHeatmap", "x", 3, ["5.200", "10.880"]),
        ("csunburst", "y", 0, ["10", "12", "14", "16", "18", "20", "22", "24", "26", "28", "30"]),
        ("RaisedReliefMap", "y", 3, [f"{v}.000".replace("-", "−") for v in range(-575, 866, 144)]),
    ],
)
def test_scale_number_format_is_a_live_tick_edit(project, name, axis, places, labels):
    client, _ = project
    path = FIXTURES / (name + ".opju")
    raw = path.read_bytes()
    body = _import(client, raw)
    group = f"axes_1.{axis}ticks"
    fmt = f"%.{places}f"
    body["patches"].append(dict(gid=group, prop="format", value=fmt))
    if name == "HeatmapGroup":
        # A shorter format string and a variable-length pen share the same
        # edge. The other side has its own dormant formatting.
        body["patches"].append(dict(gid=group, prop="mark_color", value="#893147"))
    hot, res = _save(client, body)
    tick_axis = ET.fromstring(hot["svg"]).find(f".//*[@id='axes_1.{axis}axis']")
    assert [t.text for t in tick_axis.iter(NS + "text")] == labels
    saved = _copy(res)
    cold = _import(client, saved)

    def scale(panel):
        return chartmodel.series_color_scale(
            next(s for s in panel["chart"]["model"]["series"] if s.get("cbar_node"))
        )

    before = scale(body)
    after = scale(cold)
    assert after["colorbar_decimal_places"] == places
    assert "colorbar_significant_digits" not in after and "colorbar_trim_zeros" not in after
    for key in ("levels", "colorbar_ticks", "colorbar_rect", "colorbar_title"):
        assert after[key] == before[key]
    assert cold["chart"]["model"]["dataset"] == body["chart"]["model"]["dataset"]
    replay = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert replay["svg"] == hot["svg"]
    tick = next(el for el in replay["manifest"]["elements"] if el["gid"] == group)
    assert next(field["value"] for field in tick["editable"] if field["prop"] == "format") == fmt
    assert path.read_bytes() == raw


def _scale_from_settings(raw, span, body, page="Graph1"):

    packed = opju.lz4_literal_prefix(len(body)) + body
    frame = b"\x81" + opju.encode_varint(len(body)) + opju.encode_varint(len(packed)) + packed
    _, chart, _, _ = originchart.import_page(
        originwrite._assemble(raw, {span: frame}),
        dict(tavotto="t", matplotlib="m", numpy="n"),
        page=page,
    )
    return chartmodel.series_color_scale(
        next(s for s in chart["model"]["series"] if s.get("cbar_node"))
    )


@pytest.mark.parametrize(
    ("source", "page", "dim", "expected"),
    json.loads((FIXTURES.parent / "colorbar-precision-viewer.json").read_text(encoding="utf-8")),
)
def test_fixed_scale_numbers_match_viewer_copy_page(source, page, dim, expected):
    from tavotto.engine import chartmanifest, svgchart

    raw = (FIXTURES.parent / (source + ".opju")).read_bytes()
    fields = {}
    originchart.import_page(
        raw, dict(tavotto="t", matplotlib="m", numpy="n"), page=page, fields=fields
    )
    span, edges, _ = fields[f"axes_1.{dim}ticks", "format"]
    body = bytearray(opju.lz4_object(raw, *span, limit=8192))
    originscaleaxis.write_edges(body, edges, dict(format="%.3f"))
    scale = _scale_from_settings(raw, span, body, page)
    assert scale["colorbar_decimal_places"] == 3
    formatter = svgchart._scale_number_formatter(scale)
    ticks = chartmanifest.scale_ticks(scale, scale["levels"])
    # Viewer 复制出来的文字一律是连字符；画面上的负号按页面的开关。
    minus = scale.get("colorbar_style", {}).get("minus_sign", "-")
    assert [formatter(v) for v in ticks] == [text.replace("-", minus) for text in expected]


def test_scale_inheritance_overrides_an_explicit_dormant_token():
    raw = (FIXTURES / "PolarHeatmap.opju").read_bytes()
    fields = {}
    engine = dict(tavotto="t", matplotlib="m", numpy="n")
    originchart.import_page(raw, engine, fields=fields)
    span, edges, _ = fields["axes_1.xticks", "format"]
    body = bytearray(opju.lz4_object(raw, *span, limit=8192))
    other = body[edges["left"].start : edges["left"].end]
    # Copy Page shows 5.200 and 10.88 with inherited numbers even when
    # the label edge contains a complete, but dormant, ".3" token.
    originscaleaxis.write_edges(body, edges, dict(format="%.3f"))
    updated = originscaleaxis.read(body)
    assert body[updated["left"].start : updated["left"].end] == other

    assert _scale_from_settings(raw, span, body)["colorbar_decimal_places"] == 3
    body[24] |= originscaleaxis.INHERIT_FORMAT
    inherited = _scale_from_settings(raw, span, body)
    assert inherited["colorbar_significant_digits"] == 4
    assert "colorbar_decimal_places" not in inherited
    # A damaged length must not absorb a decoration or borrow the other
    # edge's valid number format.
    right = updated["right"]
    offset = right.end - len(right.suffix) + right.number_format().start + 1
    body[offset] = 255
    assert originscaleaxis.read(body)["right"].number_format() is None


def test_scale_auto_restores_the_source_precision_when_saving_another_edit(project):
    client, _ = project
    body = _import(client, (FIXTURES / "HeatmapLabel.opju").read_bytes(), "Graph2")
    gid = "axes_1.yticks"
    body["patches"].extend(
        [
            dict(gid=gid, prop="format", value="auto"),
            dict(gid=gid, prop="mark_color", value="#AC2834"),
        ]
    )
    hot, res = _save(client, body)
    cold = _import(client, _copy(res), "Graph2")
    spec = chartmodel.series_color_scale(cold["chart"]["model"]["series"][0])
    assert spec["colorbar_decimal_places"] == 2
    assert spec["colorbar_style"]["edges"]["right"]["color"] == "#AC2834"
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_scale_number_format_does_not_approximate_scientific_notation(project):
    client, _ = project
    body = _import(client, (FIXTURES / "ColormapLine.opju").read_bytes())
    body["patches"].append(dict(gid="axes_1.yticks", prop="format", value="sci"))
    _, res = _save(client, body)
    noted_origin_copy(res, ("axes_1.yticks", "format", "unsupported"))
    assert not list(app.project_export_dir().glob("*.opju"))


def test_scale_tick_text_survives_fixed_positions_and_range_redraw(project):
    client, _ = project
    body = _import(client, (FIXTURES / "ColormapLine.opju").read_bytes())
    body["patches"].extend(
        [
            dict(gid="axes_1.yticklabels_1", prop="text", value="Low"),
            dict(gid="axes_1.yticks", prop="major_values", value=[-2, -1, 1, 2]),
            dict(gid="axes_1.colorbar", prop="vmin", value=-2),
            dict(gid="axes_1.colorbar", prop="vmax", value=2),
            dict(gid="axes_1.yticklabels_2", prop="text", value="High"),
        ]
    )
    hot, res = _save(client, body)
    axis = ET.fromstring(hot["svg"]).find(".//*[@id='axes_1.yaxis']")
    assert [t.text for t in axis.iter(NS + "text")] == ["−2.000", "Low", "High", "2.000"]
    # Arbitrary text is editable in the shared panel. Neither the selection
    # mask nor the numeric scale count can store those replacement strings.
    noted_origin_copy(
        res,
        ("axes_1.yticklabels_1", "text", "unsupported"),
        ("axes_1.yticklabels_2", "text", "unsupported"),
    )
    assert not list(app.project_export_dir().glob("*.opju"))


def _select_thumbnail_ticks(body, raw, page="Graph1", dimension="y"):
    # Read the stored doubles. Decimal approximations require another preview.
    gid = f"axes_1.{dimension}ticks"
    fields = {}
    originchart.import_page(
        raw, dict(tavotto="t", matplotlib="m", numpy="n"), page=page, fields=fields
    )
    _, (_, table), _ = fields[gid, "major_values"]
    _, values = _selected_boundaries(raw, table)
    body["patches"].append(dict(gid=gid, prop="major_values", value=values))
    return gid


@pytest.mark.parametrize(
    ("name", "page", "dimension", "area", "removed", "visible"),
    [
        (
            "ColormapLine",
            "Graph1",
            "y",
            (173, 15, 194, 133),
            (179, 85, 193, 89),
            (179, 90, 193, 95),
        ),
        (
            "PeriodicTable",
            "Graph1",
            "x",
            (33, 14, 130, 27),
            (45, 15, 58, 20),
            (65, 15, 68, 20),
        ),
        (
            "MatrixBubble",
            "Graph2",
            "y",
            (174, 13, 191, 86),
            (180, 23, 188, 26),
            (180, 54, 188, 57),
        ),
    ],
)
def test_scale_thumbnail_preserves_artwork_around_native_labels(
    project, name, page, dimension, area, removed, visible
):
    from PIL import Image, ImageChops

    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    body = _import(client, raw, page)
    gid = _select_thumbnail_ticks(body, raw, page, dimension)
    hot, res = _save(client, body)
    saved = _copy(res)
    assert res.json["preview"] == (
        "updated" if name == "MatrixBubble" else "updated_with_secondary"
    )
    before, sheet = _native_graph_preview(raw)
    after, sibling = _native_graph_preview(saved)
    assert sheet == sibling
    original, edited = (Image.open(BytesIO(png)) for png in (before, after))
    assert original.size == edited.size
    delta = ImageChops.difference(original, edited)
    delta.paste("black", area)
    assert not delta.getbbox()
    # Measured label strips in the original 200-pixel native previews.
    assert original.crop(removed).convert("L").getextrema()[0] < 255
    assert edited.crop(removed).convert("L").getextrema()[0] == 255
    assert edited.crop(visible).convert("L").getextrema()[0] < 255
    cold = _import(client, saved, page)
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    if name == "ColormapLine":
        assert original.crop(visible).convert("L").getextrema()[0] == 255
        cold["patches"].append(dict(gid=gid, prop="major_values", value=[-1, 0, 1]))
        _, second = _save(client, cold)
        result, sibling = _native_graph_preview(_copy(second))
        assert second.json["preview"] == "updated_with_secondary" and sheet == sibling
        again = Image.open(BytesIO(result))
        assert again.crop(visible).convert("L").getextrema()[0] == 255
        assert again.crop((179, 71, 193, 76)).convert("L").getextrema()[0] < 255


@pytest.mark.parametrize("conflict", ["stale", "palette", "new_label", "old_label"])
def test_scale_thumbnail_does_not_paint_over_unmatched_native_content(project, conflict):
    from PIL import Image, ImageDraw

    client, _ = project
    raw = (FIXTURES / "ColormapLine.opju").read_bytes()
    if conflict == "stale":
        cached, _ = _native_graph_preview((FIXTURES / "HeatmapLabel.opju").read_bytes())
    else:
        before, _ = _native_graph_preview(raw)
        image = Image.open(BytesIO(before))
        box = {
            "palette": (169, 24, 173, 122),
            "new_label": (180, 90, 185, 93),
            "old_label": (177, 32, 187, 32),
        }[conflict]
        ImageDraw.Draw(image).rectangle(box, fill="#ff00ee")
        buf = BytesIO()
        image.save(buf, "PNG")
        cached = buf.getvalue()
    raw, _ = originwrite.refresh_page_preview(raw, "Graph1", [], lambda _: cached)
    assert _native_graph_preview(raw)[0] == cached
    body = _import(client, raw)
    _select_thumbnail_ticks(body, raw)
    hot, res = _save(client, body)
    saved = _copy(res)
    assert saved != raw and res.json["preview"] == "retained"
    assert _native_graph_preview(saved) == _native_graph_preview(raw)
    cold = _import(client, saved)
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]


def test_scale_thumbnail_requires_one_isolated_axis():
    from PIL import Image, ImageDraw

    from tavotto.engine import originpreview

    def svg(x):
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="12pt" height="12pt">'
            f'<g id="axes_7"><rect x="{x}" y="5" width="1" height="1"/></g></svg>'
        ).encode()

    def raster(source, frame, width):
        assert frame == (12, 12) and width % 12 == 0
        scale = width // 12
        image = Image.new("RGB", (12, 12), "white")
        axes = ET.fromstring(source)[0]
        x = int(axes[0].get("x"))
        if collision == "background":
            image.putpixel((8, 5), (254, 255, 255))  # One channel, one level behind new ink.
        elif collision == "changed_plot" and x == 8:
            image.putpixel((0, 0), (0, 0, 0))
        if axes.get("display") != "none":
            ImageDraw.Draw(image).point((x, 5), fill="black")
        buf = BytesIO()
        image.resize((12 * scale, 12 * scale), Image.Resampling.NEAREST).save(buf, "PNG")
        return buf.getvalue()

    roles = {"axes:colorbar_intensity": {"primary_gid": "axes_7"}}
    collision = None
    original = raster(svg(3), (12, 12), 12)

    def update(*targets):
        return originpreview.update_scale(original, roles, targets, svg(3), svg(8), raster)

    assert update("axes_7.yticks") == raster(svg(8), (12, 12), 12)
    assert update("axes_7.yticks", "axes_0.title") is None
    for collision in ("background", "changed_plot"):
        assert update("axes_7.yticks") is None


def test_an_unknown_property_of_a_colour_scale_title_is_named():
    raw = (FIXTURES / "WindVectorStick.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, {"tavotto": "t", "matplotlib": "m", "numpy": "n"}, fields=fields)
    span, title, _ = fields["axes_1.title", "text"]
    body = opju.lz4_object(raw, *span, limit=8192)
    mask = opju.property_mask
    with opju.track_unread() as unread, pytest.MonkeyPatch.context() as patch:
        patch.setattr(opju, "property_mask", lambda root: mask(root) + b"\1")
        assert originscaleaxis.read_title(body) is None
    assert unread == ["colorbar_style"]
