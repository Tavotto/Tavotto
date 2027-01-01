"""Origin HTTP tests for grouped lines, linked observations, scatter points and fitted regions."""

from __future__ import annotations

import copy
import io
import math
import re
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle

from support.origin_http import (
    assert_saved_or_listed,
    import_origin_page,
    noted_origin_copy,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    read_without_sample_drawing,
    worksheet_tsv,
)
from tavotto import app as m
from tavotto.engine import (
    chartconnections,
    chartmodel,
    opju,
    originchart,
    origingroupstyle,
    originpack,
    originreplay,
    originrowgroups,
    originsave,
    originwrite,
)
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _render,
    _values,
    project as _native_project,
)
from test_origin_chart import grouped_worksheet_scatter as _scatter_project

project = _native_project
grouped_worksheet_scatter = _scatter_project


def test_row_tick_source_keeps_edited_numbers_as_labels_and_bar_centres_at_rows(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/PosNegBar.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(raw, None)
    start, _, end = opju.axis_format_frames(raw, layer, stop)[2]
    changed = {}
    # Relink the numeric X labels. The DataPlot's own row bit is clear.
    originpack.replace_header_fields(raw, changed, (start, end), [(35, bytes(3), b"\x01\0\x01")])
    asset, page = import_origin_page(client, "rows.opju", originpack.assemble(raw, changed))
    chart = page["chart"]
    (series,) = chart["model"]["series"]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns[series["x"]][0] = 1234.5
    bound = post_origin_binding(client, asset, chart, dataset_text=worksheet_tsv(columns))
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [*page["overrides"], dict(gid="axes_0.barseries_0", prop="bar_width", value=0.6)]
    hot = _render(client, chart, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    fresh, cold = import_origin_page(client, "copy.opju", read_origin_copy(response.get_json()))
    model = cold["chart"]["model"]
    (saved,) = model["series"]
    assert model["dataset"]["columns"] == columns
    assert chartmodel.series_coordinates(saved, columns, model["axes"][0])[0] == list(range(1, 33))
    assert saved["style"]["bar_width"] == 0.6
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]


def _with_y_scale(raw, policy):
    from tavotto.engine import originaxisstyle

    (_, _, (layer,), stop), *_ = originchart.select_page(raw, None)
    settings = originaxisstyle.read(raw, layer, stop)
    a, _, z = settings.scale_spans["y"]
    body = settings.body[:a] + opju.encode_varint(len(policy)) + policy + settings.body[z:]
    return originpack.assemble(
        raw,
        dict(
            [
                opju.replace_axis_object(
                    raw, settings.length_at, settings.start, settings.end, settings.value, body
                )
            ]
        ),
    )


@pytest.mark.parametrize("archived", [False, True])
def test_scatter_break_preserves_the_worksheet_and_both_endpoints(
    project, monkeypatch, grouped_worksheet_scatter, archived
):
    client, _ = project
    # A single automatic break on the second scale. Two real measurements
    # land exactly on the endpoints, four more lie strictly inside.
    row = bytes.fromhex("0a040e030000188901468105a000010001")
    row += opju.encode_number(182) + opju.encode_number(524) + bytes(7)
    scale = bytes.fromhex("0a04108c0b080080008020008000f30180014580010001")
    raw = _with_y_scale(grouped_worksheet_scatter, scale + opju.encode_varint(len(row)) + row)
    with monkeypatch.context() as old:
        if archived:
            read = originsave.origin_render
            old.setattr(
                originsave,
                "origin_render",
                lambda *a, **kw: read(*a, **kw, native_axis_breaks=False),
            )
        file, panel = import_origin_page(client, "scatter.opju", raw)
    chart = panel["chart"]
    axis = chart["model"]["axes"][0]
    assert ("linear_break" in axis["log_ticks"]["y"]) == (not archived)
    edits = [*panel["overrides"], dict(gid="axes_0.lines_1", prop="color", value="#7D29AB")]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    if archived:
        assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_axis_layout", (
            reply.get_json()
        )
        fresh, cold, hot = _save_source_preview(
            client, file, panel, edits, reply.get_json()["params"]
        )
    else:
        assert "axis_break" not in panel["omissions"]
        assert reply.status_code == 201, reply.get_json()
        fresh, cold = import_origin_page(client, "saved.opju", read_origin_copy(reply.get_json()))
    model = cold["chart"]["model"]
    assert model["dataset"] == chart["model"]["dataset"]
    assert model["series"][1]["style"]["color"] == "#7D29AB"
    limits = model["axes"][0]["log_ticks"]["y"]["linear_break"]
    assert (limits["low"], limits["high"]) == (182, 524)
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]

    svg = ET.fromstring(hot["svg"])
    height = axis["rect"][3]
    ys = [float(p.get("y")) for p in svg.findall(".//*[@id='axes_0.lines_0']//{*}use")]
    assert len(ys) == 6
    assert (ys[1] - ys[2]) / height == pytest.approx(0.0174, abs=1e-5)
    assert [
        _values(item)["text"]
        for item in hot["manifest"]["elements"]
        if item["gid"].startswith("axes_0.yticklabels_")
    ] == ["0", "600", "800"]

    def segments(root):
        return root.find(".//*[@id='axes_0.spine_left']/{*}path").get("d").count("M")

    assert segments(svg) == 4
    cropped = [*cold["overrides"], dict(gid="axes_0", prop="ylim", value=[-100, 524])]
    zoom = _render(client, cold["chart"], cropped, file=fresh)
    assert segments(ET.fromstring(zoom["svg"])) == 1


@pytest.mark.parametrize(
    ("lo", "start", "stop", "step", "expected"),
    [
        (-5, 4, 50, 10, [0, 60, 70, 80, 90, 100]),
        (0, 10, 50, 11, [0, 55, 66, 77, 88, 99]),
        (0, 40, 95, 10, [0, 10, 20, 30, 96, 97, 98, 99, 100]),
        (0, 35, 96, 5, [0, 5, 10, 15, 20, 25, 30, 96.5, 97, 97.5, 98, 98.5, 99, 99.5, 100]),
    ],
)
def test_break_keeps_the_original_grid_until_a_short_interval(lo, start, stop, step, expected):
    from matplotlib import ticker
    from matplotlib.figure import Figure

    from tavotto.engine import chartlogticks

    ax = Figure().subplots()
    ax.set_ylim(lo, 100)
    ax.yaxis.set_major_locator(ticker.MultipleLocator(step))
    ax.yaxis.set_minor_locator(ticker.MultipleLocator(step / 2))
    chartlogticks._apply_linear_break(ax.yaxis, dict(low=start, high=stop), 1)
    assert [v for v in ax.get_yticks() if lo <= v <= 100] == expected
    if stop == 96:
        labels = ax.yaxis.get_major_formatter().format_ticks(expected)
        assert (labels[1], labels[-1]) == ("5", "100.0")
    if stop == 95:
        assert [v for v in ax.get_yticks(minor=True) if lo <= v <= 100] == [
            5,
            15,
            25,
            35,
            95.5,
            96.5,
            97.5,
            98.5,
            99.5,
        ]


def test_inverted_break_subdivides_the_retained_ranges_and_projects_the_text_anchor():
    from matplotlib import ticker
    from matplotlib.figure import Figure

    from tavotto.engine import chartlogticks

    fig = Figure()
    ax = fig.subplots()
    ax.set_xlim(100, 0)
    ax.xaxis.set_major_locator(ticker.MultipleLocator(20))
    ax.xaxis.set_minor_locator(ticker.MultipleLocator(10))
    chartlogticks._apply_linear_break(ax.xaxis, dict(low=10, high=50), 1)
    assert list(ax.get_xticks()) == [0, 2, 4, 6, 8, 60, 70, 80, 90, 100]
    assert list(ax.get_xticks(minor=True)) == [1, 3, 5, 7, 9, 55, 65, 75, 85, 95]
    note = ax.text(70, 0.5, "A")
    scale = ax.xaxis.get_transform()._tavotto_linear_break
    assert (scale["low"], scale["high"]) == (10, 50)
    x0, x1 = ax.bbox.xmin, ax.bbox.xmax
    x = note.get_transform().transform(note.get_position())[0]
    assert (x - x0) / (x1 - x0) == pytest.approx(30 / (60 + scale["gap"]))
    for endpoint in (10, 50):
        shown = ax.transData.transform((endpoint, 0.5))
        assert ax.transData.inverted().transform(shown)[0] == pytest.approx(endpoint)
    start, stop = (ax.transData.transform((v, 0.5))[0] for v in (10, 50))
    assert math.isnan(ax.transData.inverted().transform(((start + stop) / 2, 0))[0])


def _with_linear_log_region(raw):
    # The scale record contains two independent values, threshold and span.
    policy = (
        bytes.fromhex("0d040697011083013090b69cde0d")
        + opju.encode_number(1.0)
        + opju.encode_number(0.5)
    )
    return _with_y_scale(raw, policy)


def test_log_region_matches_native_linear_distances_below_one(project):
    client, _ = project
    raw = _with_linear_log_region(
        (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    )
    asset, panel = import_origin_page(client, "scale.opju", raw)
    chart = panel["chart"]
    ticks = chart["model"]["axes"][0]["log_ticks"]["y"]
    assert ticks["linear_region"] == [1, 0.5]
    from matplotlib.figure import Figure

    from tavotto.engine import chartlogticks

    ax = Figure().subplots()
    ax.set_yscale("log")
    chartlogticks.install(ax.yaxis, ticks)
    zero, quarter, half, one, ten = ax.yaxis.get_transform().transform([0, 0.25, 0.5, 1, 10])
    assert half - quarter == pytest.approx(quarter - zero)
    assert one - zero == pytest.approx((ten - one) / 2)
    patches = [*panel["overrides"], dict(gid="axes_0", prop="ylim", value=[1e-11, 1e4])]
    hot = _render(client, chart, patches, file=asset)
    assert [
        _values(item)["text"]
        for item in hot["manifest"]["elements"]
        if item["gid"].startswith("axes_0.yticklabels_")
    ] == ["0", "1", "10", "100", "1000", "10000"]
    reply = post_origin_copy(client, asset, panel, chart=chart, patches=patches, render=hot)
    assert reply.status_code == 201, reply.get_json()
    fresh, cold = import_origin_page(client, "saved.opju", read_origin_copy(reply.get_json()))
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]


def test_log_region_reports_the_drawn_transform_for_data_notes(project):
    from support.origin_note import with_note_anchor

    client, _ = project
    iris = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    raw = _with_linear_log_region(with_note_anchor(iris, 34, (5, 0.5)))
    asset, panel = import_origin_page(client, "note.opju", raw)
    gid = "fig.texts_0"
    chart = panel["chart"]
    patches = [
        *panel["overrides"],
        dict(gid="axes_0", prop="yscale", value="log"),
        dict(gid="axes_0", prop="ylim", value=[0.1, 100]),
    ]
    hot = _render(client, chart, patches, file=asset)
    note = _element(hot, gid)
    coords = note["data_coordinates"]
    assert coords["xscale"] == "linear"
    assert coords["yscale"] == {
        "linthresh": 1,
        "logstep": pytest.approx(2 / math.log(10)),
        "positive_only": True,
    }
    # 0.1 → 0.5 uses 0.2 decades in a view spanning 0.45 + 2 decades.
    _, _, bottom, top = coords["y"]
    assert (note["anchor"][1] - bottom) / (top - bottom) == pytest.approx(0.2 / 2.45, abs=1e-5)
    patches.append(dict(gid=gid, prop="pos_data", value=[5, 10]))
    moved = _render(client, chart, patches, file=asset)
    y = _element(moved, gid)["anchor"][1]
    assert (y - bottom) / (top - bottom) == pytest.approx(1.45 / 2.45, abs=1e-5)
    reply = post_origin_copy(client, asset, panel, chart=chart, patches=patches, render=moved)
    assert reply.status_code == 201, reply.get_json()
    fresh, cold = import_origin_page(client, "saved.opju", read_origin_copy(reply.get_json()))
    reopened = _render(client, cold["chart"], cold["overrides"], file=fresh)
    assert reopened["svg"] == moved["svg"]
    assert _element(reopened, gid)["data_coordinates"] == coords
    assert cold["chart"]["model"]["texts"][0]["data_anchor"] == {"axes": "axis", "x": 5, "y": 10}
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]


def _line_drawing(mode, xs, ys, *, head=0, tip=None, dash=0, width=1500):
    header = bytearray(133)
    header[2], header[35], header[40], header[41] = 0x22, 0x90, mode, 1
    header[70:74] = b"Line"
    header[107:111] = bytes.fromhex("12345601")
    body = bytearray(120)
    body[0], body[18], body[26], body[96] = 2, dash, int(mode & 15 == 2), head
    if tip is not None:
        body[17] = 2
        struct.pack_into("<H", body, 21, 7229)
        struct.pack_into("<III", body, 108, 1, *tip)
    struct.pack_into("<H", body, 19, width)
    struct.pack_into("<2d16x2d", body, 32, *xs, *ys)

    def frame(record):
        packet = originpack.literal_runs(record)
        return b"\x80" + opju.encode_varint(len(packet)) + packet

    return frame(header) + b"\0" + frame(body) + bytes(4) + b"\n" + bytes(3)


def _palette_drawing():
    data = bytearray(180)
    data[:12] = bytes.fromhex("6f627a340000010030000000")
    data[24:28] = bytes.fromhex("02200030")
    struct.pack_into("<I", data, 112, len(data) - 116)
    data[116:128] = bytes.fromhex("69111111060001000c000000")
    struct.pack_into("<6I", data, 144, 0, 2, 8, 0, 0, 12)
    data[168:] = bytes.fromhex("9900ff01 00000000 ff000001")
    header = bytearray(133)
    header[2], header[35], header[40], header[41] = 0x23, 0x48, 1, 1
    header[70:79] = b"SPECTRUM1"
    struct.pack_into("<4h", header, 3, 100, 200, 200, 800)
    struct.pack_into("<2d", header, 19, 0.75, 0.25)
    struct.pack_into("<H", header, 37, len(data))
    packet = originpack.literal_runs(header)
    return (
        b"\x80"
        + opju.encode_varint(len(packet))
        + packet
        + b"\0\x80\0"
        + opju.encode_lz4_object(data)
        + bytes(4)
        + b"\n"
        + bytes(3)
    )


def _with_drawings(*lines):
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    (_, _, (layer,), stop), *_ = originchart.select_page(raw, None)
    at = next(
        pos for h, pos, _ in opju.framed_prefixes(raw, layer, stop, 42) if h[:3] == b"\0\0\x23"
    )
    start, _ = opju.record_frame(raw, at)
    return originpack.assemble(raw, {(start - 1, start): raw[start - 1 : start] + b"".join(lines)})


def test_drawing_line_uses_data_or_page_coordinates_through_a_native_copy(project):
    client, _ = project
    raw = _with_drawings(
        _line_drawing(1, [0.6, 0.2], [0.2, 0.4], tip=(2500, 5000)),
        _line_drawing(0xC2, [4, 4], [0, 650]),
        _line_drawing(1, [0.5, 0.62], [0.25, 0.25]),
        _line_drawing(2, [6, 6], [0, 125]),
    )
    file, panel = import_origin_page(client, "lines.opju", raw)
    chart = panel["chart"]
    axes = chart["model"]["axes"][0]
    assert len(chart["model"]["series"]) == 3
    assert [item["space"] for item in axes["direction_arrows"]] == [
        "data",
        "figure",
        "data",
        "figure",
    ]
    edits = [
        *panel["overrides"],
        dict(gid="axes_0", prop="xlim", value=[0, 16]),
        dict(gid="axes_0.lines_3", prop="color", value="#bc168a"),
        dict(gid="axes_0.lines_4", prop="linewidth", value=4.5),
        dict(gid="axes_0.lines_5", prop="visible", value=False),
        dict(gid="axes_0.lines_6", prop="color", value="#19AB27"),
        dict(gid="axes_0.lines_6", prop="linewidth", value=4.5),
    ]
    hot = _render(client, chart, edits, file=file)
    x, y, w, h = axes["rect"]
    svg = ET.fromstring(hot["svg"])

    def path(index):
        return list(
            map(
                float,
                NUMBER.findall(svg.find(f".//*[@id='axes_0.lines_{index}']/{{*}}path").get("d")),
            )
        )

    assert path(3) == pytest.approx(
        [x + w / 4, y + h * (1 - 750 / 900), x + w / 4, y + h * (1 - 100 / 900)], abs=1e-5
    )
    fw, fh = map(float, svg.get("viewBox").split()[2:])
    assert path(4) == pytest.approx([fw * 0.62, fh * 0.25, fw * 0.5, fh * 0.25], abs=1e-5)
    # On a 4.5 pt pen the saved 5-by-10 head is 2.25 times its nominal size.
    _, head = svg.findall(".//*[@id='axes_0.lines_6']/{*}path")
    coords = list(map(float, NUMBER.findall(head.get("d"))))
    tip, left, right = coords[:2], coords[2:4], coords[4:6]
    base = [(x + y) / 2 for x, y in zip(left, right, strict=True)]
    assert math.dist(left, right) == pytest.approx(36 / 7 * 2.25, abs=1e-5)
    assert math.dist(tip, base) == pytest.approx(72 / 7 * 2.25, abs=1e-5)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    fresh, cold = import_origin_page(client, "after.opju", read_origin_copy(reply.get_json()))
    model = cold["chart"]["model"]
    assert model["dataset"] == chart["model"]["dataset"]
    data, key, hidden, arrow = model["axes"][0]["direction_arrows"]
    assert arrow["pen"]["color"].lower() == "#19ab27"
    assert arrow["pen"]["linewidth"] == 4.5
    assert arrow["start"] == [0.6, 0.8] and arrow["end"] == [0.2, 0.6]
    assert arrow["head_pt"] == pytest.approx([36 / 7, 72 / 7])
    assert data["pen"]["color"].lower() == "#bc168a" and data["end"] == [4, 650]
    assert key["pen"]["linewidth"] == 4.5 and key["start"] == [0.5, 0.75]
    assert not hidden["pen"]["visible"]
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]


