"""Compare worksheet-owned radial bars to Origin Viewer's native Graph1 drawing."""

import gzip
import json
import math
import re
from copy import deepcopy
from functools import partial
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
)
from tavotto.engine import opju, origincategories, originchart, originworksheet, originwrite
from test_chart_native_api import NS, NUMBER, _render, project as native_project

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _worksheet(raw, sheet):
    records = opju.read_graphs(raw)[2]
    columns, views = {}, {}
    for rec in records.values():
        if not rec.labels or rec.labels.sheet != sheet:
            continue
        key = rec.labels.short
        views[key] = rec, range(rec.used)
        columns[key] = (
            origincategories.read(raw, rec, 1000)[0][: rec.used]
            if rec.text_table
            else opju._column(raw, rec, 1000)
        )
    return columns, views


def _interleaved_source(raw):
    # A controlled copy in which the inputs interleave A, B, C, D while
    # retaining their physical order within each group. PlotData stays sorted.
    columns, views = _worksheet(raw, "Sheet1")
    groups = columns["B"]
    order = sorted(range(len(groups)), key=lambda i: groups[:i].count(groups[i]))
    reordered = {k: [values[i] for i in order] for k, values in columns.items()}
    edits = originworksheet.changes(
        raw, {"columns": columns}, {"columns": reordered}, {"worksheet_views": views}
    )
    return originwrite._assemble(raw, edits)


def _compare(svg, reference):
    page = ET.fromstring(svg)
    for i, (*corners, ink) in enumerate(reference["sectors"]):
        path = page.find(f".//*[@id='axes_0.barseries_0.bar_{i}']/" + NS + "path")
        assert f"fill: {ink}" in path.get("style")
        # Of the original polygon from Copy Page, four vertices are where the
        # radial edges meet the two arcs. Matplotlib splits its arcs into cubics.
        commands = re.findall(r"[MLC][^MLCQz]*", path.get("d"))
        ends = [tuple(map(float, NUMBER.findall(cmd)[-2:])) for cmd in commands]
        for x, y in corners:
            assert min(math.dist((x * 0.12, y * 0.12), e) for e in ends) < 0.10
    labels = [t for t in page.iter(NS + "text") if t.text not in ("A", "B", "C", "D")]
    for label, (word, x, y, angle, _, ink, _) in zip(labels, reference["text"], strict=True):
        assert label.text == word
        assert (
            f"fill: {ink}" in label.get("style")
            or ink == "#000000"
            and "fill:" not in label.get("style")
        )
        rotation = re.search(r"rotate\(([-\d.]+)", label.get("transform", ""))
        assert abs(math.remainder((float(rotation[1]) if rotation else 0) - angle, 360)) <= 0.101
        rad = math.radians(angle)
        dx, dy = float(label.get("x")) - x * 0.12, float(label.get("y")) - y * 0.12
        assert abs(dy * math.cos(rad) - dx * math.sin(rad)) < 0.25
    legend = page.find(".//*[@id='axes_0.legend']")
    for label, (word, x, y) in zip(legend.iter(NS + "text"), reference["legend"], strict=True):
        assert label.text == word
        assert math.dist((float(label.get("x")), float(label.get("y"))), (x * 0.12, y * 0.12)) < 0.6