def test_guides_keep_data_and_layer_anchors_without_optional_cartesian_styles(project, monkeypatch):
    from tavotto.engine import originaxisstyle

    client, _ = project
    monkeypatch.setattr(originaxisstyle, "read", lambda *_a, **_k: None)
    raw = _with_drawings(
        _line_drawing(0, [0.25, 0.75], [0.3, 0.3], dash=1),
        _line_drawing(2, [4, 4], [-100, 350]),
    )
    file, panel = import_origin_page(client, "guides.opju", raw)
    chart = panel["chart"]
    ax = chart["model"]["axes"][0]
    assert [a["space"] for a in ax["direction_arrows"]] == ["data", "axes"]
    gid = "axes_0.lines_4"
    edits = [
        *panel["overrides"],
        dict(gid="axes_0", prop="xlim", value=[0, 8]),
        dict(gid=gid, prop="color", value="#EF4A2A"),
        dict(gid=gid, prop="linewidth", value=2),
    ]
    hot = _render(client, chart, edits, file=file)
    x, y, w, h = ax["rect"]
    svg = ET.fromstring(hot["svg"])
    line = svg.find(f".//*[@id='{gid}']/{{*}}path")
    assert list(map(float, NUMBER.findall(line.get("d")))) == pytest.approx(
        [x + w / 4, y + 0.3 * h, x + 0.75 * w, y + 0.3 * h], abs=1e-5
    )
    # A 2 pt pen at 600 dpi draws 94 units, then skips 85 in Viewer.
    assert "stroke-dasharray: 11.28,10.2" in line.get("style")
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved = read_origin_copy(reply.get_json())
    other, cold = import_origin_page(client, "Copy.opju", saved)
    assert _render(client, cold["chart"], cold["overrides"], file=other)["svg"] == hot["svg"]


@pytest.mark.parametrize(
    "pen, width, dashes, tip",
    [
        (5, 1.2, [27, 21], None),
        (4, 3, [125, 62, 44, 62, 44, 63], None),
        (6, 3, [31, 25], (2500, 5000)),
    ],
)
def test_drawing_dashes_and_solid_tip_follow_the_edited_pen(project, pen, width, dashes, tip):
    client, _ = project
    raw = _with_drawings(_line_drawing(0, [0.75, 0.25], [0.5, 0.5], tip=tip, dash=pen, width=500))
    file, panel = import_origin_page(client, "guide.opju", raw)
    assert "drawing_overlay" not in panel["omissions"]
    chart = panel["chart"]
    gid = "axes_0.lines_3"
    edits = [*panel["overrides"], dict(gid=gid, prop="linewidth", value=width)]
    hot = _render(client, chart, edits, file=file)
    paths = ET.fromstring(hot["svg"]).findall(f".//*[@id='{gid}']/{{*}}path")
    assert len(paths) == (2 if tip else 1)
    # Origin Viewer, 600 dpi. The final gap includes one additional page unit.
    runs = re.search(r"stroke-dasharray: ([\d., ]+)", paths[0].get("style"))
    assert list(map(float, runs[1].split(","))) == pytest.approx([n * 0.12 for n in dashes])
    start, y, end, _ = map(float, NUMBER.findall(paths[0].get("d")))
    assert start > end
    if tip:
        assert "stroke-dasharray" not in paths[1].get("style")
        x0, y0, x1, *_ = map(float, NUMBER.findall(paths[1].get("d")))
        assert (x0, y0) == pytest.approx((end, y))
        assert x1 - x0 == pytest.approx(129 * 0.12, abs=0.12)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    other, cold = import_origin_page(client, "Copy.opju", read_origin_copy(reply.get_json()))
    assert _render(client, cold["chart"], cold["overrides"], file=other)["svg"] == hot["svg"]


def test_unsupported_drawing_does_not_drop_the_page_or_change_a_valid_line():
    raw = _with_drawings(
        _line_drawing(2, [6, 6], [0, 22], head=1),
        _line_drawing(2, [6, 6], [0, 22], head=1, tip=(2500, 5000)),
        _line_drawing(2, [6, 6], [0, 22], tip=(0, 5000)),
        _line_drawing(2, [6, 6], [0, 22], tip=(2500, 100000)),
        _line_drawing(1, [200, 205], [0, 1]),
        _line_drawing(2, [4, 4], [0, 1e29]),
        _line_drawing(2, [9, 9], [0, 400]),
    )
    _, chart, _, notes = originchart.import_page(raw, dict(tavotto="t", numpy="n", matplotlib="m"))
    assert "drawing_overlay" in notes
    assert [a["end"] for a in chart["model"]["axes"][0]["direction_arrows"]] == [[9, 400]]


def _save_source_preview(client, file, panel, edits, upgrade):
    reset = upgrade.get("reset_legend_anchors", [])
    edits = [p for p in edits if p["prop"] != "loc_frac" or p["gid"] not in reset]
    body = dict(
        id=file,
        chart=upgrade["chart"],
        chart_source=upgrade["source"],
        origin_source=panel["origin_source"],
        patches=[*edits, *upgrade["patches"]],
    )
    preview = client.post("/api/engine/render", json={**body, "inline_svg": True})
    assert preview.status_code == 200, preview.get_json()
    body["chart_revision"] = preview.get_json()["chart_revision"]
    reply = client.post("/api/assets/origin-copy", json=body)
    assert reply.status_code == 201, reply.get_json()
    fresh, cold = import_origin_page(client, "saved.opju", read_origin_copy(reply.get_json()))
    return fresh, cold, preview.get_json()


@pytest.mark.parametrize("grouped", [False, True])
def test_origin_stroke_marker_shape_survives_a_symbol_change(project, grouped):
    client, _ = project
    name = "originlab/ScaSmoLines.opju" if grouped else "iris.opju"
    raw = (Path(__file__).parent / "fixtures/origin" / name).read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    header, at, _ = next(opju.plot_headers(raw, layer, stop))
    changes = {23: 8} if grouped else {23: 9, 310: 100}
    records = {}
    originpack.replace_header_fields(
        raw,
        records,
        opju.record_frame(raw, at),
        [(k, header[k : k + 1], bytes([v])) for k, v in changes.items()],
    )
    raw = originpack.assemble(raw, records)
    file, page = import_origin_page(client, "marks.opju", raw)
    chart = page["chart"]
    first = chart["model"]["series"][0]
    assert first["style"]["marker"] == ("*" if grouped else "_")
    if not grouped:
        initial = _render(client, chart, page["overrides"], file=file)
    gid = "axes_0.lines_1" if grouped else "axes_0.lines_0"
    edits = [*page["overrides"], dict(gid=gid, prop="marker", value="p" if grouped else "|")]
    hot = _render(client, chart, edits, file=file)
    response = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.get_json())
    other, panel = import_origin_page(client, "copy.opju", saved)
    cold = _render(client, panel["chart"], panel["overrides"], file=other)
    assert hot["svg"] == cold["svg"]
    if grouped:
        # Origin Viewer draws eight rays for plot 8 and palette 14. Palette 9
        # draws a filled five-point star and changes both untouched siblings.
        fields = {}
        originchart.import_page(saved, m._chart_engine_identity(), fields=fields)
        _, styles = origingroupstyle._settings(saved)
        _, (_, slot), _ = fields["series:plot1", "marker"]
        assert struct.unpack_from("<3I", styles, slot.offset) == (14, 10, 14)
    else:
        (_, _, [layer], stop), *_ = originchart.select_page(saved, None)
        head, *_ = next(opju.plot_headers(saved, layer, stop))
        assert (head[23], head[310]) == (10, 100)
        for render, horizontal in ((initial, True), (cold, False)):
            path = ET.fromstring(render["svg"]).find(f".//*[@id='{gid}']//{{*}}defs/{{*}}path")
            x1, y1, x2, y2 = map(float, NUMBER.findall(path.get("d")))
            delta = (abs(x2 - x1), abs(y2 - y1))
            if horizontal:
                delta = delta[::-1]
            assert delta[0] == 0 and delta[1] == pytest.approx(90 * 0.12, abs=0.12)
            assert "stroke-width: 5.25" in path.get("style")


def _outline_points(spec):
    """Count what is really drawn: eight rays are four bare strokes, a filled star is a polygon."""
    line = Line2D([0], [0], marker="*")
    chartconnections.set_group_shape(line, spec, native_stroke=True)
    return len(MarkerStyle(line.get_marker()).get_path().vertices)


def _star_source(name, code):
    """A page whose first series stores symbol ``code``, on its plot or in the group list."""
    grouped = name != "iris.opju"
    raw = (Path(__file__).parent / "fixtures/origin" / name).read_bytes()
    if not grouped:
        records = {}
        (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
        head, at, _ = next(opju.plot_headers(raw, layer, stop))
        originpack.replace_header_fields(
            raw, records, opju.record_frame(raw, at), [(23, head[23:24], bytes([code]))]
        )
        return originpack.assemble(raw, records)
    slot = _symbol_slot(raw)
    listed = struct.pack("<I", {18: 9, 8: 14}.get(code, code))
    return originwrite.ProjectEdits(slots={slot: listed}).apply(raw)


def _symbol_slot(raw):
    fields = {}
    originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    return fields["series:plot1", "marker"][1][1]


def _stored_symbol(name, raw):
    if name != "iris.opju":
        return {9: 18, 14: 8}.get(struct.unpack("<I", _symbol_slot(raw).original(raw))[0])
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    return next(opju.plot_headers(raw, layer, stop))[0][23]


@pytest.mark.parametrize("name", ["iris.opju", "originlab/ScaSmoLines.opju"])
@pytest.mark.parametrize("code", [8, 18])
def test_origin_star_and_asterisk_stay_apart(project, name, code):
    client, _ = project
    source = _star_source(name, code)
    file, page = import_origin_page(client, "star.opju", source)
    series = page["chart"]["model"]["series"][0]
    assert series["style"]["marker"] == "*"
    # 只有 8 号带八线星号的描边几何；18 号要么是实心星的实测尺寸，要么直接用星形
    drawn = [g for g in series.get("marker_geometry", ()) if g["shape"] == "*"]
    rays = any("stroke_width" in g and "interior" not in g for g in drawn)
    assert rays == (code == 8)
    hot = _render(client, page["chart"], page["overrides"], file=file)
    response = post_origin_copy(
        client, file, page, chart=page["chart"], patches=page["overrides"], render=hot
    )
    assert response.status_code == 201, response.get_json()
    assert _stored_symbol(name, read_origin_copy(response.get_json())) == code


@pytest.mark.parametrize("name", ["iris.opju", "originlab/ScaSmoLines.opju"])
def test_origin_newly_picked_star_is_the_filled_one(project, name):
    client, _ = project
    file, page = import_origin_page(client, "round.opju", _star_source(name, 2))
    chart, gid = page["chart"], "axes_0.lines_0"
    edits = [*page["overrides"], dict(gid=gid, prop="marker", value="*")]
    hot = _render(client, chart, edits, file=file)
    response = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.get_json())
    assert _stored_symbol(name, saved) == 18
    other, panel = import_origin_page(client, "picked.opju", saved)
    cold = _render(client, panel["chart"], panel["overrides"], file=other)
    assert hot["svg"] == cold["svg"]


@pytest.mark.parametrize(
    ("symbol", "code"), [("<", 15), (">", 16), ("h", 17), ("*", 18), ("p", 19)]
)
def test_origin_copy_writes_a_plot_symbol_outside_the_basic_eight(project, symbol, code):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    file, page = import_origin_page(client, "iris.opju", raw)
    chart, gid = page["chart"], "axes_0.lines_0"
    edits = [*page["overrides"], dict(gid=gid, prop="marker", value=symbol)]
    hot = _render(client, chart, edits, file=file)
    response = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.get_json())
    (_, _, [layer], stop), *_ = originchart.select_page(saved, None)
    head, *_ = next(opju.plot_headers(saved, layer, stop))
    assert head[23] == code
    other, panel = import_origin_page(client, "copy.opju", saved)
    cold = _render(client, panel["chart"], panel["overrides"], file=other)
    assert hot["svg"] == cold["svg"]
    if symbol == "*":
        # 18 号是实心星，不能画成八线星号；后者只属于 8 号
        series = panel["chart"]["model"]["series"][0]
        (star,) = [g for g in series["marker_geometry"] if g["shape"] == "*"]
        assert star["width"] != star["height"]
        assert _outline_points(star) > 8
        records = {}
        (_, _, [layer], stop), *_ = originchart.select_page(saved, None)
        head, at, _ = next(opju.plot_headers(saved, layer, stop))
        originpack.replace_header_fields(
            saved, records, opju.record_frame(saved, at), [(23, head[23:24], bytes([8]))]
        )
        _, panel = import_origin_page(client, "rays.opju", originpack.assemble(saved, records))
        series = panel["chart"]["model"]["series"][0]
        (rays,) = [g for g in series["marker_geometry"] if g["shape"] == "*"]
        assert rays["width"] == rays["height"]
        assert _outline_points(rays) == 8
        # 按旧几何存档的图重放时仍是八线星号的画法
        model = panel["chart"]["model"]
        old = dict(model={**model, "series": [series]}, binding={})
        assert originreplay._source_options(old)["archived_star_rays"]
        fresh = dict(model=model, binding={})
        assert not originreplay._source_options(fresh)["archived_star_rays"]


def test_archived_group_shape_repreviews_before_recoloring(
    project, monkeypatch, grouped_worksheet_scatter
):
    from tavotto.engine import originwrite

    client, _ = project
    fields = {}
    originchart.import_page(grouped_worksheet_scatter, m._chart_engine_identity(), fields=fields)
    _, (_, slot), _ = fields["series:plot2", "marker"]
    raw = originwrite.ProjectEdits(slots={slot: struct.pack("<I", 6)}).apply(
        grouped_worksheet_scatter
    )
    with monkeypatch.context() as old:
        old.setitem(origingroupstyle.GROUP_SYMBOLS, 6, "+")
        # That reader did not measure the inks of solid grouped symbols either.
        read = originsave.origin_render
        old.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: read(*a, **kw, archived_scatter_defaults=True),
        )
        file, page = import_origin_page(client, "old.opju", raw)
    chart = page["chart"]
    assert chart["model"]["series"][1]["style"]["marker"] == "+"
    gid = "axes_0.lines_1"
    edits = [*page["overrides"], dict(gid=gid, prop="color", value="#903DC7")]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_symbol_layout", (
        reply.get_json()
    )
    fresh, panel, shown = _save_source_preview(
        client, file, page, edits, reply.get_json()["params"]
    )
    cold = _render(client, panel["chart"], panel["overrides"], file=fresh)
    assert cold["svg"] == shown["svg"]
    assert _values(_element(cold, gid))["marker"] == "<"
    assert _values(_element(cold, gid))["color"].lower() == "#903dc7"


def _change_scatter_cell(client, file, panel):
    model = panel["chart"]["model"]
    columns = copy.deepcopy(model["dataset"]["columns"])
    columns[model["series"][1]["y"]][0] += 1
    bound = post_origin_binding(
        client, file, panel["chart"], dataset_text=worksheet_tsv(columns, pad=True)
    )
    assert bound.status_code == 200, bound.get_json()
    return bound.get_json()