def test_sorted_radial_bars_edit_save_and_reopen_through_the_shared_editor(project):
    client, _ = project
    with gzip.open(FIXTURES / "circular-bars-viewer.json.gz", "rt") as f:
        ref = json.load(f)

    open_page = partial(import_origin_page, client, "Circular.opju")

    raw = _interleaved_source((FIXTURES / "gcirbar.opju").read_bytes())
    aid, page = open_page(raw)
    chart = page["chart"]
    _compare(_render(client, chart, page["overrides"], file=aid)["svg"], ref["source"])
    series = chart["model"]["series"][0]
    columns = deepcopy(chart["model"]["dataset"]["columns"])
    for i, num in ((0, 103), (21, 17), (47, 88)):
        columns[series["y"]][i] = num
    columns[series["x"]][21] = "sample 22"
    rows = [list(columns), *zip(*columns.values(), strict=True)]
    res = post_origin_binding(
        client, aid, chart, dataset_text="\n".join("\t".join(map(str, row)) for row in rows)
    )
    assert res.status_code == 200, res.get_json()
    edited = res.get_json()
    patches = [
        *page["overrides"],
        dict(gid="axes_0.barseries_0.bar_21", prop="facecolor", value="#229977"),
    ]
    hot = _render(client, edited, patches, file=aid)
    _compare(hot["svg"], ref["edited"])
    res = post_origin_copy(client, aid, page, chart=edited, patches=patches, render=hot)
    assert res.status_code == 201, res.get_json()
    receipt = res.get_json()
    copied = read_origin_copy(receipt)
    for sheet, indices in (("Sheet1", [0, 38, 15]), ("PlotData", [0, 21, 47])):
        orig, _ = _worksheet(raw, sheet)
        for i, num in zip(indices, (103, 17, 88), strict=True):
            orig["C"][i] = num
        orig["A"][indices[1]] = "sample 22"
        assert _worksheet(copied, sheet)[0] == orig
    cid, cold = open_page(copied)
    assert cold["chart"]["model"]["dataset"] == edited["model"]["dataset"]
    _compare(_render(client, cold["chart"], cold["overrides"], file=cid)["svg"], ref["edited"])


def test_sorted_copy_rejects_stale_observations_and_ambiguous_row_edits():
    raw = (FIXTURES / "gcirbar.opju").read_bytes()

    def set_original(raw, change):
        columns, views = _worksheet(raw, "Sheet1")
        edited = deepcopy(columns)
        change(edited)
        return originwrite._assemble(
            raw,
            originworksheet.changes(
                raw, {"columns": columns}, {"columns": edited}, {"worksheet_views": views}
            ),
        )

    def edit(raw, key, new):
        cols, views = _worksheet(raw, "PlotData")
        updated = deepcopy(cols)
        updated[key][0] = new
        return originworksheet.plan(
            raw,
            {"columns": cols},
            {"columns": updated},
            {"worksheet_views": views, "column_copy_outputs": tuple(views)},
        )

    def stale_input(columns):
        columns["C"][10] = 127

    with pytest.raises(opju.OriginFormatError, match="differ from their original"):
        edit(set_original(raw, stale_input), "C", 65)
    with pytest.raises(opju.OriginFormatError, match="sort key"):
        edit(raw, "B", "D")

    def duplicate(c):
        for v in c.values():
            v[1] = v[0]

    same = set_original(raw, duplicate)
    cols, views = _worksheet(same, "PlotData")
    duplicate_cols = deepcopy(cols)
    duplicate(duplicate_cols)
    same = originwrite._assemble(
        same,
        originworksheet.changes(
            same, {"columns": cols}, {"columns": duplicate_cols}, {"worksheet_views": views}
        ),
    )
    with pytest.raises(opju.OriginFormatError, match="Ambiguous duplicate"):
        edit(same, "C", 78)


def test_renamed_group_that_keeps_sort_order_updates_both_worksheets():
    raw = _interleaved_source((FIXTURES / "gcirbar.opju").read_bytes())
    cols, views = _worksheet(raw, "PlotData")
    new = {**cols, "B": ["Group B" if group == "B" else group for group in cols["B"]]}
    edits = originworksheet.changes(
        raw,
        {"columns": cols},
        {"columns": new},
        {"worksheet_views": views, "column_copy_outputs": tuple(views)},
    )
    copied = originwrite._assemble(raw, edits)
    for sheet in ("Sheet1", "PlotData"):
        initial, _ = _worksheet(raw, sheet)
        expected = {
            **initial,
            "B": ["Group B" if group == "B" else group for group in initial["B"]],
        }
        assert _worksheet(copied, sheet)[0] == expected


def test_radial_legend_height_preserves_the_preview_after_a_font_change(project):
    client, _ = project
    raw = (FIXTURES / "gcirbar.opju").read_bytes()

    def upload(blob, name):
        result = client.post(f"/api/assets/import?name={name}.opju", data=blob)
        assert result.status_code == 201, result.json
        return result.json

    def view(asset, edits):
        aid, page = asset["id"], asset["imported_chart"]
        patches = [*page["overrides"], *edits]
        hot = _render(client, page["chart"], patches, file=aid)
        body = dict(
            id=aid,
            chart=page["chart"],
            patches=patches,
            origin_source=page["origin_source"],
            chart_revision=hot["chart_revision"],
        )
        return body, hot["svg"]

    gid = "axes_0.legend"
    size = dict(gid=gid, prop="fontsize", value=18)
    source = upload(raw, "Original")
    body, wanted = view(source, [size])
    preview = client.post("/api/assets/origin-copy", json=body)
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_legend_layout"
    [spacing] = preview.json["params"]["patches"]
    # Four swatches at 18 pt and three gaps share 973 whole page units.
    expected = (973 * 0.12 / 18 - 0.05 - 4 * 1.09) / 3
    assert spacing == dict(gid=gid, prop="labelspacing", value=pytest.approx(expected))
    body, hot = view(source, [size, spacing])
    assert hot != wanted
    saved = client.post("/api/assets/origin-copy", json=body)
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    _, cold = view(upload(candidate, "Reopened"), [])
    assert hot == cold


def _ring(svg):
    group = ET.fromstring(svg).find(".//*[@id='axes_0.spine_bottom']")
    if group is None:
        return None
    path = group.find(NS + "path")
    coords = list(map(float, NUMBER.findall(path.get("d"))))
    x, y = coords[::2], coords[1::2]
    return (min(x), min(y), max(x), max(y)), path.get("style")


def test_angular_axis_position_pen_and_visibility_match_native_viewer(project):
    client, _ = project
    raw = (FIXTURES / "gcirbar.opju").read_bytes()

    def open_page(blob):
        result = client.post("/api/assets/import?name=Ring.opju", data=blob)
        assert result.status_code == 201, result.get_json()
        return result.get_json()["id"], result.get_json()["imported_chart"]

    aid, page = open_page(raw)
    assert page["omissions"] == []
    # Viewer excludes the Button Up control. The same text as an ordinary note
    # must still report a missing caption, regardless of its name or script.
    (_, _, (layer,), stop), *_ = originchart.select_page(raw, "Graph1")
    locations = {}
    originchart._texts(raw, layer, stop, locations, {})
    word, (start, end) = locations["label"]
    header = bytearray(raw[start:end])
    originwrite._replace_sparse(header, 57, b"\0", allow_resize=True, prefix_size=3)
    ordinary = originwrite._assemble(
        raw, {opju.record_frame(raw, start): b"\x80" + opju.encode_varint(len(header)) + header}
    )
    # Both sources produce the same SVG. The import can reuse that asset,
    # while the diagnostics must describe the current native project.
    result = client.post("/api/assets/import?name=Ring.opju", data=ordinary)
    assert result.status_code in (200, 201), result.get_json()
    assert result.get_json()["imported_chart"]["omissions"] == ["unresolved_caption"]
    base = _render(client, page["chart"], page["overrides"], file=aid)
    original = _ring(base["svg"])

    # Viewer Copy Page (EMF+) in 600 dpi page units, with one-unit endpoint rounding.
    def bounds(pen, native):
        assert pen[0] == pytest.approx([v * 0.12 for v in native], abs=0.24)

    bounds(original, [2030, 1750, 3607, 3326])
    assert "stroke: #515151" in original[1] and "stroke-width: 1.5;" in original[1]
    for edits, native in (
        (
            {
                "angular_axis_position": 10,
                "spine_bottom_color": "#138fba",
                "spine_bottom_linewidth": 3.75,
            },
            [2111, 1831, 3526, 3245],
        ),
        ({"spine_bottom": False}, None),
    ):
        patches = [
            *page["overrides"],
            *(dict(gid="axes_0", prop=k, value=v) for k, v in edits.items()),
        ]
        hot = _render(client, page["chart"], patches, file=aid)
        res = post_origin_copy(client, aid, page, chart=page["chart"], patches=patches, render=hot)
        assert res.status_code == 201, res.get_json()
        receipt = res.get_json()
        saved = read_origin_copy(receipt)
        assert raw[start : word[1]] in saved
        cid, cold = open_page(saved)
        reopened = _render(client, cold["chart"], cold["overrides"], file=cid)
        pen = _ring(reopened["svg"])
        assert pen == _ring(hot["svg"])
        assert cold["chart"]["model"]["dataset"] == page["chart"]["model"]["dataset"]
        if native:
            bounds(pen, native)
            assert "stroke: #138fba" in pen[1] and "stroke-width: 3.75;" in pen[1]
        else:
            assert pen is None