@pytest.mark.parametrize("dragged", [False, True])
def test_archived_scatter_group_keeps_live_cells_and_pens(
    project, monkeypatch, grouped_worksheet_scatter, dragged
):
    client, _ = project
    with monkeypatch.context() as old:
        read = originsave.origin_render
        old.setattr(
            originsave, "origin_render", lambda *a, **kw: read(*a, **kw, native_group_pens=False)
        )
        read_without_sample_drawing(old)
        file, panel = import_origin_page(client, "old.opju", grouped_worksheet_scatter)
    assert "style_sources" not in panel["chart"]["model"]["series"][1]
    chart = _change_scatter_cell(client, file, panel)
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.lines_1", prop="color", value="#7D29AB"),
        dict(gid="axes_0.lines_1", prop="markersize", value=15),
    ]
    if dragged:
        edits = [p for p in edits if (p["gid"], p["prop"]) != ("axes_0.legend", "loc_frac")]
        edits.append(dict(gid="axes_0.legend", prop="loc_frac", value=[0.55, 0.5]))
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_symbol_layout", (
        reply.get_json()
    )
    upgrade = reply.get_json()["params"]
    assert upgrade.get("reset_legend_anchors", []) == ([] if dragged else ["axes_0.legend"])
    # A released inherited anchor follows the file; the user's drag and pens do not.
    listed = {(p["gid"], p["prop"]) for p in upgrade["original"]}
    assert (("axes_0.legend", "loc_frac") in listed) is not dragged
    assert not listed & {("axes_0.lines_1", "color"), ("axes_0.lines_1", "markersize")}
    assert upgrade["patches"] and all(
        p["gid"].startswith("axes_0.legend") for p in upgrade["patches"]
    )
    assert upgrade["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    fresh, cold, preview = _save_source_preview(client, file, panel, edits, upgrade)
    saved = cold["chart"]["model"]
    assert saved["dataset"] == chart["model"]["dataset"]
    # All three plotted ranges include the one worksheet cell we changed.
    assert [saved["dataset"]["columns"][s["y"]][0] for s in saved["series"]] == [1, 1, 1]
    if dragged:
        assert not any(p["prop"] == "loc_frac" for p in upgrade["patches"])
        assert edits[-1] in cold["overrides"], (
            _element(preview, "axes_0.legend"),
            [p for p in cold["overrides"] if p["prop"] == "loc_frac"],
        )
    head, changed, other = saved["series"]
    assert [s["style"]["color"] for s in (head, changed, other)] == [
        "#000000",
        "#7D29AB",
        "#00FF00",
    ]
    assert (
        changed["style_sources"]["markersize"] == other["style_sources"]["markersize"] == head["id"]
    )
    assert head["style"]["markersize"] == 15
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == preview["svg"]


def _scatter_labels(raw, independent):
    (_, _, [layer], stop), _, columns, _ = originchart.select_page(raw, None)
    changes = {}
    if independent:
        # The layer is at 65%. The page's text record still holds 22 nominal points.
        originpack.replace_header_fields(
            raw,
            changes,
            opju.record_frame(raw, layer),
            [(139, struct.pack("<d", 1.0), struct.pack("<d", 0.65))],
        )
        head, member, _ = opju.plot_headers(raw, layer, stop)
        for (record, at, _), key, value in ((head, 27, head[0][27] | 16), (member, 23, 17)):
            originpack.replace_header_fields(
                raw,
                changes,
                opju.record_frame(raw, at),
                [(key, record[key : key + 1], bytes([value]))],
            )
    span, _ = opju.worksheet_label_packet(raw, columns["Book2_D"].labels)
    # A formatted long name used to leave a literal %(1) in the old panel.
    label = b"Temperature" if independent else b"T\\-(0)"
    value = originwrite._literal_runs(label + b"\r\nK\r\nSample A\0")
    changes[span] = opju.encode_varint(len(value)) + value + b"\n"
    return originpack.assemble(raw, changes)


@pytest.mark.parametrize("independent", [False, True])
def test_archived_scatter_page_owns_caption_mode_and_group_head_owns_pens(
    project, monkeypatch, grouped_worksheet_scatter, independent
):
    client, _ = project
    raw = _scatter_labels(grouped_worksheet_scatter, independent)
    with monkeypatch.context() as old:
        read = originsave.origin_render
        old.setattr(originsave, "origin_render", partial(read, archived_scatter_defaults=True))
        file, panel = import_origin_page(client, "prior.opju", raw)

    def caption(chart):
        entry = chart["binding"]["legend"][0]["entries"][0]
        return chartmodel.legend_caption(entry, chart["model"]["column_metadata"])

    assert caption(panel["chart"]) == ("Temperature (K)" if independent else "%(1)")
    chart = _change_scatter_cell(client, file, panel)
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.lines_1", prop="color", value="#7D29AB"),
    ]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    # 成组实心符号现在按形状取墨迹尺寸，旧面板两种分组都要先预览标记样式；图题一并带上
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_symbol_layout", (
        reply.get_json()
    )
    upgrade = reply.get_json()["params"]
    assert caption(upgrade["chart"]) == "Sample A"
    if independent:
        assert upgrade["legend_scales"] == {"axes_0.legend": 0.65}
        assert dict(gid="axes_0.legend", prop="fontsize", value=14.3) in upgrade["patches"]
    fresh, cold, shown = _save_source_preview(client, file, panel, edits, upgrade)
    saved = cold["chart"]["model"]
    assert caption(cold["chart"]) == "Sample A"
    assert saved["dataset"] == chart["model"]["dataset"]
    head, member, other = saved["series"]
    assert member["style"]["color"] == "#7D29AB"
    if independent:
        assert (head["style"]["color"], member["style"]["marker"], other["style"]["color"]) == (
            "#795533",
            "h",
            "#795533",
        )
        assert "style_sources" not in member
    else:
        assert member["style"]["marker"] == "o"
        assert member["style_sources"]["markersize"] == head["id"]
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == shown["svg"]


@pytest.mark.parametrize("drawing", ["palette", "line", "arrow"])
def test_archived_line_page_adopts_its_drawings_before_saving(project, monkeypatch, drawing):
    client, _ = project
    line = _line_drawing(2, [9, 9], [0, 400])
    parts = [_palette_drawing()] if drawing == "palette" else [line]
    if drawing == "arrow":
        parts.insert(0, _line_drawing(2, [8, 4], [125, 520], tip=(2500, 5000)))
    raw = _with_drawings(*parts)
    with monkeypatch.context() as old:
        read = originsave.origin_render
        old.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: read(
                *a,
                **kw,
                saved_segments={"axis": int(drawing == "arrow")},
                native_palette=False,
            ),
        )
        file, panel = import_origin_page(client, "archive.opju", raw)
    chart = panel["chart"]
    assert len(chart["model"]["axes"][0].get("direction_arrows", [])) == int(drawing == "arrow")
    edits = [*panel["overrides"], dict(gid="axes_0.lines_0", prop="color", value="#7D29AB")]
    if drawing == "arrow":
        edits.append(dict(gid="axes_0.lines_3", prop="linewidth", value=4.5))
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_drawing_layout"
    upgrade = reply.get_json()["params"]
    fresh, cold, preview = _save_source_preview(client, file, panel, edits, upgrade)
    if drawing == "palette":
        svg = ET.fromstring(preview["svg"])
        cells = list(next(g for g in svg.iter() if g.get("id", "").endswith("_page_palette")))
        assert [cell.get("fill") for cell in cells] == ["#9900FF", "#000000", "#FF0000"]
        _, _, width, height = map(float, svg.get("viewBox").split())
        assert float(cells[0].get("x")) + float(cells[0].get("width")) == pytest.approx(
            width * 0.75
        )
        assert float(cells[0].get("y")) == pytest.approx(height * 0.25)
    else:
        lines = cold["chart"]["model"]["axes"][0]["direction_arrows"]
        assert lines[0]["end"] == [9, 400]
        if drawing == "arrow":
            assert lines[0]["pen"]["linewidth"] == 4.5 and lines[0]["head_pt"] == [0, 0]
            assert lines[1]["end"] == [4, 520] and lines[1]["pen"]["linewidth"] == 3
    assert cold["chart"]["model"]["series"][0]["style"]["color"] == "#7D29AB"
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == preview["svg"]


@pytest.mark.parametrize("dragged", [False, True])
def test_source_preview_remeasures_new_legend_text_without_moving_a_drag(
    project, monkeypatch, dragged
):
    from tavotto.engine import origintext, originwrite

    client, _ = project
    raw = _with_drawings(_line_drawing(2, [7, 5], [0, 215], tip=(2500, 5000)))
    (_, _, (layer,), end), *_ = originchart.select_page(raw, None)
    locations = {}
    label = originchart._texts(raw, layer, end, locations, {})["Legend"][0].encode()
    a, z = locations["Legend"][0]
    # Two spaces select the measured legend. Its symbol gap depends on the caption width.
    caption = label.replace(rb"\l(1) %(1)", rb"\l(1)  \g(\(a176))")
    body = originwrite._rewrite_text(raw[a:z], {(0, len(label)): caption})
    raw = originwrite._assemble(raw, {(a, z): body})
    with monkeypatch.context() as old:
        read = originsave.origin_render
        old.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: read(*a, **kw, saved_segments={"axis": 0}),
        )
        old.setattr(origintext, "inline_caption", lambda *_: None)
        file, panel = import_origin_page(client, "archive.opju", raw)
    edits = [*panel["overrides"], dict(gid="axes_0.lines_0", prop="color", value="#7D29AB")]
    position = dict(gid="axes_0.legend", prop="loc_frac", value=[0.55, 0.5])
    if dragged:
        edits.append(position)
    hot = _render(client, panel["chart"], edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert reply.status_code == 409 and reply.json["code"] == "origin_copy_drawing_layout"
    upgrade = reply.json["params"]
    assert any(p["prop"] == "handletextpad" and p["value"] > 0 for p in upgrade["patches"])
    fresh, cold, preview = _save_source_preview(client, file, panel, edits, upgrade)
    assert _values(_element(preview, "axes_0.legend.texts_0"))["text"] == "°"
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == preview["svg"]
    if dragged:
        assert position in cold["overrides"]


@pytest.mark.parametrize(
    "target,native,expected",
    [
        ("axes_0.xlabel", r"\g(\i(n)) / cm\+(-1)", r"ν / cm$^{-1}$"),
        ("axes_0.xlabel", r"\p163(\g(h) / mV)", "η / mV"),
        ("axes_0.ylabel", r"\p135(\p121(Re))\p135(\f:Symbol(\p121(W)))", "ReΩ"),
        ("axes_0.legend.texts_0", r"SiO\-(2 )at t\-(0)", "SiO$_{2}$ at t$_{0}$"),
        ("axes_0.legend.texts_1", r"Ga1\-((500-air))", "Ga1$_{(500-air)}$"),
    ],
)
def test_mixed_annotation_preview_keeps_native_escapes_until_text_is_replaced(
    project, monkeypatch, target, native, expected
):
    from tavotto.engine import origintext, originwrite

    client, _ = project
    data = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    fields = {}
    _, _, original, _ = originchart.import_page(
        data, dict(tavotto="t", numpy="n", matplotlib="m"), fields=fields
    )
    edit = dict(gid=target, prop="text", value=native)
    data = originwrite.prepare(data, fields, {}, original, [*original, edit])
    assert native.encode() in data
    with monkeypatch.context() as old:
        old.setattr(origintext, "inline_caption", lambda *_: None)
        file, panel = import_origin_page(client, "old.opju", data)
    edits = [*panel["overrides"], dict(gid="axes_0.lines_0", prop="color", value="#7744AB")]
    chart = panel["chart"]

    def save():
        hot = _render(client, chart, edits, file=file)
        reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
        return hot, reply

    hot, reply = save()
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_layer_captions", (
        reply.get_json()
    )
    edits += reply.get_json()["params"]["patches"]
    hot, reply = save()
    assert reply.status_code == 201, reply.get_json()
    assert _values(_element(hot, target))["text"] == expected
    if native.startswith(r"\p"):
        size = next(
            p["value"] for p in panel["overrides"] if p["gid"] == target and p["prop"] == "fontsize"
        )
        factor = 1.63 if expected == "η / mV" else 1.35 * 1.21
        shown = next(
            p["value"] for p in reversed(edits) if p["gid"] == target and p["prop"] == "fontsize"
        )
        assert shown == pytest.approx(size * factor)
        assert _values(_element(hot, target))["fontsize"] == round(shown, 2)
    saved = read_origin_copy(reply.get_json())
    assert native.encode() in saved
    file, panel = import_origin_page(client, "cold.opju", saved)
    chart = panel["chart"]
    edits = panel["overrides"]
    assert _render(client, chart, edits, file=file)["svg"] == hot["svg"]
    edits = [*edits, dict(edit, value="Frequency / Hz")]
    hot, reply = save()
    assert reply.status_code == 201, reply.get_json()
    saved = read_origin_copy(reply.get_json())
    assert native.encode() not in saved
    fresh, cold = import_origin_page(client, "renamed.opju", saved)
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]


def test_origin_copy_keeps_browser_roundtrips_of_large_doubles_exact(project):
    client, _ = project
    upload = partial(import_origin_page, client, "large.opju")
    source = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    file, panel = upload(source)
    chart = panel["chart"]
    rows = copy.deepcopy(chart["model"]["dataset"]["columns"])
    value = 1.90866103416402e17
    neighbor = math.nextafter(value, math.inf)
    rows["Book2_A"][:3] = [value, neighbor, 1e23]
    result = post_origin_binding(client, file, chart, dataset_text=worksheet_tsv(rows, pad=True))
    assert result.status_code == 200, result.get_json()
    edited = result.get_json()
    patches = panel["overrides"]
    hot = _render(client, edited, patches, file=file)

    def save():
        return post_origin_copy(client, file, panel, chart=edited, patches=patches, render=hot)

    # JSON.stringify emits the shortest decimal as an integer for both doubles.
    cells = edited["model"]["dataset"]["columns"]["Book2_A"]
    cells[:2] = [190866103416402000, 190866103416402020]
    assert [float(v) for v in cells[:2]] == [value, neighbor]
    # Another integer that rounds to the same double must still be rejected.
    cells[1] += 1
    noted_origin_copy(save(), ("Book2_A", "cells", "data_differs"))
    cells[1] -= 1
    # At this magnitude browsers always send an exponent, never an integer.
    cells[2] = 10**23
    noted_origin_copy(save(), ("Book2_A", "cells", "data_differs"))
    cells[2] = 1e23
    reply = save()
    assert reply.status_code == 201, reply.get_json()
    fresh, cold = upload(read_origin_copy(reply.get_json()))
    assert cold["chart"]["model"]["dataset"]["columns"] == rows
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]


def _density_plots(raw):
    (_, _, (layer,), stop), *_ = originchart.select_page(raw, None)
    return list(opju.plot_headers(raw, layer, stop))


def _density_project(changes):
    raw = (Path(__file__).parent / "fixtures/origin/penguins_density.opju").read_bytes()
    plots = _density_plots(raw)
    packets = {}
    for index, offset, value in changes:
        header, start, _ = plots[index]
        originpack.replace_header_fields(
            raw,
            packets,
            opju.record_frame(raw, start),
            [(offset, header[offset : offset + len(value)], value)],
        )
    return originpack.assemble(raw, packets)


def test_line_style_roundtrip_preserves_the_native_dash_variant(project):
    client, _ = project
    raw = _density_project((i, 18, bytes([code])) for i, code in enumerate(range(4, 8)))
    file, panel = import_origin_page(client, "dashes.opju", raw)
    chart = panel["chart"]
    lines = chart["model"]["series"]
    assert [s["style"]["linestyle"] for s in lines[:4]] == ["-.", "--", ":", "-."]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns[lines[1]["y"]][3] = ""
    bound = post_origin_binding(client, file, chart, dataset_text=worksheet_tsv(columns, pad=True))
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.lines_1", prop="linestyle", value="-"),
        dict(gid="axes_0.lines_1", prop="linestyle", value="--"),
        dict(gid="axes_0.lines_1", prop="linewidth", value=2),
        dict(gid="axes_0.lines_2", prop="color", value="#bc168a"),
        dict(gid="axes_0.lines_2", prop="linewidth", value=1.02),
        dict(gid="axes_0.lines_3", prop="linestyle", value=":"),
    ]
    hot = _render(client, chart, edits, file=file)
    path = ET.fromstring(hot["svg"]).find(".//*[@id='axes_0.lines_1']/{*}path")
    assert path.get("d").count("M") == 2
    # At 600 dpi the native two-point pen paints 29 units and leaves 52 blank.
    assert "stroke-dasharray: 3.48,6.24;" in path.get("style")
    # A half-cell tie at 600 dpi rounds to eight cells in the page pen.
    dots = ET.fromstring(hot["svg"]).find(".//*[@id='axes_0.lines_2']/{*}path")
    assert "stroke-dasharray: 0.72,1.56;" in dots.get("style")
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved = read_origin_copy(reply.get_json())
    assert [r[18] for r, _, _ in _density_plots(saved)] == [4, 5, 6, 2, 0, 0]
    fresh, cold = import_origin_page(client, "copy.opju", saved)
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]
    with pytest.raises(opju.OriginFormatError, match="stroke pattern"):
        originchart.import_page(_density_project([(0, 18, b"\x08")]), chart["model"]["engine"])


def test_fixed_spectrum_translation_stays_out_of_worksheet_values(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/penguins_density.opju").read_bytes()
    shifted = _density_project([(1, opju.PLOT_Y_OFFSET, struct.pack("<d", -0.005))])
    upload = partial(import_origin_page, client, "shifted.opju")
    file, panel = upload(shifted)
    chart = panel["chart"]
    model = chart["model"]
    _, original, _, _ = originchart.import_page(raw, model["engine"])
    assert model["dataset"] == original["model"]["dataset"]
    line = model["series"][1]
    assert line["y_offset"] == -0.005
    assert "y_stack" not in model["axes"][0]
    rows = copy.deepcopy(model["dataset"]["columns"])
    rows[line["y"]][40] = 0.03
    bound = post_origin_binding(client, file, chart, dataset_text=worksheet_tsv(rows, pad=True))
    assert bound.status_code == 200, bound.get_json()
    edited = bound.get_json()
    hot = _render(client, edited, panel["overrides"], file=file)
    reply = post_origin_copy(
        client, file, panel, chart=edited, patches=panel["overrides"], render=hot
    )
    assert reply.status_code == 201, reply.get_json()
    saved = read_origin_copy(reply.get_json())
    fresh, cold = upload(saved)
    assert cold["chart"]["model"]["dataset"]["columns"] == rows
    assert cold["chart"]["model"]["series"][1]["y_offset"] == -0.005
    assert _render(client, cold["chart"], cold["overrides"], file=fresh)["svg"] == hot["svg"]


def test_origin_offset_symbols_keep_their_errors_and_switch_the_legend_key(project):
    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/XOffsetSym.opju"

    upload = partial(import_origin_page, client, "offset.opju")

    def view(file, panel, changes=()):
        patches = [
            *panel["overrides"],
            *(dict(gid=f"axes_0.{gid}", prop=prop, value=value) for gid, prop, value in changes),
        ]
        result = _render(client, panel["chart"], patches, file=file)
        return patches, result, ET.fromstring(result["svg"])

    file, panel = upload(source.read_bytes())
    chart = panel["chart"]
    series = chart["model"]["series"]
    assert [(s["bar_anchor"]["series"], s["yerr"]) for s in series if s["kind"] == "errorbar"] == [
        ("plot1", "Book1_C"),
        ("plot2", "Book1_E"),
        ("plot3", "Book1_G"),
    ]
    assert [s["x"] for s in series] == ["Book1_A"] * 9
    assert chart["binding"]["legend"][0]["entries"] == [
        dict(
            index=0,
            label="B",
            series="plot1",
            when_hidden="top1",
            worksheet_label=dict(column="Book1_B", include_unit=False, prefer_comment=True),
        )
    ]
    _, _, original = view(file, panel)
    # Origin Viewer Copy Page records in 600-dpi units. Both error arms stop at
    # the symbol, not at its centre. The legend uses the first group's symbol.
    legend = ".//*[@id='axes_0.legend']"
    mark = original.find(legend + "//{*}use")
    assert [float(mark.get(a)) for a in ("x", "y")] == pytest.approx(
        [5365.5 * 0.12, 368.5 * 0.12], abs=0.12
    )
    arms = original.findall(".//*[@id='axes_0.errorbar_3.members_3']/{*}path")
    assert len(arms) == 6
    for path, expected in zip(
        arms[:2], ((1639, 2706, 1639, 3448), (1639, 2610, 1639, 1869)), strict=True
    ):
        assert list(map(float, NUMBER.findall(path.get("d")))) == pytest.approx(
            [value * 0.12 for value in expected], abs=0.18
        )
    changes = [
        ("lines_0", "marker", "<"),
        ("lines_1", "marker", "h"),
        ("lines_2", "marker", "p"),
        ("lines_0", "color", "#734AAC"),
        ("barseries_2", "visible", True),
        ("barseries_0", "facecolor", "#21a694"),
        ("barseries_1", "edgecolor", "#af4367"),
    ]
    patches, shown, hot = view(file, panel, changes)
    assert hot.find(legend + "//{*}use") is None
    assert any(
        "fill: #21a694; stroke: #af4367" in p.get("style", "")
        for p in hot.findall(legend + "//{*}path")
    )
    response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=shown)
    assert response.status_code == 201, response.get_json()
    copy = response.get_json()
    other, cold = upload(read_origin_copy(copy))
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert cold["chart"]["binding"]["legend"] == chart["binding"]["legend"]
    _, hidden, restored = view(other, cold, [("barseries_1", "visible", False)])
    assert [_values(_element(hidden, f"axes_0.lines_{i}"))["marker"] for i in range(3)] == [
        "<",
        "h",
        "p",
    ]
    key = restored.find(legend + "//{*}use")
    marker = restored.find(".//*[@id='axes_0.lines_0']//{*}use")
    href = "{http://www.w3.org/1999/xlink}href"
    assert key.get(href) == marker.get(href) and key.get("style") == "fill: #734aac"
    assert restored.find(".//*[@id='axes_0.barseries_0.bar_0']/{*}path") is None


def test_origin_outlined_group_preserves_individual_marker_inks_on_successive_saves(project):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/MeanRef.opju"
    original = fixture.read_bytes()

    open_page = partial(import_origin_page, client, "Spectra.opju")

    file, page = open_page(original)
    dataset = page["chart"]["model"]["dataset"]
    series = page["chart"]["model"]["series"]
    assert len(series) == 6
    assert all(len(dataset["columns"][s["y"]]) == 512 for s in series)
    source_inks = ["#336699", "#B20000", "#E0A700", "#2F9C5A", "#666699", "#999999"]
    assert [s["style"]["color"] for s in series] == source_inks
    assert all(s["style"]["markerfacecolor"] == "#FFFFFF" for s in series)
    assert all("markeredgecolor" not in s["style"] for s in series)
    for round_number, changes in enumerate(
        (
            [
                (0, "color", "#853C55"),
                (1, "markerfacecolor", "#47AA76"),
                (2, "markeredgecolor", "#3363AA"),
            ],
            [(0, "markerfacecolor", "#CC71A2"), (5, "color", "#437D32"), (3, "marker", "D")],
        )
    ):
        patches = page["overrides"] + [
            dict(gid=f"axes_0.lines_{i}", prop=prop, value=value) for i, prop, value in changes
        ]
        view = _render(client, page["chart"], patches, file=file)
        saved = post_origin_copy(
            client, file, page, chart=page["chart"], patches=patches, render=view
        )
        assert saved.status_code == 201, saved.get_json()
        result = saved.get_json()
        file, page = open_page(read_origin_copy(result))
        assert page["chart"]["model"]["dataset"] == dataset
        styles = [s["style"] for s in page["chart"]["model"]["series"]]
        assert [s["color"] for s in styles] == [
            "#853C55",
            *source_inks[1:5],
            "#437D32" if round_number else source_inks[5],
        ]
        assert [s["markerfacecolor"] for s in styles] == [
            "#CC71A2" if round_number else "#FFFFFF",
            "#47AA76",
            *(["#FFFFFF"] * 4),
        ]
        assert [s.get("markeredgecolor") for s in styles] == [
            None,
            None,
            "#3363AA",
            None,
            None,
            None,
        ]
        assert [s["marker"] for s in styles] == [
            "o",
            "o",
            "o",
            "D" if round_number else "o",
            "o",
            "o",
        ]
        # The independent Windows Viewer reports the same six outlines after both saves.
        svg = ET.fromstring(_render(client, page["chart"], page["overrides"], file=file)["svg"])
        for i, style in enumerate(styles):
            points = svg.find(f".//*[@id='axes_0.lines_{i}']").findall(".//{*}use")
            assert len(points) == 512
            assert all(
                "stroke: " + style.get("markeredgecolor", style["color"]).lower()
                in point.get("style")
                for point in points
            )
    assert fixture.read_bytes() == original


def test_origin_mean_guides_follow_plotted_values_and_keep_the_native_formula(project):

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/MeanRef.opju"
    original = fixture.read_bytes()

    open_page = partial(import_origin_page, client, "Mean.opju")

    def paths(view):
        root = ET.fromstring(view["svg"])
        return [root.find(f".//*[@id='axes_0.lines_{n}']/{{*}}path") for n in (6, 7)]

    def coordinates(view):
        x, y = (list(map(float, NUMBER.findall(path.get("d")))) for path in paths(view))
        assert x[0] == x[2] and y[1] == y[3]
        return x[0], y[1]

    file, page = open_page(original)
    chart = page["chart"]
    axes = chart["model"]["axes"][0]
    guides = axes["mean_lines"]
    assert "reference_lines" not in page["omissions"]
    assert guides["x"]["columns"] == ["Book2_A"] * 6
    assert guides["y"]["columns"] == ["Book2_" + suffix for suffix in "BCDEFG"]
    x, y = coordinates(_render(client, chart, page["overrides"], file=file))
    # The native 200 x 153 project thumbnail has its red guides at column 104, row 105.
    assert x * 200 / 771.84 == pytest.approx(104, abs=0.5)
    assert y * 153 / 590.76 == pytest.approx(105, abs=0.5)
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book2_A"] = [round(v + 41, 8) for v in columns["Book2_A"]]
    columns["Book2_C"] = [round(v + 2100, 8) for v in columns["Book2_C"]]
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches = page["overrides"] + [
        dict(gid="axes_0.lines_6", prop="color", value="#2863AE"),
        dict(gid="axes_0.lines_7", prop="linewidth", value=3),
        dict(gid="axes_0.lines_7", prop="linestyle", value=":"),
    ]
    hot = _render(client, chart, patches, file=file)
    assert coordinates(hot) == pytest.approx(
        (
            x + axes["rect"][2] * 41 / (axes["xlim"][1] - axes["xlim"][0]),
            y - axes["rect"][3] * 350 / (axes["ylim"][1] - axes["ylim"][0]),
        ),
        abs=2e-6,
    )
    result = post_origin_copy(client, file, page, chart=chart, patches=patches, render=hot)
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    raw = read_origin_copy(saved)
    (_, _, [anchor], stop), *_ = originchart.select_page(raw, "Graph2")
    body = opju.layer_axis_object(raw, anchor, stop, b"\x17_cart_object\x05\x01")[-1]
    for dim in (b"X", b"Y"):
        assert body.count(b"Mean(plotdata(*, " + dim + b"))\x03All") == 1
    file, reopened = open_page(raw)
    cold_chart = reopened["chart"]
    assert cold_chart["model"]["dataset"]["columns"] == columns
    assert cold_chart["model"]["axes"][0]["mean_lines"] == {
        "x": dict(guides["x"], color="#2863AE"),
        "y": dict(guides["y"], linewidth=3, linestyle=":"),
    }
    cold = _render(client, cold_chart, reopened["overrides"], file=file)
    assert [(p.get("d"), p.get("style")) for p in paths(cold)] == [
        (p.get("d"), p.get("style")) for p in paths(hot)
    ]
    assert fixture.read_bytes() == original


@pytest.mark.parametrize(
    ("name", "count", "first_native_bounds"),
    [
        ("ErrorRectangle", 8, [3607, 4659, 936, 1292]),
        ("ellipse", 10, [1659, 2000, 3631, 3750]),
    ],
)
def test_origin_worksheet_regions_edit_and_reopen_with_their_actual_geometry(
    project, name, count, first_native_bounds
):
    from tavotto.engine import chartrecipe

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab" / (name + ".opju")
    original = fixture.read_bytes()

    def open_page(raw):
        return import_origin_page(client, name + ".opju", raw)

    def region_paths(view):
        return ET.fromstring(view["svg"]).find(".//*[@id='axes_0.fill_0']").findall("{*}path")

    asset, page = open_page(original)
    chart = page["chart"]
    spec = chart["model"]["series"][0]
    pristine = _render(client, chart, page["overrides"], file=asset)
    paths = region_paths(pristine)
    assert len(paths) == count
    v = [float(x) for x in NUMBER.findall(paths[0].get("d"))]
    # Bounds of the first native filled path copied from Origin Viewer, 600 dpi.
    assert [min(v[::2]), max(v[::2]), min(v[1::2]), max(v[1::2])] == pytest.approx(
        [p * 0.12 for p in first_native_bounds], abs=0.065
    )
    assert ("C" in paths[0].get("d")) == (name == "ellipse")
    actual = _element(pristine, "axes_0.fill_0")["data_fingerprint"]["parts"]["paths"]
    roles = {
        "series:" + sr["id"]: {"primary_gid": "axes_0.fill_0" if sr == spec else "axes_0.lines_0"}
        for sr in chart["model"]["series"]
    }
    assert chartrecipe.chart_fingerprints(chart["model"], roles)[0]["digest"] == actual
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    cols[spec["x"]][0] += 1
    cols[spec["region"]["radius_x"]][0] *= 1.6
    cols[spec["region"]["radius_y"]][0] *= 0.55
    table = worksheet_tsv(cols)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    changes = page["overrides"] + [
        {"gid": "axes_0.fill_0", "prop": prop, "value": value}
        for prop, value in [
            ("facecolor", "#23DB49"),
            ("edgecolor", "#B323A7"),
            ("linewidth", 3),
            ("linestyle", "--"),
        ]
    ]
    if name == "ErrorRectangle":
        changes += [
            dict(gid="axes_0.lines_0", prop="color", value="#C83829"),
            dict(gid="axes_0.lines_0", prop="markersize", value=6),
        ]
    hot = _render(client, chart, changes, file=asset)
    after = region_paths(hot)
    assert paths[0].get("d") != after[0].get("d")
    assert [p.get("d") for p in paths[1:]] == [p.get("d") for p in after[1:]]
    assert "fill-opacity: 0.498039" in after[0].get("style")
    legend = ET.fromstring(hot["svg"]).find(".//*[@id='axes_0.legend']")
    swatch = next(p for p in legend.findall(".//{*}path") if "fill: #23db49" in p.get("style", ""))
    assert ("C" in swatch.get("d")) == (name == "ellipse")
    if name == "ErrorRectangle":
        assert any("fill: #c83829" in dot.get("style", "") for dot in legend.findall(".//{*}use"))
    saved = post_origin_copy(client, asset, page, chart=chart, patches=changes, render=hot)
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    asset, again = open_page(read_origin_copy(result))
    assert again["chart"]["model"]["dataset"]["columns"] == cols
    assert again["chart"]["model"]["series"][0]["style"]["linestyle"] == "--"
    replay = region_paths(_render(client, again["chart"], again["overrides"], file=asset))
    assert [(p.get("d"), p.get("style")) for p in replay] == [
        (p.get("d"), p.get("style")) for p in after
    ]
    assert fixture.read_bytes() == original


@pytest.mark.parametrize("independent,plus", [(False, False), (True, False), (True, True)])
def test_line_replay_keeps_the_stroke_distinct_from_a_cached_symbol_ink(project, independent, plus):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/ScaSmoLines.opju").read_bytes()
    ((_, _, (layer,), stop, *_), *_) = originchart.select_page(raw, "Graph1")
    updates = {}
    for i, (r, start, _) in enumerate(opju.plot_headers(raw, layer, stop)):
        # The group leader can delegate the outline to the individual plots.
        # Otherwise the second circle inherits both the grey ink and the cross.
        ink = bytes.fromhex("12345601") if i == 1 else r[362:366]
        originpack.replace_header_fields(
            raw,
            updates,
            opju.record_frame(raw, start),
            [(24, r[24:25], b"\x01" if i else b"\x05"), (306, r[306:310], ink)]
            + ([(27, b"\x41", b"\x51")] if independent and not i else []),
        )
    asset, panel = import_origin_page(client, "Pens.opju", originpack.assemble(raw, updates))
    chart = panel["chart"]
    style = chart["model"]["series"][1]["style"]
    assert style["color"] == "#F14040"
    assert style.get("markeredgecolor") == ("#123456" if independent else None)
    gid = "axes_0.lines_1"
    edits = [*panel["overrides"], dict(gid=gid, prop="color", value="#bc168a")]
    if plus:
        edits.extend(
            [dict(gid=gid, prop="marker", value="+"), dict(gid=gid, prop="markersize", value=12)]
        )
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    copy, reopened = import_origin_page(client, "Copy.opju", read_origin_copy(saved.get_json()))
    assert reopened["chart"]["model"]["series"][1]["style"]["color"] == "#BC168A"
    cold = _render(client, reopened["chart"], reopened["overrides"], file=copy)
    assert hot["svg"] == cold["svg"]
    svg = ET.fromstring(cold["svg"])
    point = svg.find(f".//*[@id='{gid}']//{{*}}use")
    if not plus:
        assert "fill: #ffffff" in point.get("style")
    assert ("stroke-width: 0.96" if plus else "stroke-width: 0.48") in point.get("style")
    assert ("stroke: #123456" if independent else "stroke: #515151") in point.get("style")
    ref = point.get("{http://www.w3.org/1999/xlink}href")
    path = svg.find(f".//*[@id='{ref[1:]}']")
    if plus:
        assert path.get("d").count("L") == 2
    else:
        assert path.get("d").count("M") == (1 if independent else 3)