def test_archived_circular_chart_previews_the_new_axis_before_native_save(project, monkeypatch):
    from tavotto.engine import originpolar

    client, _ = project
    with monkeypatch.context() as old:
        old.setattr(originpolar, "_circular_axis", lambda *args: False)
        res = client.post(
            "/api/assets/import?name=Old.opju", data=(FIXTURES / "gcirbar.opju").read_bytes()
        )
    assert res.status_code == 201
    aid, page = res.get_json()["id"], res.get_json()["imported_chart"]
    chart = page["chart"]

    def save():
        hot = _render(client, chart, page["overrides"], file=aid)
        return post_origin_copy(
            client, aid, page, chart=chart, patches=page["overrides"], render=hot
        )

    res = save()
    assert res.status_code == 409, res.get_json()
    error = res.get_json()
    assert error["code"] == "origin_copy_axis_layout", error
    chart["model"]["axes"][0].update(error["params"]["axes"]["axis"])
    assert save().status_code == 201


@pytest.mark.parametrize(
    ("mode", "value", "moved", "initial_box", "moved_box"),
    [
        (0, 0, 110, (2009, 1729, 3629, 3347), (2515, 2235, 3122, 2841)),
        (2, 40, 160, (1685, 1405, 3952, 3671), (714, 434, 4923, 4642)),
    ],
)
def test_angular_axis_can_cross_the_centre_and_outer_edge(
    project, mode, value, moved, initial_box, moved_box
):
    import struct

    client, _ = project
    raw = (FIXTURES / "gcirbar.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, "Graph1")
    obj = opju.layer_axis_object(raw, layer, stop, b"\x19_polar_object\x05\x01")
    source = struct.pack("<Bd", 1, 2)
    assert obj[-1].count(source) == 1
    body = obj[-1].replace(source, struct.pack("<Bd", mode, value))
    raw = originwrite._assemble(raw, dict([opju.replace_axis_object(raw, *obj[:-1], body)]))
    result = client.post("/api/assets/import?name=Position.opju", data=raw)
    assert result.status_code == 201, result.get_json()
    aid, page = result.get_json()["id"], result.get_json()["imported_chart"]
    for patches, box in (
        ([], initial_box),
        ([dict(gid="axes_0", prop="angular_axis_position", value=moved)], moved_box),
    ):
        edits = [*page["overrides"], *patches]
        rendered = _render(client, page["chart"], edits, file=aid)
        svg = rendered["svg"]
        assert _ring(svg)[0] == pytest.approx([v * 0.12 for v in box], abs=0.24)
        assert svg.index('id="axes_0.spine_bottom"') < svg.index('id="axes_0.barseries_0.bar_0"')
    response = post_origin_copy(
        client, aid, page, chart=page["chart"], patches=edits, render=rendered
    )
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    copied = read_origin_copy(receipt)
    (_, _, [layer], stop), *_ = originchart.select_page(copied, "Graph1")
    actual = opju.layer_axis_object(copied, layer, stop, b"\x19_polar_object\x05\x01")[-1]
    assert actual == obj[-1].replace(source, struct.pack("<Bd", mode or 1, moved))


def test_moved_circular_layer_is_saved_with_its_ring_labels(project):
    # 环形轴上两角同高的标签，锚点有无曾随末位舍入变化，存回核对因此丢掉位置。
    client, _ = project
    file, page = import_origin_page(
        client, "gcirbar.opju", (FIXTURES / "gcirbar.opju").read_bytes()
    )
    hot = _render(client, page["chart"], page["overrides"], file=file)
    axes = next(e for e in hot["manifest"]["elements"] if e["gid"] == "axes_0")
    x, y, w, h = next(f["value"] for f in axes["editable"] if f["prop"] == "position")
    edits = [
        *page["overrides"],
        dict(gid="axes_0", prop="position", value=[x - 0.03, y, w * 0.9, h * 0.9]),
    ]
    hot = _render(client, page["chart"], edits, file=file)
    labels = [e for e in hot["manifest"]["elements"] if e["gid"].startswith("fig.texts_")]
    assert len({e["draggable"] for e in labels if e["label"].startswith("文字 “item")}) == 1
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    assert not response.get_json().get("not_saved"), response.get_json()["not_saved"]