@pytest.mark.parametrize(
    "name,gid,plots",
    [
        ("XXXYPlots", "axes_0.lines_1", ["plot1", "plot2", "plot3"]),
        # 带垂线的符号（event_span）走另一条读取路径
        ("xrdpdf", "axes_1.lines_1", ["layer2_plot1", "layer2_plot2", "layer2_plot3"]),
    ],
)
def test_solid_symbols_take_shape_sized_ink_and_older_panels_still_save(
    project, monkeypatch, name, gid, plots
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab" / f"{name}.opju").read_bytes()
    _, today = import_origin_page(client, "Symbols.opju", raw)
    for sr in today["chart"]["model"]["series"]:
        if sr["id"] not in plots:
            continue
        widths = {
            m["shape"]: round(m["width"] + m.get("stroke_width", 0), 2)
            for m in sr["marker_geometry"]
        }
        assert [widths[shape] for shape in "so^"] == [1.02, 1.16, 1.36]
    # 先前版本导入的面板没有按形状记录的墨迹尺寸
    with monkeypatch.context() as mp:
        read = originchart.import_view

        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for sr in chart["model"]["series"]:
                sr.pop("marker_geometry", None)
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        asset, panel = import_origin_page(client, "Older.opju", raw)
    chart = panel["chart"]
    assert all("marker_geometry" not in sr for sr in chart["model"]["series"])
    edits = [*panel["overrides"], dict(gid=gid, prop="color", value="#bc168a")]
    hot = _render(client, chart, edits, file=asset)
    blocked = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert blocked.status_code == 409, blocked.get_json()
    assert blocked.get_json()["code"] == "origin_copy_symbol_layout"
    updates = blocked.get_json()["params"]["symbols"]
    assert sorted(updates) == plots
    for sr in chart["model"]["series"]:
        sr.update(updates.get(sr["id"], {}))
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    _, reopened = import_origin_page(client, "Copy.opju", read_origin_copy(saved.get_json()))
    series = {sr["id"]: sr for sr in reopened["chart"]["model"]["series"]}
    assert series[plots[1]]["style"]["color"] == "#BC168A"


def test_older_column_top_symbols_preview_their_ink_size_before_saving(project, monkeypatch):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackColLine.opju").read_bytes()
    with monkeypatch.context() as mp:
        read = originchart.import_view

        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for sr in chart["model"]["series"]:
                anchor = sr.get("bar_anchor", {})
                if "markers" in anchor:
                    anchor["stem_profiles"] = anchor.pop("markers")
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        asset, panel = import_origin_page(client, "Older.opju", raw)
    chart = panel["chart"]
    gid = "axes_1.lines_0"
    edits = [*panel["overrides"], dict(gid=gid, prop="color", value="#bc168a")]
    hot = _render(client, chart, edits, file=asset)
    blocked = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert blocked.status_code == 409, blocked.get_json()
    assert blocked.get_json()["code"] == "origin_copy_symbol_layout"
    updates = blocked.get_json()["params"]["symbols"]
    assert len(updates) == 3
    for sr in chart["model"]["series"]:
        sr.update(updates.get(sr["id"], {}))
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()


@pytest.mark.parametrize(
    "missing", [(), ("angular_rim", "label_box"), ("angular_rim",), ("label_box",)]
)
def test_a_polar_panel_saves_whichever_refinements_it_was_imported_with(
    project, monkeypatch, missing
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/pColormapLine.opju").read_bytes()
    with monkeypatch.context() as mp:
        read = originchart.import_view

        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for ax in chart["model"]["axes"]:
                for field in missing:
                    ax.get("polar", {}).pop(field, None)
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        asset, panel = import_origin_page(client, "Older.opju", raw)
    chart = panel["chart"]
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.xticks", prop="fontsize", value=20),
        dict(gid="axes_0.yticks", prop="fontsize", value=24),
    ]
    hot = _render(client, chart, edits, file=asset)
    # 半径标签画在数据之上时改字号仍然生效
    assert re.search(r"font-size: 24px[^>]*>32<", hot["svg"])
    if "label_box" not in missing:
        # 半径标签排在数据之后，画在曲线上面
        assert hot["svg"].index('id="axes_0.collections_0"') < hot["svg"].index(">32<")
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()


def test_an_arrow_panel_imported_with_unstroked_heads_still_saves(project, monkeypatch):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/arrow.opju").read_bytes()
    with monkeypatch.context() as mp:
        read = originchart.import_view
        older_heads = []

        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for sr in chart["model"]["series"]:
                if sr.get("event_span", {}).pop("filled_head", None):
                    older_heads.append(sr["id"])
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        asset, panel = import_origin_page(client, "Older.opju", raw)
    assert older_heads
    chart = panel["chart"]
    edits = [*panel["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=20)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()


@pytest.mark.parametrize("connection", ["modified_bezier", "bspline"])
def test_origin_smoothed_lines_keep_observations_and_shared_native_pens(project, connection):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/ScaSmoLines.opju"
    original = fixture.read_bytes()

    raw = original
    if connection == "bspline":
        (_, _, (start,), stop), *_ = originchart.select_page(raw, None)
        updates = {}
        for _, pos, _ in opju.plot_headers(raw, start, stop):
            originpack.replace_header_fields(
                raw, updates, opju.record_frame(raw, pos), [(17, b"\x0a", b"\x08")]
            )
        raw = originpack.assemble(raw, updates)

    open_page = partial(import_origin_page, client, "Smooth.opju")

    def strokes(view, *, missing=False):
        svg = ET.fromstring(view["svg"])
        curves = []
        for i in range(3):
            gid = f"axes_0.lines_{i}"
            group = svg.find(f".//*[@id='{gid}']")
            stroke = group.find("{*}path")
            marks = [(float(p.get("x")), float(p.get("y"))) for p in group.findall(".//{*}use")]
            vertices = list(map(float, NUMBER.findall(stroke.get("d"))))
            knots = list(zip(vertices[::2], vertices[1::2], strict=True))
            gap = missing and i == 0
            assert len(marks) == (10 if gap else 11)
            if gap:
                # Native Viewer, 600 dpi. Clearing row 5 lifts the pen between
                # two samples on the same spline, away from the source markers.
                first, second = stroke.get("d").strip().lstrip("M").split("M")
                edges = NUMBER.findall(first)[-2:] + NUMBER.findall(second)[:2]
                assert [float(v) / 0.12 for v in edges] == pytest.approx(
                    [2067, 3283, 2074, 3277], abs=1
                )
            elif connection == "bspline":
                # The observations are the control polygon. Only the first
                # and last symbols lie on the curve by construction.
                assert knots[0] == marks[0] and knots[-1] == marks[-1]
                for j in range(1, len(marks) - 1):
                    expected = [
                        (a + 4 * b + c) / 6 for a, b, c in zip(*marks[j - 1 : j + 2], strict=True)
                    ]
                    assert knots[3 * (j + 1)] == pytest.approx(expected, abs=2e-6)
            else:
                assert stroke.get("d").count("C") == 10
                assert knots[::3] == marks
            line = _element(view, gid)
            assert line["data_fingerprint"]["parts"]["xy"]["shape"] == [11, 2]
            paths = line["geometry"]["paths"]
            assert len(paths) == (2 if gap else 1)
            assert sum(len(p["points"]) for p in paths) > 11
            curves.append((knots, stroke.get("style")))
        return curves

    file, page = open_page(raw)
    chart, patches = page["chart"], page["overrides"]
    source = strokes(_render(client, chart, patches, file=file))
    if connection == "modified_bezier":
        # One interior point from each 600-dpi native Viewer path, on segment 4.
        # A straight connection through all eleven observations misses these points.
        for (knots, _), (x, y) in zip(
            source, [(2529, 1740), (2518, 2535), (2529, 3179)], strict=True
        ):
            controls = knots[9:13]

            def distance(u):
                weights = ((1 - u) ** 3, 3 * u * (1 - u) ** 2, 3 * u * u * (1 - u), u**3)
                point = [
                    sum(w * c[k] for c, w in zip(controls, weights, strict=True)) for k in (0, 1)
                ]
                return math.dist(point, (x * 0.12, y * 0.12))

            assert min(distance(i / 1000) for i in range(1001)) < 0.32
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    cols["Book1_B"][4] = "" if connection == "bspline" else 1.4
    edited_table = worksheet_tsv(cols)
    bound = post_origin_binding(client, file, chart, dataset_text=edited_table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    assert all(s["connection"] == connection for s in chart["model"]["series"])
    changes = patches + [
        dict(gid="axes_0.lines_1", prop="linewidth", value=4.3),
        dict(gid="axes_0.lines_2", prop="markersize", value=8),
        dict(gid="axes_0.lines_1", prop="color", value="#9E357C"),
        dict(gid="axes_0.lines_1", prop="marker", value="s"),
    ]
    hot = _render(client, chart, changes, file=file)
    after = strokes(hot, missing=connection == "bspline")
    assert source[0][0] != after[0][0]
    assert [p for p, _ in source[1:]] == [p for p, _ in after[1:]]
    assert all("stroke-width: 4.3" in ink for _, ink in after)
    # When only markers are visible, hit geometry has just the eleven source symbols.
    hidden = _render(
        client,
        chart,
        changes + [dict(gid="axes_0.lines_0", prop="linestyle", value="none")],
        file=file,
    )
    assert len(_element(hidden, "axes_0.lines_1")["geometry"]["paths"]) == 11
    saved = post_origin_copy(client, file, page, chart=chart, patches=changes, render=hot)
    assert saved.status_code == 201, saved.get_json()
    output = saved.get_json()
    file, again = open_page(read_origin_copy(output))
    series = again["chart"]["model"]["series"]
    assert [s["style"]["marker"] for s in series] == ["o", "s", "o"]
    assert (series[0]["style"]["linewidth"], series[0]["style"]["markersize"]) == (4.3, 8)
    assert all(s["style_sources"]["linewidth"] == series[0]["id"] for s in series[1:])
    assert again["chart"]["model"]["dataset"]["columns"] == cols
    reopened = _render(client, again["chart"], again["overrides"], file=file)
    assert strokes(reopened, missing=connection == "bspline") == after
    assert fixture.read_bytes() == original


@pytest.mark.parametrize(
    ("name", "page", "palette"),
    [("LogLog", "Graph2", 2815), ("Tripartite", "Graph1", 5186)],
)
def test_grouped_line_copy_updates_the_live_palette_and_shared_pen(project, name, page, palette):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab" / (name + ".opju")).read_bytes()
    file, panel = import_origin_page(client, "lines.opju&page=" + page, raw)
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.lines_0", prop="color", value="#bc168a"),
        dict(gid="axes_0.lines_1", prop="linewidth", value=4),
        dict(gid="axes_0.lines_1", prop="alpha", value=0.6),
    ]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    candidate = read_origin_copy(saved.get_json())

    def inks(data):
        # Viewer probes changed these slots independently of the cached DataPlot colours.
        _, _, directory, _, size = opju.preview_directory_header(data)
        length, start = opju.varint(data, directory + 16 + size)
        return opju.sparse(data, start, palette + 8, stop=start + length)[palette:]

    assert inks(raw) == bytes.fromhex("51515101 f1404001")
    assert inks(candidate) == bytes.fromhex("bc168a01 f1404001")
    if name == "Tripartite":
        old, size = struct.unpack_from("<QQ", raw, -16)
        new, length = struct.unpack_from("<QQ", candidate, -16)
        assert new != old and size == length == len(candidate) - new
        assert candidate[new:-16] == raw[old:-16]
        corrupt = bytearray(candidate)
        corrupt[new - 8] ^= 1  # counted extension length no longer matches the terminal index
        with pytest.raises(opju.OriginFormatError):
            opju.project_style_frame(corrupt)
    other, cold = import_origin_page(client, "copy.opju&page=" + page, candidate)
    series = cold["chart"]["model"]["series"]
    assert series[0]["style"]["linewidth"] == 4 and series[0]["style"]["alpha"] == 0.6
    for follower in series[1:]:
        assert follower["style_sources"] == dict(
            linewidth="plot1", linestyle="plot1", alpha="plot1"
        )
    assert _render(client, cold["chart"], cold["overrides"], file=other)["svg"] == hot["svg"]


def _rebuild_palette(raw, body, records):
    (frame, _, end), decoded = origingroupstyle._settings(raw)
    for offset in (2703, 2791):
        previous = struct.unpack_from("<I", body, offset)[0]
        struct.pack_into("<I", body, offset, previous + len(body) - len(decoded))
    packet = originpack.literal_runs(body)
    return originpack.assemble(
        raw, records, style_edit=(frame, end, opju.encode_varint(len(packet)) + packet)
    )


def test_outlined_scatter_group_after_a_line_has_its_own_native_pen(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    plots = list(opju.plot_headers(raw, layer, stop))
    # Keep the first stroke independent. The two symbols use the edge
    # palette (field 4) and one shared shape and size, as in Origin Viewer.
    first, head, member = (p[0] for p in plots)
    first[6], head[6] = 0, 32
    first[386:390], head[386:390] = bytes(4), first[386:390]
    records = {}
    for index, (record, at, end) in enumerate(plots, 1):
        struct.pack_into("<I", record, 482, index + 100)
        if record is not first:
            record[76], record[23], record[24] = 201, 2, 1
            record[306:310] = bytes(4)
        start, _ = opju.record_frame(raw, at)
        packet = raw[at : at + 4] + record[4:7] + originpack.literal_runs(record[7:])
        records[start, end] = b"\x80" + opju.encode_varint(len(packet)) + packet
    _, decoded = origingroupstyle._settings(raw)
    body = bytearray(decoded)
    assert body[4947:4959] == struct.pack("<3I", 4, 0, 3)
    body[3071:3079] = body[2815:2823]
    body[4951:4971] = struct.pack("<3I", 4, 5, 68) + struct.pack("<4x12xI48xI68x", 1, 68)
    data = _rebuild_palette(raw, body, records)
    # Use explicit captions so the two groups can move independently.
    data = data.replace(b"%(?X)", b"X (s)").replace(b"%(?Y)", b"Y (V)")
    for i in (1, 2, 3):
        data = data.replace(f"%({i})".encode(), f"Set{i}".encode())
    file, panel = import_origin_page(client, "mixed.opju&page=Graph2", data)
    first, second, third = panel["chart"]["model"]["series"]
    assert first["kind"] == "line" and third["kind"] == second["kind"] == "scatter"
    assert [s["style"]["color"] for s in (second, third)] == ["#515151", "#F14040"]
    assert third["style_sources"]["marker"] == third["style_sources"]["markersize"] == "plot2"
    assert second["style"]["markerfacecolor"] == "#FFFFFF"
    # A follower draws the linked shape, so it needs the same size-relative edge.
    assert third["marker_geometry"] == second["marker_geometry"]
    assert {"<", ">", "h", "p"} <= {g["shape"] for g in third["marker_geometry"]}
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.lines_2", prop="color", value="#bc168a"),
        dict(gid="axes_0.lines_2", prop="zorder", value=1),
    ]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    output = read_origin_copy(saved.get_json())
    (_, _, [layer], stop), *_ = originchart.select_page(output, None)
    assert [
        struct.unpack_from("<I", r, 482)[0] for r, *_ in opju.plot_headers(output, layer, stop)
    ] == [102, 103, 101]
    _, after = origingroupstyle._settings(output)
    assert after == body[:3075] + bytes.fromhex("bc168a01") + body[3079:]
    file, cold = import_origin_page(client, "saved.opju&page=Graph2", output)
    assert _render(client, cold["chart"], cold["overrides"], file=file)["svg"] == hot["svg"]


def test_short_palette_reuses_one_colour_across_shared_line_aliases(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    # Turn the twelve-colour Graph2 palette into a two-slot cycle. Use an
    # explicit zero subgroup table and no selector name in this version-1 frame.
    _, decoded = origingroupstyle._settings(raw)
    body = bytearray(decoded)
    assert body[4971:4982] == b"\x07\0\0\0<auto>\0"
    body[4967:4982] = struct.pack("<3Ix", 4, 0, 1)
    body[2811:2863] = struct.pack("<I", 8) + body[2815:2823]
    data = _rebuild_palette(raw, body, {})
    file, panel = import_origin_page(client, "cycle.opju&page=Graph2", data)
    first, second, third = panel["chart"]["model"]["series"]
    assert third["style_sources"]["color"] == first["id"]
    assert second["style"]["color"] == "#F14040"
    edits = [*panel["overrides"], dict(gid="axes_0.lines_2", prop="color", value="#bc168a")]
    hot = _render(client, panel["chart"], edits, file=file)
    colours = [_values(_element(hot, f"axes_0.lines_{i}"))["color"].lower() for i in range(3)]
    assert colours == ["#bc168a", "#f14040", "#bc168a"]
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    output = read_origin_copy(saved.get_json())
    _, after = origingroupstyle._settings(output)
    assert after == body[:2815] + bytes.fromhex("bc168a01") + body[2819:]
    file, cold = import_origin_page(client, "saved.opju&page=Graph2", output)
    assert _render(client, cold["chart"], cold["overrides"], file=file)["svg"] == hot["svg"]


@pytest.mark.parametrize("name", ["XXXYPlots", "LogLog"])
def test_old_origin_line_group_still_saves_compatible_edits(project, monkeypatch, name):
    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab" / (name + ".opju")).read_bytes()
    with monkeypatch.context() as patch:
        read = originsave.origin_render
        patch.setattr(
            originsave, "origin_render", lambda *a, **kw: read(*a, **kw, native_group_pens=False)
        )
        old = client.post("/api/assets/import?name=Group.opju", data=original).get_json()
    page = old["imported_chart"]
    assert all("style_sources" not in s for s in page["chart"]["model"]["series"])
    edits = page["overrides"] + [dict(gid="axes_0.lines_1", prop="color", value="#81749D")]
    view = _render(client, page["chart"], edits, file=old["id"])
    res = post_origin_copy(client, old["id"], page, chart=page["chart"], patches=edits, render=view)
    assert res.status_code == 201, res.get_json()
    out = res.get_json()
    raw = read_origin_copy(out)
    current = client.post("/api/assets/import?name=Group-copy.opju", data=raw).get_json()[
        "imported_chart"
    ]
    assert current["chart"]["model"]["series"][1]["style_sources"]["linewidth"] == "plot1"
    assert current["chart"]["model"]["series"][1]["style"]["color"].upper() == "#81749D"


@pytest.mark.parametrize("project_name", ["gLine", "gLineSymbol"])
def test_grouped_line_legend_takes_the_native_box(project, project_name):
    client, _ = project
    raw = (
        Path(__file__).parent / "fixtures/origin/originlab" / f"{project_name}.opju"
    ).read_bytes()
    source, page = import_origin_page(client, f"{project_name}.opju", raw, statuses=(200, 201))
    render = _render(client, page["chart"], page["overrides"], file=source)
    box = next(e for e in render["manifest"]["elements"] if e["gid"] == "axes_0.legend")["bbox"]
    # Origin 2027 draws this legend 1761 x 676 units on a 6432 x 4923 page (Arial).
    assert box[2] == pytest.approx(1761 / 6432, rel=0.015)
    assert box[3] == pytest.approx(676 / 4923, rel=0.015)


def _stroke_group(root, gid):
    """按分组拆开的连线画在 ``<gid>.links``；其余曲线的连线就在自己的组里。"""
    links = root.find(f".//*[@id='{gid}.links']")
    return root.find(f".//*[@id='{gid}']") if links is None else links


@pytest.mark.parametrize("project_name", ["gLine", "gLineSymbol"])
def test_origin_lines_follow_noncontiguous_categories_and_keep_native_legend_references(
    project, project_name
):
    client, _ = project
    original = (
        Path(__file__).parent / "fixtures/origin/originlab" / f"{project_name}.opju"
    ).read_bytes()

    def upload(raw):
        return import_origin_page(client, f"{project_name}.opju", raw, statuses=(200, 201))

    def lines_and_labels(render):
        root = ET.fromstring(render["svg"])
        lines, labels = [], []
        for node in root.iter():
            gid = node.get("id", "")
            if re.fullmatch(r"axes_0\.lines_\d+", gid):
                path = _stroke_group(root, gid).find(f"{NS}path")
                marks = node.findall(f".//{NS}use")
                count = (
                    len(marks)
                    if project_name == "gLineSymbol"
                    else len(NUMBER.findall(path.get("d"))) // 2
                )
                lines.append((count, path.get("style") if path is not None else ""))
            if re.fullmatch(r"axes_0\.legend\.texts_\d+", gid):
                labels.append(node.find(f"{NS}text").text)
        return lines, labels

    source, page = upload(original)
    chart = page["chart"]
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    group = cols["Book1_C"]
    levels = list(dict.fromkeys(group))
    assert [group.count(name) for name in levels] == [10, 10, 9, 9]
    assert levels[1].endswith(" ") and levels[3].endswith(" ")
    initial, captions = lines_and_labels(_render(client, chart, page["overrides"], file=source))
    assert [n for n, _ in initial] == [10, 10, 9, 9] and captions == levels

    # A fifth group with two nonadjacent rows moves to the second colour slot.
    group[2] = group[5] = "Extra group"
    expected = list(dict.fromkeys(group))
    table = worksheet_tsv(cols)
    result = post_origin_binding(client, source, chart, dataset_text=table)
    assert result.status_code == 200, result.get_json()
    chart = result.get_json()
    patches = page["overrides"] + [
        dict(gid="axes_0.lines_0", prop="linewidth", value=1),
        dict(gid="axes_0.lines_4", prop="linewidth", value=2.75),
        dict(gid="axes_0.lines_4", prop="color", value="#23796D"),
        dict(gid="axes_0.legend", prop="fontsize", value=24),
        dict(gid="axes_0.legend.texts_2", prop="text", value="Edited caption"),
    ]
    if project_name == "gLineSymbol":
        patches.append(dict(gid="axes_0.lines_1", prop="markersize", value=12))
    hot = _render(client, chart, patches, file=source)
    lines, captions = lines_and_labels(hot)
    assert [n for n, _ in lines] == [8, 2, 10, 9, 9]
    assert all("stroke-width: 2.75" in style for _, style in lines if style)
    assert "#23796d" in lines[4][1]
    assert captions == [expected[0], expected[1], "Edited caption", expected[3]]
    response = post_origin_copy(client, source, page, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    asset, cold = upload(read_origin_copy(saved))
    if project_name == "gLineSymbol":
        series = cold["chart"]["model"]["series"][0]
        assert series["style"]["markersize"] == 12
        assert [m["shape"] for m in series["row_groups"]["symbols"]["markers"]][:5] == [
            "s",
            "o",
            "^",
            "v",
            "D",
        ]
        # Inspect the actual SVG shape and pen clearance at the product entry point.
        root = ET.fromstring(hot["svg"])
        line = root.find(".//*[@id='axes_0.lines_0']")
        sq = line.find(f"{NS}defs/{NS}path")
        assert max(abs(float(v)) for v in NUMBER.findall(sq.get("d"))) == pytest.approx(6.12)
        stroke = _stroke_group(root, "axes_0.lines_0").find(f"{NS}path")
        ends = [float(v) for v in NUMBER.findall(stroke.get("d"))]
        points = [(float(n.get("x")), float(n.get("y"))) for n in line.findall(f".//{NS}use")]
        assert min(math.dist(ends[:2], centre) for centre in points) == pytest.approx(
            0.82 * 12, abs=1e-5
        )
    assert cold["chart"]["model"]["dataset"]["columns"] == cols
    assert [
        entry.get("group_label", False)
        for entry in cold["chart"]["binding"]["legend"][0]["entries"]
    ] == [True, True, False, True]
    assert lines_and_labels(_render(client, cold["chart"], cold["overrides"], file=asset)) == (
        lines,
        captions,
    )
    assert (
        next(
            e["value"]
            for e in cold["overrides"]
            if e["gid"] == "axes_0.legend" and e["prop"] == "fontsize"
        )
        == 24
    )

    # Native ordinal formulas keep their rows when a worksheet group disappears.
    # A formerly detached literal keeps its text even with no swatch.
    cols["Book1_C"] = [levels[0]] * len(group)
    table = worksheet_tsv(cols)
    result = post_origin_binding(client, asset, cold["chart"], dataset_text=table)
    assert result.status_code == 200, result.get_json()
    chart = result.get_json()
    edits = cold["overrides"] + [dict(gid="axes_0.legend", prop="fontsize", value=12)]
    hot = _render(client, chart, edits, file=asset)
    lines, captions = lines_and_labels(hot)
    assert [n for n, _ in lines] == [38] and captions == [levels[0], "@@@", "Edited caption", "@@@"]
    result = post_origin_copy(client, asset, cold, chart=chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    asset, cold = upload(read_origin_copy(saved))
    assert lines_and_labels(_render(client, cold["chart"], cold["overrides"], file=asset)) == (
        lines,
        captions,
    )

    if project_name == "gLineSymbol":
        # The next five ordinals are stroke glyphs. Each worksheet row produces
        # one mark even when a group has only three observations.
        cols["Book1_C"] = [f"Group {i % 10 + 1}" for i in range(len(group))]
        table = worksheet_tsv(cols)
        result = post_origin_binding(client, asset, cold["chart"], dataset_text=table)
        assert result.status_code == 200, result.get_json()
        chart = result.get_json()
        hot = _render(client, chart, cold["overrides"], file=asset)
        assert [n for n, _ in lines_and_labels(hot)[0]] == [4] * 8 + [3] * 2
        root = ET.fromstring(hot["svg"])
        for ordinal, strokes in enumerate([2, 2, 4, 1, 1], 5):
            glyph = root.find(f".//*[@id='axes_0.lines_{ordinal}']/{NS}defs/{NS}path")
            assert glyph.get("d").count("M") == strokes


@pytest.mark.parametrize("legacy", [False, True], ids=["shared-shape", "archived-circle"])
def test_cluster_scatter_rebinds_numeric_groups_and_saves_palette_and_shared_size(
    project, monkeypatch, legacy
):

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/clusterscatters.opju"
    original = fixture.read_bytes()

    upload = partial(import_origin_page, client, "clusterscatters.opju", statuses=(200, 201))

    def dots(render):
        root = ET.fromstring(render["svg"])
        groups = []
        for line in root.iter():
            if not re.fullmatch(r"axes_0\.lines_\d+", line.get("id", "")):
                continue
            pts = [(p.get("x"), p.get("y"), p.get("style")) for p in line.iter(f"{NS}use")]
            path = line.find(f"{NS}path")
            assert path is not None
            rays = re.findall(
                rf"M ({NUMBER.pattern}) ({NUMBER.pattern})  L ({NUMBER.pattern}) ({NUMBER.pattern})",
                path.get("d"),
                re.I,
            )
            assert len(rays) == len(pts)
            mean = tuple(sum(float(p[dim]) for p in pts) / len(pts) for dim in (0, 1))
            for (cx, cy, x, y), pt in zip(rays, pts, strict=True):
                assert (float(cx), float(cy)) == pytest.approx(mean, abs=1e-5)
                assert (float(x), float(y)) == pytest.approx(tuple(map(float, pt[:2])), abs=1e-5)
            groups.append(pts)
        return groups

    with monkeypatch.context() as mp:
        if legacy:
            read = originrowgroups.scatter

            def single_marker(*args):
                group, *rest = read(*args)
                group["symbols"] = {
                    "markers": [dict(shape="o", width=1.16, height=1.16, offset_y=0)]
                }
                return group, *rest

            mp.setattr(originrowgroups, "scatter", single_marker)
        source, page = upload(original)
    assert page["omissions"] == ["centroid_symbol"]
    chart = page["chart"]
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    initial = dots(_render(client, chart, page["overrides"], file=source))
    assert [len(points) for points in initial] == [50, 62, 38]
    assert all(
        ink in point[2]
        for ink, points in zip(("#515151", "#f14040", "#1a6fdf"), initial, strict=True)
        for point in points
    )
    cols["Book1_C"][0] = 3
    cols["Book1_B"][1] = 0.875
    table = worksheet_tsv(cols)
    bind = post_origin_binding(client, source, chart, dataset_text=table)
    assert bind.status_code == 200, bind.get_json()
    updated = bind.get_json()
    patches = page["overrides"] + [
        dict(gid="axes_0.lines_1", prop="color", value="#993072"),
        dict(gid="axes_0.lines_2", prop="markersize", value=9),
    ]
    if not legacy:
        # Two groups share one native shape control. The later edit wins for both
        # the inspector and the saved DataPlot, without moving any observation.
        patches.extend(
            [
                dict(gid="axes_0.lines_0", prop="marker", value="s"),
                dict(gid="axes_0.lines_1", prop="marker", value="^"),
            ]
        )
    hot = _render(client, updated, patches, file=source)
    expected_shape = "o" if legacy else "^"
    for i in range(3):
        assert _values(_element(hot, f"axes_0.lines_{i}"))["marker"] == expected_shape
    if not legacy:
        root = ET.fromstring(hot["svg"])
        for i in range(3):
            line = root.find(f".//*[@id='axes_0.lines_{i}']")
            stamp = next(line.iter(f"{NS}use"))
            ref = stamp.get("{http://www.w3.org/1999/xlink}href").removeprefix("#")
            glyph = root.find(f".//*[@id='{ref}']")
            vertices = [
                tuple(map(float, pair))
                for pair in re.findall(
                    rf"[ML] ({NUMBER.pattern}) ({NUMBER.pattern})", glyph.get("d"), re.I
                )
            ]
            # The 9-point triangle in the native 600-dpi graph extends 59
            # device units above the observation and 29 below it.
            assert len(vertices) == 3
            assert min(y for _, y in vertices) == pytest.approx(-7.08, abs=0.12)
            assert max(y for _, y in vertices) == pytest.approx(3.48, abs=0.12)
    points = dots(hot)
    assert [len(g) for g in points] == [39, 49, 62]
    assert all("#993072" in point[2] for point in points[1])
    assert points[0][0][:2] == initial[0][0][:2]
    assert points[1][0][0] == initial[0][1][0] and points[1][0][1] != initial[0][1][1]
    response = post_origin_copy(client, source, page, chart=updated, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    dest, cold = upload(read_origin_copy(saved))
    model = cold["chart"]["model"]
    assert model["series"][0]["row_groups"]["symbols"]["fixed_shape"] == expected_shape
    assert model["series"][0]["style"]["markersize"] == 9
    assert model["dataset"]["columns"] == cols
    assert dots(_render(client, cold["chart"], cold["overrides"], file=dest)) == points
    assert fixture.read_bytes() == original


_ENGINE = dict(tavotto="t", matplotlib="m", numpy="n")


def _centroid_pens(raw):
    """The centroid settings block of the only graph, and the three pen words in it."""
    seen = []
    read = originrowgroups.scatter
    with pytest.MonkeyPatch.context() as mp:

        def spy(data, start, stop, ids, record):
            packet = opju.plot_column_bindings(data, start, stop, ids, (0x74, 0x72)).packet
            _, body, _ = originrowgroups.point_lists(packet, (0x74, 0x72))
            seen.append(bytes(body))
            return read(data, start, stop, ids, record)

        mp.setattr(originrowgroups, "scatter", spy)
        originchart.import_page(raw, _ENGINE, page="Graph1")
    body = seen[0]
    at = body.find(bytes.fromhex("9511111103000100")) + 12
    return body, at


@pytest.mark.parametrize("width", [0.1, 1.1, 4.0])
@pytest.mark.parametrize(
    "name, gid, gids, word",
    [
        (
            "clusterscatters",
            "axes_0.lines_0",
            ["axes_0.lines_0", "axes_0.lines_1", "axes_0.lines_2"],
            10,
        ),
        ("clusterellipse", "axes_0.fill_0", ["axes_0.fill_0"], 12),
    ],
    ids=["spokes", "prediction-ellipses"],
)
def test_centroid_line_width_is_written_into_its_own_pen_word(
    project, name, gid, gids, word, width
):
    client, _ = project
    original = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    upload = partial(import_origin_page, client, f"{name}.opju", statuses=(200, 201))
    source, page = upload(original)
    patches = page["overrides"] + [dict(gid=gid, prop="linewidth", value=width)]
    hot = _render(client, page["chart"], patches, file=source)
    response = post_origin_copy(
        client, source, page, chart=page["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    assert not saved.get("not_saved")
    copied = read_origin_copy(saved)

    before, at = _centroid_pens(original)
    after, _ = _centroid_pens(copied)
    changed = {i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b}
    assert changed and changed <= {at + word, at + word + 1}
    assert struct.unpack_from("<H", after, at + word)[0] == round(width * 500)

    dest, cold = upload(copied)
    reopened = _render(client, cold["chart"], cold["overrides"], file=dest)
    for target in gids:
        assert _values(_element(reopened, target))["linewidth"] == width


@pytest.mark.parametrize(
    "name, kind, word",
    [("clusterscatters", "spokes", 10), ("clusterellipse", "ellipse", 12)],
)
def test_centroid_pen_words_are_read_independently(name, kind, word):
    """Origin draws each line kind from its own word; the three need not agree."""
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    seen = []
    read = originrowgroups.scatter

    def spy(data, start, stop, ids, record):
        result = read(data, start, stop, ids, record)
        seen.append(result)
        return result

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(originrowgroups, "scatter", spy)
        originchart.import_page(raw, _ENGINE, page="Graph1")
        span, offset = seen[-1][1], seen[-1][4]
        size, start = opju.varint(raw, span[0])
        packet = bytearray(raw[start : start + size])
        for other, value in ((10, 1500), (12, 2000), (14, 2500)):
            originwrite._replace_sparse(
                packet, offset - word + other, struct.pack("<H", value), allow_resize=True
            )
        edited = originwrite.ProjectEdits({span: originwrite._varbytes(len(packet)) + packet})
        originchart.import_page(edited.apply(raw), _ENGINE, page="Graph1")
    group, *_, ellipse, _ = seen[-1]
    width = group["spokes"]["linewidth"] if kind == "spokes" else ellipse["linewidth"]
    assert width == {10: 3.0, 12: 4.0}[word]


def test_delaunay_topology_follows_observations_through_native_copy(project):
    import numpy as np
    from PIL import Image

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/Delaunay.opju"
    original = fixture.read_bytes()

    upload = partial(import_origin_page, client, "Delaunay.opju", statuses=(200, 201))

    def graph(render):
        element = _element(render)
        assert element["data_fingerprint"]["parts"]["xy"]["shape"] == [100, 2]
        assert len(element["geometry"]["paths"]) == 284
        line = ET.fromstring(render["svg"]).find(".//*[@id='axes_0.lines_0']")
        points = [(p.get("x"), p.get("y")) for p in line.findall(".//{*}use")]
        assert len(set(points)) == len(points) == 100
        ids = {xy: i for i, xy in enumerate(points)}
        stroke = line.find("{*}path")
        pairs = re.findall(r"M (\S+) (\S+)\s+L (\S+) (\S+)", stroke.get("d"))
        edges = {tuple(sorted((ids[a, b], ids[c, d]))) for a, b, c, d in pairs}
        assert len(edges) == len(pairs) == 284
        return points, edges

    file, page = upload(original)
    chart = page["chart"]
    assert not page["omissions"]
    assert chart["model"]["series"][0]["connection"] == "delaunay"
    assert chart["binding"]["legend"][0]["entries"][0]["series"] == "plot1"
    initial = _render(client, chart, page["overrides"], file=file)
    first, edges = graph(initial)
    # Use the graph's own original preview. The other indexed PNG belongs to
    # the workbook, and the free Viewer draws row pairs for this plot type.
    [(name, _, [layer], end)] = opju.read_graphs(original)[0]
    assert name == "Graph2"
    [(a, z)] = [(a, z) for a, z in opju.preview_directory(original)[2] if layer < a < z <= end]
    with Image.open(io.BytesIO(original[a:z])) as preview:
        assert preview.size == (200, 150)
        red, green, blue = np.asarray(preview.convert("RGB"), dtype=int).transpose(2, 0, 1)
    red_pixels = np.argwhere((red - blue > 55) & (red - green > 55))[:, ::-1] + 0.5
    blue_pixels = np.argwhere((blue - red > 40) & (blue - green > 40))[:, ::-1] + 0.5
    viewbox = ET.fromstring(initial["svg"]).get("viewBox").split()
    screen = np.asarray(first, dtype=float) * [200, 150] / np.asarray(viewbox[2:], dtype=float)
    assert np.linalg.norm(screen[:, None] - red_pixels, axis=2).min(axis=1).max() < 1
    for left, right in edges:
        chord = screen[right] - screen[left]
        fractions = np.linspace(0.15, 0.85, 13)
        # Sample the blue interior beyond the red marker at either endpoint.
        fractions = fractions[np.minimum(fractions, 1 - fractions) * np.linalg.norm(chord) >= 2]
        assert len(fractions) > 0
        probes = screen[left] + fractions[:, None] * chord
        distance = np.linalg.norm(probes[:, None] - blue_pixels, axis=2).min(axis=1)
        assert distance.mean() < 0.9, (left, right)
    rescaled = _render(
        client,
        chart,
        page["overrides"] + [dict(gid="axes_0", prop="xlim", value=[6, 24])],
        file=file,
    )
    assert graph(rescaled)[1] == edges
    assert sorted(i for pair in edges if 44 in pair for i in pair if i != 44) == [
        33,
        34,
        43,
        45,
        53,
        54,
    ]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book1_B"][44] = 17.25
    rows = zip(*columns.values(), strict=True)
    table = "\n".join(["\t".join(columns), *("\t".join(map(str, row)) for row in rows)])
    changed = post_origin_binding(client, file, chart, dataset_text=table)
    assert changed.status_code == 200, changed.get_json()
    new_chart = changed.get_json()
    edits = page["overrides"] + [dict(gid="axes_0.lines_0", prop="color", value="#157A66")]
    hot = _render(client, new_chart, edits, file=file)
    moved, new_edges = graph(hot)
    assert [i for i in range(100) if first[i] != moved[i]] == [44]
    assert sorted(i for pair in new_edges if 44 in pair for i in pair if i != 44) == [
        63,
        64,
        73,
        74,
        75,
    ]
    assert len(edges - new_edges) == len(new_edges - edges) == 8
    result = post_origin_copy(client, file, page, chart=new_chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    assert saved["preview"] == "updated"
    candidate = read_origin_copy(saved)
    (_, _, [layer], stop), *_ = opju.read_graphs(candidate)[0]
    [(a, z)] = [(a, z) for a, z in opju.preview_directory(candidate)[2] if layer < a < z <= stop]
    with Image.open(io.BytesIO(candidate[a:z])) as preview:
        r, g, b = np.asarray(preview.convert("RGB"), dtype=int).transpose(2, 0, 1)
        assert np.count_nonzero((g - r > 25) & (g > b)) > 100
        assert not ((b - r > 40) & (b - g > 40)).any()
    dest, reopened = upload(candidate)
    model = reopened["chart"]["model"]
    assert model["dataset"]["columns"] == columns
    assert model["series"][0]["style"]["color"] == "#157A66"
    assert graph(_render(client, reopened["chart"], reopened["overrides"], file=dest)) == (
        moved,
        new_edges,
    )
    assert fixture.read_bytes() == original


def test_before_after_bars_keep_scores_names_and_native_group_style(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BeAfBar.opju").read_bytes()

    def upload(name, data):
        return import_origin_page(client, f"{name}.opju", data)

    def check(rendered, changed):
        root = ET.fromstring(rendered["svg"])

        def element(gid, tag):
            return root.find(f".//*[@id='{gid}']/{NS}{tag}")

        # Independent native page coordinates from Origin Viewer's EMF, in points.
        bounds = (
            [[211.44, 506.04, 279.60, 523.20], [542.04, 508.08, 660.00, 521.04]]
            if changed
            else [[198.84, 506.04, 279.60, 523.20], [542.04, 506.04, 635.16, 523.20]]
        )
        for axis, expected in enumerate(bounds):
            path = element(f"axes_{axis}.barseries_0.bar_0", "path")
            numbers = [float(v) for v in path.get("d").split() if v not in ("M", "L", "z")]
            xs, ys = numbers[::2], numbers[1::2]
            assert [min(xs), min(ys), max(xs), max(ys)] == pytest.approx(expected, abs=0.12)
        captions = [t.text for t in root.iter(NS + "text")]
        assert len(captions) == 82
        # Origin 画了左右两个轴标题
        assert captions.count("Pre-module Score") == 1
        assert captions.count("Amy-L" if changed else "Amy") == 2
        assert element("fig.texts_1", "text").text == ("13.5" if changed else "12")
        assert element("fig.texts_22", "text").text == ("19" if changed else "15")
        assert element("fig.texts_21", "text").text == (
            "Updated score" if changed else "Post-module Score"
        )
        paint = [node.get("id") for node in root.iter() if node.get("id")]
        outlines = [paint.index(f"axes_2.lines_{i}") for i in range(20, 60)]
        connectors = [paint.index(f"axes_2.lines_{i}") for i in range(20)]
        assert max(outlines) < min(connectors)
        assert max(connectors) < min(paint.index(f"axes_2.lines_{i}") for i in (60, 61))
        for index in (60, 61):
            uses = list(root.find(f".//*[@id='axes_2.lines_{index}']").iter(NS + "use"))
            assert len(uses) == 20
            href = uses[0].get("{http://www.w3.org/1999/xlink}href")
            glyph = root.find(f".//*[@id='{href[1:]}']")
            assert "stroke:" not in uses[0].get("style", "") + glyph.get("style", "")
            if index == 60 and changed:
                # An independently edited name-bearing scatter keeps its own size and shape.
                assert glyph.get("d").split().count("M") == 2
            else:
                # The native 1 pt circle spans ten 600-dpi device units and has no border.
                radius = float(glyph.get("d").split()[2])
                assert 2 * radius == pytest.approx(1.2, abs=0.05)
        for i in range(20):
            path = element(f"axes_2.lines_{i}", "path")
            assert ("stroke: #912a45" if changed else "stroke: #000000") in path.get("style")
        if changed:
            assert element("fig.texts_2", "text").text == "13.12346"
            assert element("fig.texts_23", "text").text == "1.23457E−4"
            markers = [root.find(f".//*[@id='axes_2.lines_{i}']//{NS}use") for i in range(20, 60)]
            elements = {e["gid"]: e for e in rendered["manifest"]["elements"]}
            for i, marker in enumerate(markers):
                fields = elements[f"axes_2.lines_{20 + i}"]["editable"]
                choice = next(field for field in fields if field["prop"] == "marker")
                assert choice["value"] == "*" and choice["marker_current"]["kind"] == "path"
                assert ("#515151" if i < 20 else "#184eb2") in marker.get("style").lower()
                href = marker.get("{http://www.w3.org/1999/xlink}href")
                glyph = root.find(f".//*[@id='{href[1:]}']")
                vertices = [float(v) for v in glyph.get("d").split() if v not in ("M", "L", "z")]
                # The eighth native glyph has four component strokes. Both sets of
                # twenty endpoints follow the final choice, keeping their own ink.
                assert glyph.get("d").split().count("M") == 4
                assert max(vertices[::2]) - min(vertices[::2]) == pytest.approx(3.645, abs=0.01)

    asset, page = upload("BeforeAfter", raw)
    chart, patches = page["chart"], page["overrides"].copy()
    model = chart["model"]
    assert len(model["axes"]) == 3
    bars = [s for s in model["series"] if s.get("orientation") == "horizontal"]
    assert [s["fill_scale"]["column"] for s in bars] == ["Book1_B@2", "Book1_D@2"]
    (pairs,) = (s for s in model["series"] if "marker_gap" in s.get("row_groups", {}))
    assert pairs["row_groups"]["profile_columns"] == ["Book1_E@2", "Book1_F@2"]
    check(_render(client, chart, patches, file=asset), False)
    columns = {
        k: model["dataset"]["columns"][k].copy() for k in (f"Book1_{key}@2" for key in "ABCDEFGH")
    }
    columns["Book1_B@2"][0], columns["Book1_D@2"][0] = 13.5, 19
    columns["Book1_B@2"][1], columns["Book1_D@2"][1] = 13.123456789012, 0.000123456789012
    columns["Book1_A@2"][0] = columns["Book1_C@2"][7] = "Amy-L"
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches.extend(
        dict(gid=gid, prop=prop, value=value)
        for gid, prop, value in (
            ("axes_0", "xlim", [0, 40]),
            ("axes_1.barseries_0", "bar_thickness", 0.6),
            ("fig.texts_21", "text", "Updated score"),
            ("axes_2.lines_6", "color", "#912a45"),
            ("axes_2.lines_12", "linewidth", 12),
            ("axes_2.lines_23", "markersize", 3),
            ("axes_2.lines_41", "color", "#184eb2"),
            ("axes_2.lines_23", "marker", "o"),
            ("axes_2.lines_54", "marker", "*"),
            ("axes_2.lines_60", "marker", "+"),
            ("axes_2.lines_60", "markersize", 4),
        )
    )
    hot = _render(client, chart, patches, file=asset)
    check(hot, True)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    new_asset, cold = upload("Reopened", read_origin_copy(receipt))
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    check(_render(client, cold["chart"], cold["overrides"], file=new_asset), True)


@pytest.mark.parametrize("archive", ["early-pairs", "shared-endpoints", "independent-scatters"])
def test_archived_pair_marker_edits_survive_the_verified_preview(project, monkeypatch, archive):

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/BeAfBar.opju"
    original = fixture.read_bytes()
    read = originchart.import_selected_page

    def prior(*args, **kwargs):
        source, chart, edits, omissions = read(*args, **kwargs)
        for sr in chart["model"]["series"]:
            if archive != "independent-scatters" and sr.pop("marker_geometry", None):
                del sr["style"]["markeredgewidth"]
            group = sr.get("row_groups", {})
            group.pop("zorder", None)
            symbols = group.get("symbols")
            if symbols and archive == "early-pairs":
                symbols.update(markers=originrowgroups.filled_markers(), fixed_shape="s")
                sr["style_sources"].pop("marker", None)
        return source, chart, edits, omissions

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", prior)
        uploaded = client.post("/api/assets/import?name=archived.opju", data=original)
    assert uploaded.status_code == 201, uploaded.get_json()
    asset = uploaded.get_json()
    page = asset["imported_chart"]
    chart = page["chart"]
    edits = [*page["overrides"], dict(gid="fig.texts_21", prop="text", value="Retained score")]
    if archive != "early-pairs":
        edits.append(dict(gid="axes_2.lines_45", prop="marker", value="*"))

    def save():
        rendered = _render(client, chart, edits, file=asset["id"])
        return post_origin_copy(
            client, asset["id"], page, chart=chart, patches=edits, render=rendered
        )

    reply = save()
    assert reply.status_code == 409, reply.get_json()
    body = reply.get_json()
    assert body["code"] == "origin_copy_symbol_layout", body
    updates = body["params"]["symbols"]
    assert len(updates) == (2 if archive == "independent-scatters" else 4)
    for sr in chart["model"]["series"]:
        sr.update(updates.get(sr["id"], {}))
    saved = save()
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    raw = read_origin_copy(receipt)
    result = client.post("/api/assets/import?name=saved.opju", data=raw).get_json()
    reopened = result["imported_chart"]
    cold = _render(client, reopened["chart"], reopened["overrides"], file=result["id"])
    assert _values(_element(cold, "fig.texts_21"))["text"] == "Retained score"
    assert _values(_element(cold, "axes_2.lines_25"))["marker"] == (
        "s" if archive == "early-pairs" else "*"
    )
    assert fixture.read_bytes() == original


def test_paired_observations_keep_each_ordinate_through_native_copy(project):

    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/BeAf2Ys.opju").read_bytes()

    def upload(name, raw):
        return import_origin_page(client, f"{name}.opju", raw)

    def check_third_row(render, expected, ink):
        svg = ET.fromstring(render["svg"])
        rows = [svg.find(f".//*[@id='axes_0.lines_{i}']") for i in range(7)]
        assert all(row is not None and len(list(row.iter(NS + "use"))) == 2 for row in rows)
        path = _stroke_group(svg, "axes_0.lines_2").find(NS + "path")
        assert "stroke: " + ink in path.get("style").lower()
        xy = [float(v) for v in path.get("d").split() if v not in ("M", "L")]
        # Independent coordinates measured from the free Viewer's vector page, in points.
        assert xy == pytest.approx(expected, abs=0.065)

    asset, page = upload("BeforeAfter", original)
    chart = page["chart"]
    model = chart["model"]
    (series,) = model["series"]
    assert series["row_groups"]["profile_axes"] == ["axis", "right"]
    assert series["row_groups"]["profile_columns"] == ["Book1_A", "Book1_B"]
    assert "column" not in series["row_groups"]
    assert [a["ylim"] for a in model["axes"]] == [[-3, 9], [0, pytest.approx(0.6)]]
    check_third_row(
        _render(client, chart, page["overrides"], file=asset),
        [269.88, 110.28, 533.04, 455.76],
        "#666699",
    )
    for owners in (["axis"], ["axis", "unknown"]):
        invalid = copy.deepcopy(model)
        invalid["series"][0]["row_groups"]["profile_axes"] = owners
        with pytest.raises(chartmodel.ChartModelError, match="unresolved profile ordinate"):
            chartmodel.validate_model(invalid)

    columns = model["dataset"]["columns"]
    before, after = (columns[k].copy() for k in ("Book1_A", "Book1_B"))
    before[2], after[2] = 4.25, 0.625
    text = "\n".join(
        ["Book1_A\tBook1_B", *(f"{x}\t{y}" for x, y in zip(before, after, strict=True))]
    )
    bound = post_origin_binding(client, asset, chart, dataset_text=text)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches = [
        *page["overrides"],
        dict(gid="axes_0", prop="ylim", value=[-5, 10]),
        dict(gid="axes_1", prop="ylim", value=[0, 1]),
        dict(gid="axes_0.lines_2", prop="color", value="#a81959"),
    ]
    hot = _render(client, chart, patches, file=asset)
    expected = [269.88, 231.24, 533.04, 227.64]
    check_third_row(hot, expected, "#a81959")
    saved = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    fresh, cold = upload("Reopened", read_origin_copy(receipt))
    assert cold["chart"]["model"]["dataset"]["columns"] == chart["model"]["dataset"]["columns"]
    check_third_row(
        _render(client, cold["chart"], cold["overrides"], file=fresh), expected, "#a81959"
    )


def test_measurement_profiles_bind_rows_and_roundtrip_native_pens(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Schoeller.opju").read_bytes()

    def upload(name, blob):
        return import_origin_page(client, f"{name}.opju", blob)

    asset, page = upload("Schoeller", raw)
    chart = page["chart"]
    model = chart["model"]
    series, means = model["series"]
    assert means["id"] == "profile_means"
    group = series["row_groups"]
    names = group["profile_columns"]
    assert names == [f"Book1_{key}" for key in "BCDEFGH"]
    assert model["axes"][0]["yscale"] == "log"
    assert model["axes"][0]["ylabel"] == "Ca (meq/L)"
    assert [e["member"] for e in chart["binding"]["legend"][0]["entries"]] == list(range(9))
    table = {k: model["dataset"]["columns"][k].copy() for k in [group["column"], *names]}
    table["Book1_A"][4] = "P-05α"
    table["Book1_D"][4] = 3.21
    rows = [
        "\t".join(table),
        *("\t".join(map(str, row)) for row in zip(*table.values(), strict=True)),
    ]
    response = post_origin_binding(client, asset, chart, dataset_text="\n".join(rows))
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_4", prop="color", value="#167070"),
        dict(gid="axes_0.lines_3", prop="marker", value="o"),
        dict(gid="axes_0.lines_2", prop="markersize", value=11),
        dict(gid="axes_0.lines_1", prop="linewidth", value=3.5),
    ]
    hot = _render(client, chart, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    fresh, cold = upload("Reopen", read_origin_copy(receipt))
    reopened = cold["chart"]["model"]
    series, _means = reopened["series"]
    group = series["row_groups"]
    for key, values in table.items():
        assert reopened["dataset"]["columns"][key] == values
    assert group["symbols"]["fixed_shape"] == "o"
    assert group["colors"][4].lower() == "#167070"
    assert series["style"] == {"linewidth": 3.5, "markersize": 11}
    xs, ys = chartmodel.series_coordinates(series, reopened["dataset"]["columns"])
    assert xs == list(range(1, 8)) * 9
    assert ys == [v for row in zip(*(table[k] for k in names), strict=True) for v in row]
    replay = _render(client, cold["chart"], cold["overrides"], file=fresh)
    assert _values(_element(replay, "axes_0.legend.texts_4"))["text"] == "P-05α"
    for i in range(9):
        gid = f"axes_0.lines_{i}"
        assert _values(_element(hot, gid)) == _values(_element(replay, gid))


def test_repeated_well_name_has_two_disconnected_profiles_and_one_legend_key(project):
    from tavotto.engine import origincategories, originchart, originwrite

    raw = (Path(__file__).parent / "fixtures/origin/originlab/Schoeller.opju").read_bytes()
    _, _, records, _ = originchart.select_page(raw, None)
    changed = originwrite._assemble(
        raw, origincategories.rewrite(raw, records["Book1_A"], {4: "TBA-30"})
    )
    client, _ = project
    response = client.post("/api/assets/import?name=Shared.opju", data=changed)
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    page = asset["imported_chart"]
    replay = _render(client, page["chart"], page["overrides"], file=asset["id"])
    svg = ET.fromstring(replay["svg"])
    group = svg.find(".//*[@id='axes_0.lines_0']")
    assert group is not None
    path = _stroke_group(svg, "axes_0.lines_0").find(NS + "path").get("d").split()
    assert path.count("M") == 2 and path.count("L") == 12
    assert len(list(group.iter(NS + "use"))) == 14
    assert [_values(_element(replay, f"axes_0.legend.texts_{i}"))["text"] for i in (0, 4, 8)] == [
        "TBA-30",
        "TBA-11",
        "@@@",
    ]


def test_origin_prediction_ellipses_follow_their_scatter_through_native_copy(project):
    import numpy as np

    from tavotto.engine import chartmodel, chartregions

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/clusterellipse.opju"
    original = fixture.read_bytes()

    upload = partial(import_origin_page, client, "Groups.opju")

    def rings(render):
        svg = ET.fromstring(render["svg"])
        paint = [item.get("id") for item in svg.iter()]
        assert paint.index("axes_0.fill_0") < paint.index("axes_0.lines_0")
        return [
            (p.get("d"), p.get("style"))
            for p in svg.findall(".//*[@id='axes_0.fill_0']/" + NS + "path")
        ]

    asset, page = upload(original)
    assert not page["omissions"]
    chart = page["chart"]
    model = chart["model"]
    observations, region = model["series"]
    cols = copy.deepcopy(model["dataset"]["columns"])
    assert model["axes"][0]["rect"] == pytest.approx([109.44, 22.68, 607.68, 489.24])
    assert region["region"]["source"] == observations["id"]
    paths = list(chartregions.prediction_paths(region, cols, observations))
    level = np.asarray(cols["Book1_C"])
    xy = np.column_stack((cols["Book1_A"], cols["Book1_B"]))
    # Squared Mahalanobis radii measured from the three contours in the
    # author's embedded 200 x 153 page preview. The large-sample 5.991
    # contour and the confidence region of the mean both miss this interval.
    for (i, path), measured in zip(paths, (6.664, 6.504, 6.881), strict=True):
        points = xy[level == i + 1]
        assert len(points) == (50, 62, 38)[i]
        delta = np.asarray(path[:24:3]) - points.mean(axis=0)
        q = np.einsum("ij,jk,ik->i", delta, np.linalg.inv(np.cov(points.T)), delta)
        assert np.all(abs(q - measured) < 0.04)

    before = rings(_render(client, chart, page["overrides"], file=asset))
    assert all(
        f"stroke: {color}" in style and "fill-opacity: 0.5" in style
        for (_, style), color in zip(before, ("#515151", "#f14040", "#1a6fdf"), strict=True)
    )
    cols["Book1_A"][0] += 0.75
    cols["Book1_B"][0] += 0.4
    table = worksheet_tsv(cols)
    response = post_origin_binding(client, asset, chart, dataset_text=table)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    patches = [
        *page["overrides"],
        dict(gid="axes_0.lines_1", prop="color", value="#7334A6"),
        dict(gid="axes_0.lines_1", prop="markersize", value=12),
    ]
    hot = _render(client, chart, patches, file=asset)
    after = rings(hot)
    assert before[0][0] != after[0][0] and before[0][1] == after[0][1]
    assert before[1][0] == after[1][0] and "stroke: #7334a6" in after[1][1]
    assert "fill: #ceb7df" in after[1][1] and before[2] == after[2]
    response = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    dest, cold = upload(read_origin_copy(saved))
    assert cold["chart"]["model"]["dataset"]["columns"] == cols
    assert _render(client, cold["chart"], cold["overrides"], file=dest)["svg"] == hot["svg"]

    # A panel brush override detaches the fill from its group's automatic tint.
    # There is no confirmed native field for this separate brush.
    override = [*patches, dict(gid="axes_0.fill_0", prop="facecolor", value="#2B7F66")]
    brush = _render(client, chart, override, file=asset)
    assert all("fill: #2b7f66" in style for _, style in rings(brush))
    response = post_origin_copy(client, asset, page, chart=chart, patches=override, render=brush)
    noted_origin_copy(response, ("axes_0.fill_0", "facecolor", "unsupported"))
    assert fixture.read_bytes() == original

    invalid = copy.deepcopy(model)
    invalid["series"][1]["region"]["source"] = "missing"
    with pytest.raises(chartmodel.ChartModelError):
        chartmodel.validate_model(invalid)


def test_prediction_ellipse_singular_groups_keep_subsequent_palette_slots():
    from tavotto.engine import chartregions

    series = dict(x="x", y="y", region=dict(level=0.95))
    source = dict(row_groups=dict(column="group"))
    # One observation, a perfectly collinear group, then a full-rank sample.
    cols = dict(group=[1, 2, 2, 2, 3, 3, 3], x=[0, 1, 2, 3, 0, 2, 0], y=[0, 3, 6, 9, 0, 0, 3])
    ((index, path),) = chartregions.prediction_paths(series, cols, source)
    assert index == 2 and path[0] == path[-1]


@pytest.mark.parametrize("units", [(1e200, 1e-200), (1e-200, 1e200)])
def test_prediction_ellipse_is_invariant_to_worksheet_units(units):
    from tavotto.engine import chartregions

    series = dict(x="x", y="y", region=dict(level=0.95))
    source = dict(row_groups=dict(column="group"))

    def contour(sx, sy):
        cols = dict(x=[0, sx, 0, sx], y=[0, 0, sy, sy], group=[1] * 4)
        ((_, ring),) = chartregions.prediction_paths(series, cols, source)
        return [v for x, y in ring for v in (x / sx, y / sy)]

    assert contour(*units) == pytest.approx(contour(1, 1))


@pytest.mark.parametrize("shape", ["<", ">"])
def test_grouped_open_line_symbols_save_a_newly_picked_shape(project, shape):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/MeanRef.opju").read_bytes()
    file, panel = import_origin_page(client, "marks.opju&page=Graph2", raw)
    edits = [*panel["overrides"], dict(gid="axes_0.lines_0", prop="marker", value=shape)]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    other, cold = import_origin_page(
        client, "copy.opju&page=Graph2", read_origin_copy(saved.get_json())
    )
    assert _render(client, cold["chart"], cold["overrides"], file=other)["svg"] == hot["svg"]


def test_grouped_hollow_star_opens_as_a_star_and_stays_one_after_saving(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/MeanRef.opju").read_bytes()
    file, panel = import_origin_page(client, "marks.opju&page=Graph2", raw)
    edits = [*panel["overrides"], dict(gid="axes_0.lines_0", prop="marker", value="*")]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    data = read_origin_copy(saved.get_json())
    # 打开工程副本就是空心五角星；不改任何东西再存一次，重开仍是
    for name in ("star", "again"):
        other, page = import_origin_page(client, f"{name}.opju&page=Graph2", data)
        series = page["chart"]["model"]["series"][0]
        assert series["style"]["marker"] == "*"
        (star,) = [g for g in series["marker_geometry"] if g["shape"] == "*"]
        assert star["interior"] == "open" and _outline_points(star) > 8
        cold = _render(client, page["chart"], page["overrides"], file=other)
        assert cold["svg"] == hot["svg"]
        saved = post_origin_copy(
            client, other, page, chart=page["chart"], patches=page["overrides"], render=cold
        )
        assert saved.status_code == 201, saved.get_json()
        data = read_origin_copy(saved.get_json())


@pytest.mark.parametrize(
    "name", ["originlab/BoxStyle.opju", "originlab/BoxHist.opju", "originlab/2Ys_StackColLine.opju"]
)
def test_origin_files_without_hidden_lines_keep_every_shown_axis(project, name):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin" / name).read_bytes()
    _, page = import_origin_page(client, "frame.opju", raw)
    assert all("hidden_axis_lines" not in ax for ax in page["chart"]["model"]["axes"])


def test_origin_hidden_axis_line_is_not_drawn_while_its_marks_stay(project):
    """Both files were saved by Origin with Line > Show switched off on one edge."""
    client, _ = project
    folder = Path(__file__).parent / "fixtures/origin/originlab"
    for name, side in (("left_line_hidden", "left"), ("right_marks_only", "right")):
        raw = (folder / f"2Ys_StackColLine_{name}.opju").read_bytes()
        _, page = import_origin_page(client, f"{name}.opju", raw)
        assert page["chart"]["model"]["axes"][0]["hidden_axis_lines"] == [side]
        shown = {(p["gid"], p["prop"]): p["value"] for p in page["overrides"]}
        assert shown.get(("axes_0", f"spine_{side}"), True) is False


@pytest.mark.parametrize(
    "name,prop,value,side",
    [
        ("originlab/BoxStyle.opju", "spine_left", False, "left"),
        ("originlab/BoxStyle.opju", "spine_bottom", False, "bottom"),
        ("originlab/BoxStyle.opju", "ticks_right", True, "right"),
        # This page keeps the line's option word inside its tick display block.
        ("originlab/BoxHist.opju", "ticks_top", True, "top"),
        ("originlab/2Ys_StackColLine.opju", "ticks_right", True, "right"),
    ],
)
def test_origin_copy_writes_tick_marks_without_their_axis_line(project, name, prop, value, side):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin" / name).read_bytes()
    file, page = import_origin_page(client, "frame.opju", raw)
    patches = [*page["overrides"], dict(gid="axes_0", prop=prop, value=value)]
    hot = _render(client, page["chart"], patches, file=file)
    response = post_origin_copy(
        client, file, page, chart=page["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    _, reopened = import_origin_page(client, "saved.opju", read_origin_copy(response.get_json()))
    axes = reopened["chart"]["model"]["axes"][0]
    assert axes["hidden_axis_lines"] == [side]


@pytest.mark.parametrize("side", ["left", "right", "bottom", "top"])
@pytest.mark.parametrize("line,marks", [(False, True), (True, False), (True, True)])
def test_origin_copy_switches_each_edges_line_and_marks_apart(project, side, line, marks):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxStyle.opju").read_bytes()
    file, page = import_origin_page(client, "frame.opju", raw)
    patches = [
        *page["overrides"],
        dict(gid="axes_0", prop=f"spine_{side}", value=line),
        dict(gid="axes_0", prop=f"ticks_{side}", value=marks),
    ]
    hot = _render(client, page["chart"], patches, file=file)
    response = post_origin_copy(
        client, file, page, chart=page["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    _, reopened = import_origin_page(client, "saved.opju", read_origin_copy(response.get_json()))
    hidden = reopened["chart"]["model"]["axes"][0].get("hidden_axis_lines", [])
    assert hidden == ([] if line else [side])


def test_origin_copy_writes_a_line_width_that_rounds_on_the_page_scale(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/waterfallcolorfill.opju").read_bytes()
    file, page = import_origin_page(client, "fall.opju", raw)
    edits = [
        *page["overrides"],
        *(dict(gid=f"axes_0.collections_{n}", prop="linewidth", value=2.0) for n in (1, 3, 5)),
    ]
    hot = _render(client, page["chart"], edits, file=file)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()


def _plot_areas(manifest):
    return {
        el["gid"]: field["value"]
        for el in manifest["elements"]
        for field in el["editable"]
        if field["prop"] == "position" and el["gid"].startswith("axes_")
    }


def test_origin_copy_moves_the_plot_area_without_asking_about_page_grid_rounding(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/ColumnLine.opju").read_bytes()
    file, page = import_origin_page(client, "move.opju", raw)
    wanted = [0.2246, 0.2425, 0.6024, 0.5623]
    edits = [*page["overrides"], dict(gid="axes_0", prop="position", value=wanted)]
    hot = _render(client, page["chart"], edits, file=file)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    other, moved = import_origin_page(client, "moved.opju", read_origin_copy(response.get_json()))
    cold = _render(client, moved["chart"], moved["overrides"], file=other)
    # 页面单位约 1/600 英寸，重开后的位置最多差半格
    assert _plot_areas(cold["manifest"])["axes_0"] == pytest.approx(wanted, abs=2e-4)


def test_origin_copy_moves_one_plot_area_and_leaves_the_others(project):
    client, _ = project
    gid = "axes_1"
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    file, page = import_origin_page(client, "areas.opju", raw)
    before = _plot_areas(_render(client, page["chart"], page["overrides"], file=file)["manifest"])
    left, bottom, width, height = before[gid]
    wanted = [left + 0.0131, bottom + 0.0117, width * 0.9, height * 0.9]
    edits = [*page["overrides"], dict(gid=gid, prop="position", value=wanted)]
    hot = _render(client, page["chart"], edits, file=file)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    other, moved = import_origin_page(client, "back.opju", read_origin_copy(response.get_json()))
    after = _plot_areas(_render(client, moved["chart"], moved["overrides"], file=other)["manifest"])
    assert after[gid] == pytest.approx(wanted, abs=3e-4)
    for name, area in before.items():
        if name != gid:
            assert after[name] == pytest.approx(area, abs=2e-4)


def test_origin_rounding_stops_at_one_page_unit_and_one_point_step():
    fields = {
        ("axes_0", "position"): (None, (1000, 1000), "viewport"),
        ("axes_0.lines_0", "linewidth"): (None, 21, "points"),
        ("axes_0.lines_0", "color"): (None, 0, "color"),
    }
    replayed = {"axes_0": [0.2, 0.2, 0.5, 0.5]}
    near = dict(gid="axes_0", prop="position", value=[0.2004, 0.2, 0.5, 0.5])
    far = dict(near, value=[0.2016, 0.2, 0.5, 0.5])
    width = dict(gid="axes_0.lines_0", prop="linewidth", value=1.2345)
    ink = dict(gid="axes_0.lines_0", prop="color", value="#123456")
    assert originwrite.snapped_to_native(fields, {}, replayed, [far, ink]) is None
    out = originwrite.snapped_to_native(fields, {}, replayed, [near, width, ink])
    assert [p["value"] for p in out] == [replayed["axes_0"], pytest.approx(1.234), "#123456"]


def test_origin_copy_snapping_a_line_width_does_not_excuse_another_wrong_value(
    project, monkeypatch
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/waterfallcolorfill.opju").read_bytes()
    file, page = import_origin_page(client, "fall.opju", raw)
    edits = [
        *page["overrides"],
        *(dict(gid=f"axes_0.collections_{n}", prop="linewidth", value=2.0) for n in (1, 3, 5)),
        dict(gid="axes_0.xlabel", prop="color", value="#336699"),
    ]
    hot = _render(client, page["chart"], edits, file=file)
    encode, spoilt = originwrite._encode, []

    def wrong_color(encoding, value, original):
        if encoding == "color":
            spoilt.append(value)
            value = "#993366"
        return encode(encoding, value, original)

    monkeypatch.setattr(originwrite, "_encode", wrong_color)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    assert spoilt, "the writer never stored the colour through the spoilt encoder"
    monkeypatch.setattr(originwrite, "_encode", encode)
    copy, reopened = import_origin_page(client, "copy.opju", read_origin_copy(result))
    cold = _render(client, reopened["chart"], reopened["overrides"], file=copy)
    before = _render(client, page["chart"], page["overrides"], file=file)
    # The wrong colour is listed, with the three curves whose stored width is one
    # thousandth off the preview's; every other value is the previewed one.
    assert assert_saved_or_listed(hot, before, cold, result["not_saved"]) == [
        ("axes_0.collections_1", "geometry", "follows"),
        ("axes_0.collections_3", "geometry", "follows"),
        ("axes_0.collections_5", "geometry", "follows"),
        ("axes_0.xlabel", "color", "unsupported"),
    ]
    for n in (1, 3, 5):
        assert _values(_element(cold, f"axes_0.collections_{n}"))["linewidth"] == 2.0
    title = _values(_element(cold, "axes_0.xlabel"))["color"]
    assert title == _values(_element(before, "axes_0.xlabel"))["color"] != "#993366"


@pytest.mark.parametrize(
    ("gid", "prop", "value"),
    [
        ("axes_0.lines_0", "markersize", 13.713),
        ("axes_0.xticks", "length", 10.973),
        ("axes_0.errorbar_2", "capsize", 10.973),
    ],
)
def test_origin_copy_writes_sizes_that_round_to_the_stored_unit(project, gid, prop, value):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/ColumnLine.opju").read_bytes()
    file, page = import_origin_page(client, "sizes.opju", raw)
    edits = [*page["overrides"], dict(gid=gid, prop=prop, value=value)]
    hot = _render(client, page["chart"], edits, file=file)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()


def test_a_panel_imported_with_axes_over_its_data_still_saves(project, monkeypatch):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/xrdpdf.opju").read_bytes()
    with monkeypatch.context() as mp:
        read = originchart.import_view

        # 先前版本导入的面板没有这个开关，仍按框线在上画
        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for ax in chart["model"]["axes"]:
                ax.pop("data_on_top", None)
                ax.pop("clip_data", None)
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        asset, panel = import_origin_page(client, "Older.opju", raw)
    chart = panel["chart"]
    edits = [*panel["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=20)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()


def test_a_panel_saved_before_the_clip_field_still_saves(project, monkeypatch):
    """主线时代的面板已经带 data_on_top，只缺裁剪开关。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/xrdpdf.opju").read_bytes()
    with monkeypatch.context() as mp:
        read = originchart.import_view

        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for ax in chart["model"]["axes"]:
                ax.pop("clip_data", None)
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        asset, panel = import_origin_page(client, "Older.opju", raw)
    chart = panel["chart"]
    axes = chart["model"]["axes"]
    assert any("data_on_top" in ax for ax in axes) and not any("clip_data" in ax for ax in axes)
    edits = [*panel["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=20)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
