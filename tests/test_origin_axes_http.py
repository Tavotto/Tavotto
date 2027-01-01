"""Origin HTTP tests for axis typography, tick spacing, grids and line styles."""

from __future__ import annotations

import copy
import math
import re
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    import_origin_page,
    noted_origin_copy,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    shared_tick_widths,
)
from support.originbins import manual_bins
from tavotto import app as m
from tavotto.engine import opju, originaxisstyle, originchart, originpack, originsave, originwrite
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _render,
    _values,
    project as _native_project,
)
from test_origin_plot_visibility import IRIS, _open, _save, _view

project = _native_project


def test_cartesian_worksheet_titles_follow_headers_and_can_detach(project, tmp_path):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()

    upload = partial(import_origin_page, client, "Columns.opju")

    asset, page = upload(raw)
    dataset = page["chart"]["model"]["dataset"]

    for header, title_patch, expected, native_title in (
        ({"label": "Renamed group", "unit": "N"}, [], "Renamed group (N)", "%(?Y)"),
        ({"comment": "Another group"}, ["Measured force"], "Measured force", "Measured force"),
        ({"comment": "Third group"}, [], "Measured force", "Measured force"),
    ):
        label = header.get("comment", header.get("label"))
        chart = page["chart"]
        result = post_origin_binding(
            client,
            asset,
            chart,
            chart_source=page["chart_source"],
            depth_headers={"Book1_B": header},
        )
        assert result.status_code == 200, result.get_json()
        patches = [
            *page["overrides"],
            *(dict(gid="axes_0.ylabel", prop="text", value=text) for text in title_patch),
        ]
        hot = _render(client, result.get_json(), patches, file=asset)
        assert _values(_element(hot, "axes_0.ylabel"))["text"] == expected
        assert _values(_element(hot, "axes_0.legend.texts_0"))["text"] == label

        receipt = post_origin_copy(
            client, asset, page, chart=result.get_json(), patches=patches, render=hot
        )
        assert receipt.status_code == 201, receipt.get_json()
        saved = receipt.get_json()
        contents = read_origin_copy(saved)
        (_, _, [layer], stop), _, records, _ = originchart.select_page(contents, None)
        titles = originchart._texts(contents, layer, stop, {}, {})
        assert titles["YL"][0] == native_title
        assert titles["Legend"][0] == r"\l(1) %(1)" + "\r\n" + r"\l(2) %(2)"
        assert opju.worksheet_labels(contents, records["Book1_B"].labels)[1:3] == (
            "Renamed group",
            "N",
        )
        asset, page = upload(contents)
        assert page["chart"]["model"]["dataset"] == dataset
        cold = _render(client, page["chart"], page["overrides"], file=asset)
        assert m.pdfbackend.compare_svg_preview_pixels(
            hot["svg"].encode(), cold["svg"].encode(), 1200, tmp_path
        )


def _assert_bottom_tick_baseline(svg, text, angle, anchor, x, y, advance):
    """Compare SVG's alignment point to Copy Page's first glyph in 600 dpi units."""
    (node,) = [el for el in svg.findall(f".//*[@id='axes_0.xaxis']//{NS}text") if el.text == text]
    assert f"text-anchor: {anchor}" in node.get("style")
    rotation, pivot_x, pivot_y = map(float, NUMBER.findall(node.get("transform")))
    assert -rotation % 360 == pytest.approx(angle % 360)
    assert (pivot_x, pivot_y) == (float(node.get("x")), float(node.get("y")))
    shift = advance * {"middle": 0.5, "end": 1, "start": 0}[anchor]
    radians = math.radians(angle)
    expected = (x + shift * math.cos(radians), y - shift * math.sin(radians))
    # A fallback face may have slightly different ascender and descender metrics.
    assert (pivot_x, pivot_y) == pytest.approx([v * 0.12 for v in expected], abs=0.85)


def test_quarter_tick_anchor_tracks_rotation_size_and_arm_after_legacy_preview(
    project, monkeypatch
):

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()
    read = originchart.import_view

    def archived(*args, **kwargs):
        source, chart, edits, omissions = read(*args, **kwargs)
        pad = chart["model"]["axes"][0].pop("tick_label_pad")
        assert pad["x"]["anchor"] == "auto"
        del chart["model"]["tick_label_arms"]
        return source, chart, edits, omissions

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_view", archived)
        opened = client.post("/api/assets/import?name=archived.opju", data=raw).get_json()
    panel = opened["imported_chart"]
    chart = panel["chart"]
    original = (root / opened["id"]).read_bytes()
    gid = "axes_0.xticks"

    def render(angle, size, arm=8):
        edits = [
            *panel["overrides"],
            dict(gid=gid, prop="rotation", value=angle),
            dict(gid=gid, prop="fontsize", value=size),
            dict(gid=gid, prop="length", value=arm),
        ]
        return _render(client, chart, edits, file=opened["id"]), edits

    def save(hot, edits):
        return post_origin_copy(client, opened["id"], panel, chart=chart, patches=edits, render=hot)

    before, edits = render(22, 18)
    response = save(before, edits)
    assert response.status_code == 409, response.get_json()
    assert response.get_json()["code"] == "origin_copy_axis_layout"
    assert not list(m.project_export_dir().glob("*.opju"))
    axis = chart["model"]["axes"][0]
    axis.update(response.get_json()["params"]["axes"][axis["id"]])
    assert axis["tick_label_pad"]["x"]["anchor"] == "auto"
    # Native points are independent observations. The same words need three
    # distinct alignments across the transition, even after changing font size.
    for angle, size, anchor, point in (
        (22, 18, "middle", (1403, 4473, 750)),
        # 斜向两组取自 Origin 2027 的 SVG 导出（本用例写回的同一份工程），
        # 比原来 Viewer 10.4 的值 (1063, 4643)、(1643, 4348) 差 (+5, +23)、(-11, +22)。
        (23, 18, "end", (1068, 4666, 750)),
        (-25, 18, "start", (1632, 4370, 750)),
        (70, 10, "end", (1583, 4626, 420)),
    ):
        hot, edits = render(angle, size)
        svg = ET.fromstring(hot["svg"])
        _assert_bottom_tick_baseline(svg, "1st Quarter", angle, anchor, *point)
        if angle == 22:
            assert before["svg"] != hot["svg"]
            _assert_bottom_tick_baseline(svg, "2nd Quarter", angle, anchor, 2478, 4482, 799)
    longer, _ = render(70, 10, 12)
    label = f".//*[@id='axes_0.xticklabels_1']/{NS}text"
    moved = ET.fromstring(longer["svg"]).find(label)
    assert float(moved.get("y")) - float(svg.find(label).get("y")) == pytest.approx(7)
    saved = save(hot, edits)
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    candidate = read_origin_copy(result)
    reopened = client.post("/api/assets/import?name=reopened.opju", data=candidate).get_json()
    cold = reopened["imported_chart"]
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    # 新导入按刻度臂长摆文字；旧面板没有这个字段，比画面前去掉。
    del cold["chart"]["model"]["tick_label_arms"]
    assert (
        _render(client, cold["chart"], cold["overrides"], file=reopened["id"])["svg"] == hot["svg"]
    )
    assert (root / opened["id"]).read_bytes() == original


def test_quarter_axis_uses_inherited_fonts_on_import_and_native_save(project, monkeypatch):
    from tavotto.engine import opju, originchart, origintext

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()
    ticks, title = "axes_0.xticks", "axes_0.xlabel"
    fonts = [dict(gid=gid, prop="fontfamily", value="Arial") for gid in (title, ticks)]

    def upload(content):
        response = client.post("/api/assets/import?name=quarters.opju", data=content)
        assert response.status_code == 201, response.get_json()
        asset = response.get_json()
        page = asset["imported_chart"]
        return dict(
            id=asset["id"],
            chart=page["chart"],
            chart_source=page["chart_source"],
            origin_source=page["origin_source"],
            patches=page["overrides"],
        )

    def render(body):
        response = client.post("/api/engine/render", json={**body, "inline_svg": True})
        assert response.status_code == 200, response.get_json()
        return response.get_json()

    def save(body, hot):
        return client.post(
            "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
        )

    def stored_fonts(content):
        (_, _, [layer], stop), *_ = originchart.select_page(content, "Graph1")
        _, a, z = opju.axis_format_frames(content, layer, stop)[2]
        loc = {}
        originchart._texts(content, layer, stop, loc, {})
        return (
            origintext.native_family(opju.sparse(content[a:z], 0, 25), 17),
            origintext.native_family(originchart._title_style(content, loc["XB"][0])),
        )

    assert stored_fonts(raw) == ("", "")
    fresh = upload(raw)
    assert all(p in fresh["patches"] for p in fonts)
    read = originchart.import_view

    def previous_reader(*args, **kwargs):
        source, chart, overrides, omissions = read(*args, **kwargs)
        chart["model"]["axes"][0].pop("tick_label_pad")
        return source, chart, [p for p in overrides if p not in fonts], omissions

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_view", previous_reader)
        body = upload(raw)
    assert not any(p in body["patches"] for p in fonts)
    body["patches"] += [
        dict(gid=ticks, prop="rotation", value=20),
        dict(gid=title, prop="color", value="#574638"),
    ]
    chosen = {
        **body,
        "patches": [*body["patches"], dict(gid=ticks, prop="fontfamily", value="Times New Roman")],
    }
    partial = save(chosen, render(chosen))
    assert partial.status_code == 409, partial.get_json()
    assert partial.get_json()["params"]["patches"] == [fonts[0]]

    preview = save(body, render(body))
    assert preview.status_code == 409, preview.get_json()
    assert preview.get_json()["code"] == "origin_copy_axis_layout"
    proposal = preview.get_json()["params"]
    assert proposal["patches"] == fonts
    assert proposal["chart"]["model"]["axes"][0]["tick_label_pad"]["x"]["anchor"] == "auto"
    body = {
        **body,
        "chart": proposal["chart"],
        "chart_source": proposal["source"],
        "patches": [*body["patches"], *proposal["patches"]],
    }
    for angle, explicit_family in ((20, ""), (-15, "Times New Roman")):
        if explicit_family:
            body["patches"] += [
                dict(gid=ticks, prop="rotation", value=angle),
                dict(gid=ticks, prop="fontfamily", value=explicit_family),
            ]
        hot = render(body)
        if angle == 20:
            svg = ET.fromstring(hot["svg"])
            label = svg.find(f".//*[@id='{title}']/{NS}text")
            page_height = float(svg.get("viewBox").split()[3])
            # Viewer Copy Page puts Date at device unit 4888 in the 600 dpi page.
            assert float(label.get("y")) == pytest.approx(4888 * 0.12, abs=1)
            assert float(label.get("y")) < page_height
        saved = save(body, hot)
        assert saved.status_code == 201, saved.get_json()
        info = saved.get_json()
        data = read_origin_copy(info)
        assert stored_fonts(data) == (explicit_family, "")
        body = upload(data)
        assert body["chart"]["model"]["dataset"] == fresh["chart"]["model"]["dataset"]
        cold = render(body)
        assert cold["svg"] == hot["svg"]
        assert _values(_element(cold, ticks))["rotation"] == angle % 360
        assert _values(_element(cold, title))["color"].lower() == "#574638"


def test_archived_cartesian_captions_keep_style_edits_on_native_save(project, monkeypatch):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()
    with monkeypatch.context() as old:
        read = originsave.origin_render
        old.setattr(
            originsave,
            "origin_render",
            lambda *args, **kw: read(*args, **{**kw, "native_cartesian_captions": False}),
        )
        response = client.post("/api/assets/import?name=Archived.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    page = asset["imported_chart"]
    assert "axis_label_links" not in page["chart"]["model"]["axes"][0]
    edit = dict(gid="axes_0.ylabel", prop="color", value="#184f87")
    patches = [*page["overrides"], edit]
    hot = _render(client, page["chart"], patches, file=asset["id"])
    result = post_origin_copy(
        client, asset["id"], page, chart=page["chart"], patches=patches, render=hot
    )
    assert result.status_code == 201, result.get_json()
    receipt = result.get_json()
    raw = read_origin_copy(receipt)
    reopened = client.post("/api/assets/import?name=Styled.opju", data=raw)
    assert reopened.status_code == 201, reopened.get_json()
    panel = reopened.get_json()["imported_chart"]
    assert panel["chart"]["model"]["axes"][0]["axis_label_links"]["y"]["column"] == "Book1_B"
    actual = _render(client, panel["chart"], panel["overrides"], file=reopened.get_json()["id"])
    assert _values(_element(actual, "axes_0.ylabel"))["color"].lower() == "#184f87"


def _early_title_project():
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    # 4.3330 plot headers end with four fewer reserved zero bytes.
    project = bytearray(raw)
    project[:13] = b"CPYUA 4.3330 "
    for header, _, end in opju.plot_headers(raw, 0, len(raw)):
        assert raw[end - 1] == 0x99 and not any(header[-28:])
        project[end - 1] -= 4
    packets = {}
    for dim, delta in (("x", b"\xfe\xf9"), ("y", b"\xf6\x01")):
        start, _ = fields[f"axes_0.{dim}label", "pos_frac"][0]
        originpack.replace_header_fields(
            bytes(project), packets, opju.record_frame(project, start), [(54, bytes(2), delta)]
        )
    return originpack.assemble(bytes(project), packets)


def test_early_title_offsets_roundtrip_signed_bytes(project):
    client, root = project
    raw = _early_title_project()
    asset, page = import_origin_page(client, "Early.opju", raw)
    chart = page["chart"]
    axis = chart["model"]["axes"][0]
    assert axis["xlabel_tick_clearance"]["offset_pt"] == pytest.approx([-2 * 11.76, -7 * 1.68])
    assert axis["left_ylabel_layout"]["offset_pt"] == pytest.approx([-10 * 1.752, 11.352])
    gid = "axes_0.ylabel"
    base = _render(client, chart, page["overrides"], file=asset)
    x, y = _element(base, gid)["anchor"]

    def save(point):
        patches = [*page["overrides"], dict(gid=gid, prop="pos_frac", value=point)]
        hot = _render(client, chart, patches, file=asset)
        return post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot), hot

    response, _ = save([x + 138 * 1.752 / 771.84, y])
    noted_origin_copy(response, ("axes_0.ylabel", "pos_frac", "unsupported"))
    assert not list(m.project_export_dir().glob("*.opju"))
    response, hot = save([x + 3 * 1.752 / 771.84, y])
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.get_json())
    fields = {}
    originchart.import_page(saved, chart["model"]["engine"], fields=fields)
    a, b = fields[gid, "pos_frac"][0]
    header = opju.sparse(saved[a:b], 0, 56)
    assert header[54:56] == b"\xf9\x01" and header[17:19] == bytes(2)
    reopened, cold = import_origin_page(client, "Again.opju", saved)
    assert _render(client, cold["chart"], cold["overrides"], file=reopened)["svg"] == hot["svg"]
    archive = root / "tavottofile" / "chart_sources"
    assert (archive / (page["origin_source"]["sha256"] + ".opju")).read_bytes() == raw


def test_early_title_offsets_preview_archived_panel_without_losing_edits(project, monkeypatch):
    client, root = project
    raw = _early_title_project()
    with monkeypatch.context() as mp:
        mp.setattr(opju, "title_offset_slots", lambda _: (54, 17))
        asset, page = import_origin_page(client, "Archived.opju", raw)
    chart = page["chart"]
    axis = chart["model"]["axes"][0]
    gid = "axes_0.xlabel"
    patches = [*page["overrides"], dict(gid=gid, prop="color", value="#086351")]

    def save():
        hot = _render(client, chart, patches, file=asset)
        return post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot), hot

    response, old = save()
    assert _element(old, gid)["anchor"][0] > 1
    assert response.status_code == 409, response.get_json()
    error = response.get_json()
    assert error["code"] == "origin_copy_axis_layout", error
    assert not list(m.project_export_dir().glob("*.opju"))
    fix = error["params"]["axes"][axis["id"]]
    assert set(fix) == {"xlabel_tick_clearance", "left_ylabel_layout"}
    axis.update(fix)
    response, preview = save()
    assert 0 < _element(preview, gid)["anchor"][0] < 1
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.get_json())
    reopened, cold = import_origin_page(client, "Corrected.opju", saved)
    assert _render(client, cold["chart"], cold["overrides"], file=reopened)["svg"] == preview["svg"]
    archive = root / "tavottofile" / "chart_sources"
    assert (archive / (page["origin_source"]["sha256"] + ".opju")).read_bytes() == raw


def test_bottom_title_follows_ticks_and_font_edits_until_dragged(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    asset = client.post("/api/assets/import?name=iris.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    gid, ticks = "axes_0.xlabel", "axes_0.xticks"

    def edit(changes):
        patches = panel["overrides"] + [dict(gid=g, prop=k, value=v) for g, k, v in changes]
        return _render(client, chart, patches, file=asset["id"]), patches

    base, _ = edit([])
    initial = _element(base, gid)["anchor"]
    longer, _ = edit([(ticks, "length", 12)])
    lower = _element(longer, gid)["anchor"]
    assert lower[0] == initial[0] and lower[1] > initial[1]
    hidden, _ = edit([(ticks, "visible", False)])
    assert _element(hidden, gid)["anchor"][1] < initial[1]
    pinned, _ = edit([(gid, "pos_frac", [0.42, 0.86]), (ticks, "length", 12)])
    assert _element(pinned, gid)["anchor"] == pytest.approx([0.42, 0.86])

    small, patches = edit([(gid, "fontsize", 20), (ticks, "fontsize", 16)])
    assert _element(small, gid)["anchor"][1] < initial[1]
    response = post_origin_copy(
        client, asset["id"], panel, chart=chart, patches=patches, render=small
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    saved = read_origin_copy(result)
    opened = client.post("/api/assets/import?name=small.opju", data=saved).get_json()
    cold = opened["imported_chart"]
    assert not any(e["gid"] == gid and e["prop"] == "pos_frac" for e in cold["overrides"])
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    again = _render(client, cold["chart"], cold["overrides"], file=opened["id"])
    assert again["svg"] == small["svg"]

    auto = _element(again, gid)["anchor"]
    page_size = (6432 * 0.12, 4923 * 0.12)
    for counts in ((4, -6), (-3, 7)):
        expected = [
            a + n * step / size
            for a, n, step, size in zip(auto, counts, (11.76, 1.68), page_size, strict=True)
        ]
        changes = [
            *cold["overrides"],
            dict(gid=gid, prop="pos_frac", value=[x + 0.0001 for x in expected]),
        ]

        def save_position():
            hot = _render(client, cold["chart"], changes, file=opened["id"])
            response = post_origin_copy(
                client, opened["id"], cold, chart=cold["chart"], patches=changes, render=hot
            )
            return response, hot

        response, _ = save_position()
        assert response.status_code == 409, response.get_json()
        error = response.get_json()
        assert error["code"] == "origin_copy_title_position"
        (snapped,) = error["params"]["patches"]
        assert snapped == dict(gid=gid, prop="pos_frac", value=pytest.approx(expected))
        changes.append(snapped)
        response, hot = save_position()
        assert response.status_code == 201, response.get_json()
        output = response.get_json()
        candidate = read_origin_copy(output)
        opened = client.post("/api/assets/import?name=moved.opju", data=candidate).get_json()
        cold = opened["imported_chart"]
        assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
        assert cold["chart"]["model"]["axes"][0]["xlabel_tick_clearance"][
            "offset_pt"
        ] == pytest.approx([counts[0] * 11.76, counts[1] * 1.68])
        after = _render(client, cold["chart"], cold["overrides"], file=opened["id"])
        assert _element(after, gid)["anchor"] == pytest.approx(expected)
        assert after["svg"] == hot["svg"]


def test_iris_bottom_title_follows_rotated_tick_labels_and_saves(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    title, ticks = "axes_0.xlabel", "axes_0.xticks"

    def upload(content):
        response = client.post("/api/assets/import?name=rotated-ticks.opju", data=content)
        assert response.status_code == 201, response.get_json()
        return response.get_json()

    def save(opened, edits):
        panel = opened["imported_chart"]
        hot = _render(client, panel["chart"], edits, file=opened["id"])
        response = post_origin_copy(
            client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        return hot, response

    opened = upload(raw)
    original_data = opened["imported_chart"]["chart"]["model"]["dataset"]
    # Viewer measures fractional angles in tenths of a degree. At the four
    # half-sector boundaries the sign changes which alignment wins the tie.
    for angle, anchor, x, y in (
        (22.5, "middle", 1432, 4417),
        # 这两组落在斜向扇区，取自 Origin 2027 的 SVG 导出；Viewer 10.4 原值
        # (1422, 4387)、(1552, 4546)，差 (-12, +29)、(+28, +14)。
        (-22.5, "start", 1410, 4416),
        (67.5, "end", 1580, 4560),
        (-67.5, "start", 1426, 4238),
        (180, "middle", 1630, 4258),
    ):
        panel = opened["imported_chart"]
        edits = [*panel["overrides"], dict(gid=ticks, prop="rotation", value=angle)]
        frame = _render(client, panel["chart"], edits, file=opened["id"])
        _assert_bottom_tick_baseline(ET.fromstring(frame["svg"]), "4.5", angle, anchor, x, y, 278)
    for angle, baseline, position in (
        (45, 4866, None),
        (-45, 4866, [0.64, 0.90]),
        (90, 4759, [0.46, 0.87]),
    ):
        edits = [
            *opened["imported_chart"]["overrides"],
            dict(gid=ticks, prop="rotation", value=angle),
        ]
        automatic = _render(client, opened["imported_chart"]["chart"], edits, file=opened["id"])
        auto_y = _element(automatic, title)["anchor"][1]
        svg = ET.fromstring(automatic["svg"])
        label = svg.find(f".//*[@id='{title}']/{NS}text")
        # ±45° 取自 Origin 2027 的 SVG 导出：刻度字 Viewer 10.4 原值 (1422, 4545)、
        # (1363, 4348)，差 (+22, +23)、(-21, +22)。
        tick = {45: ("end", 1444, 4568), -45: ("start", 1342, 4370), 90: ("end", 1561, 4489)}
        _assert_bottom_tick_baseline(svg, "4.5", angle, *tick[angle], 278)
        # Vector baselines from Viewer 10.4 at 600 dpi. Origin 2027 puts the ±45 title
        # 48 units lower; this renderer still follows the Viewer there.
        assert float(label.get("y")) == pytest.approx(baseline * 0.12, abs=0.75)
        if position is not None:
            edits.append(dict(gid=title, prop="pos_frac", value=position))
        hot, saved = save(opened, edits)
        if position is not None:
            assert saved.status_code == 409, saved.get_json()
            assert saved.get_json()["code"] == "origin_copy_title_position"
            (snapped,) = saved.get_json()["params"]["patches"]
            assert snapped["gid"] == title and snapped["prop"] == "pos_frac"
            assert snapped["value"][0] == pytest.approx(position[0], abs=0.008)
            assert snapped["value"][1] == pytest.approx(auto_y)
            edits.append(snapped)
            hot, saved = save(opened, edits)
        assert saved.status_code == 201, saved.get_json()
        output = saved.get_json()
        opened = upload(read_origin_copy(output))
        cold = opened["imported_chart"]
        assert cold["chart"]["model"]["dataset"] == original_data
        after = _render(client, cold["chart"], cold["overrides"], file=opened["id"])
        assert after["svg"] == hot["svg"]
        assert _values(_element(after, ticks))["rotation"] == angle % 360
        if position is not None:
            assert _element(after, title)["anchor"] == pytest.approx(snapped["value"])


def test_iris_bottom_title_reopens_after_rotation_and_wrapping(project):
    import math

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    gid = "axes_0.xlabel"

    def upload(content):
        response = client.post("/api/assets/import?name=axis-title.opju", data=content)
        assert response.status_code == 201, response.get_json()
        return response.get_json()

    opened = upload(raw)
    original_data = opened["imported_chart"]["chart"]["model"]["dataset"]
    for angle, text, point in (
        (30, "Sepal length (cm)", [0.57, 0.75]),
        (330, "Sepal length\nMeasured in\ncm", [0.63, 0.78]),
    ):
        panel = opened["imported_chart"]
        edits = [
            *panel["overrides"],
            dict(gid=gid, prop="rotation", value=angle),
            dict(gid=gid, prop="text", value=text),
            dict(gid=gid, prop="pos_frac", value=point),
        ]

        def save():
            hot = _render(client, panel["chart"], edits, file=opened["id"])
            response = post_origin_copy(
                client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
            )
            return hot, response

        _, preview = save()
        assert preview.status_code == 409, preview.get_json()
        assert preview.get_json()["code"] == "origin_copy_title_position"
        (nearby,) = preview.get_json()["params"]["patches"]
        assert nearby["gid"] == gid and nearby["prop"] == "pos_frac"
        edits.append(nearby)
        hot, saved = save()
        assert saved.status_code == 201, saved.get_json()
        output = saved.get_json()
        candidate = read_origin_copy(output)
        opened = upload(candidate)
        cold = opened["imported_chart"]
        assert cold["chart"]["model"]["dataset"] == original_data
        assert cold["chart"]["model"]["axes"][0]["xlabel"] == text
        replay = _render(client, cold["chart"], cold["overrides"], file=opened["id"])
        assert replay["svg"] == hot["svg"]
        assert _element(replay, gid)["anchor"] == pytest.approx(nearby["value"])
        assert _values(_element(replay, gid))["rotation"] == angle
        (_, _, [layer], end), *_ = originchart.select_page(candidate, "Graph1")
        records = originchart._texts(candidate, layer, end, {}, {})
        assert records["XB"][0] == text.replace("\n", "\r\n")

    title = ET.fromstring(replay["svg"]).find(f".//*[@id='{gid}']")
    lines = title.findall(f"./{NS}text")
    assert [line.text for line in lines] == text.splitlines()
    angle = math.radians(angle)
    baselines = [tuple(map(float, NUMBER.findall(line.get("transform"))[:2])) for line in lines]
    pitch = [
        (x2 - x1) * math.sin(angle) + (y2 - y1) * math.cos(angle)
        for (x1, y1), (x2, y2) in zip(baselines, baselines[1:])
    ]
    # The 30 pt Arial title in the official Viewer advances 307 device units
    # per line. The three rows have different ink extents.
    assert pitch == pytest.approx([36.84, 36.84], abs=0.15)


def test_native_axis_reversal_range_and_tick_visibility_reopen_together(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    engine = m._chart_engine_identity()
    fields = {}
    _, _, base, _ = originchart.import_page(raw, engine, fields=fields)
    # Descending native endpoints start with a reversed axis, independent of its flag.
    source = originwrite.prepare(
        raw, fields, {}, base, base + [dict(gid="axes:axis", prop="xlim", value=[9, 4])]
    )
    opened = client.post("/api/assets/import?name=reversed.opju", data=source).get_json()
    panel = opened["imported_chart"]
    assert panel["chart"]["model"]["axes"][0]["invert_x"]
    for direction in (True, False):
        edits = panel["overrides"] + [
            dict(gid="axes_0", prop="xlim", value=[3, 10]),
            dict(gid="axes_0", prop="invert_x", value=direction),
            dict(gid="axes_0", prop="invert_y", value=True),
            dict(gid="axes_0.yticks", prop="visible", value=False),
            dict(gid="axes_0.fill_0", prop="alpha", value=0.5),
        ]
        if not direction:
            edits.append(dict(gid="axes_0.yticks", prop="format", value="%.2f"))
            edits.append(dict(gid="axes_0.yticks", prop="mark_color", value="#C43628"))
        hot = _render(client, panel["chart"], edits, file=opened["id"])
        candidate = post_origin_copy(
            client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert candidate.status_code == 201, candidate.get_json()
        saved = candidate.get_json()
        reopened = client.post(
            "/api/assets/import?name=cold.opju",
            data=read_origin_copy(saved),
        ).get_json()
        cold = reopened["imported_chart"]
        model = cold["chart"]["model"]
        axes = model["axes"][0]
        assert axes["xlim"] == [3, 10] and axes["invert_x"] is direction and axes["invert_y"]
        assert (
            next(s["style"]["alpha"] for s in model["series"] if s["kind"] == "band") == 128 / 255
        )
        assert dict(gid="axes_0.yticks", prop="visible", value=False) in cold["overrides"]
        assert model["dataset"] == panel["chart"]["model"]["dataset"]
        assert axes["tick_marks"]["y_minor"]["color"] == "spine"
        assert axes["tick_marks"]["y_major"]["color"] == ("spine" if direction else "#C43628")
        if not direction:
            shown = cold["overrides"] + [dict(gid="axes_0.yticks", prop="visible", value=True)]
            rendered = _render(client, cold["chart"], shown, file=reopened["id"])
            assert _values(_element(rendered, "axes_0.yticks"))["mark_color"].lower() == "#c43628"
            labels = [
                _values(e)["text"]
                for e in rendered["manifest"]["elements"]
                if e["gid"].startswith("axes_0.yticklabels_")
            ]
            assert labels and all(re.fullmatch(r"\d+\.\d{2}", t) for t in labels)


def test_origin_fmri_tick_spacing_and_spine_edits_survive_native_reopen(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "fmri.opju").read_bytes()
    opened = client.post("/api/assets/import?name=fmri.opju", data=raw)
    assert opened.status_code == 201
    asset = opened.get_json()
    panel = asset["imported_chart"]
    edits = [
        {"gid": gid, "prop": prop, "value": value}
        for gid, prop, value in (
            ("axes_0.xticks", "major_step", 5.0),
            ("axes_0.yticks", "length", 10),
            ("axes_0.xticks", "fontsize", 20),
            ("axes_0", "spine_bottom_linewidth", 3.2),
        )
    ]
    patches = panel["overrides"] + edits
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    patches += shared_tick_widths(saved, x_minor=3.2)
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    out = Path(result["export_dir"]) / result["file"]
    replay = client.post("/api/assets/import?name=reopened.opju", data=out.read_bytes())
    assert replay.status_code == 201
    reopened = replay.get_json()["imported_chart"]
    values = {(p["gid"], p["prop"]): p["value"] for p in reopened["overrides"]}
    assert all(values[p["gid"], p["prop"]] == p["value"] for p in edits)
    assert values["axes_0.xticks", "minor_step"] == 1.25
    assert reopened["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]


def test_iris_gridlines_keep_styles_and_visibility_after_native_save(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    source = client.post("/api/assets/import?name=iris.opju", data=raw).get_json()
    for settings in (
        dict(
            grid_x=True, grid_y=True, grid_linewidth=1.5, grid_color="#86559F", grid_linestyle="--"
        ),
        dict(grid_x=False, grid_y=False),
    ):
        panel = source["imported_chart"]
        patches = panel["overrides"] + [
            {"gid": "axes_0", "prop": key, "value": value} for key, value in settings.items()
        ]
        hot = _render(client, panel["chart"], patches, file=source["id"])
        assert ("stroke: #86559f" in hot["svg"].lower()) == settings["grid_x"]
        response = post_origin_copy(
            client, source["id"], panel, chart=panel["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        output = response.get_json()
        saved = read_origin_copy(output)
        source = client.post("/api/assets/import?name=edited.opju", data=saved).get_json()
        model = source["imported_chart"]["chart"]["model"]
        assert model["dataset"] == panel["chart"]["model"]["dataset"]
        for name, grid in model["axes"][0]["gridlines"].items():
            assert grid == dict(
                color="#86559F",
                linewidth=1.5,
                linestyle="--",
                visible=settings["grid_x"] and name.endswith("_major"),
            )


def test_old_iris_layout_saves_the_grid_settings_shown_on_its_canvas(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    source = client.post("/api/assets/import?name=old.opju", data=raw).get_json()
    panel = source["imported_chart"]
    for key in ("gridlines", "grid_dash_stroke"):  # neither existed then
        del panel["chart"]["model"]["axes"][0][key]
    patches = panel["overrides"] + [dict(gid="axes_0", prop="xlim", value=[4, 9])]
    hot = _render(client, panel["chart"], patches, file=source["id"])
    response = post_origin_copy(
        client, source["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    saved = read_origin_copy(result)
    reopened = client.post("/api/assets/import?name=saved.opju", data=saved).get_json()
    cold = _render(
        client,
        reopened["imported_chart"]["chart"],
        reopened["imported_chart"]["overrides"],
        file=reopened["id"],
    )
    assert _values(_element(hot, "axes_0")) == _values(_element(cold, "axes_0"))
    assert reopened["imported_chart"]["chart"]["model"]["axes"][0]["xlim"] == [4, 9]


@pytest.mark.parametrize("action", ["show-linked-title", "rename-while-hidden", "old-layout"])
def test_hidden_origin_axis_title_retains_its_text_and_worksheet_reference(
    project, monkeypatch, action
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    gid = "axes_0.ylabel"
    formula = dict(gid=gid, prop="text", value="%(6Y,@LA)")
    linked = originwrite.prepare(raw, fields, {}, defaults, defaults + [formula])
    fields.clear()
    _, _, defaults, _ = originchart.import_page(linked, m._chart_engine_identity(), fields=fields)
    hide = dict(gid=gid, prop="visible", value=False)
    hidden = originwrite.prepare(linked, fields, {}, defaults, defaults + [hide])
    assert sum(a != b for a, b in zip(hidden, linked, strict=True)) == 1
    legacy = action == "old-layout"
    with monkeypatch.context() as mp:
        if legacy:
            render = originsave.origin_render
            mp.setattr(
                originsave,
                "origin_render",
                lambda *a, **kw: render(*a, **kw, omit_hidden_titles={gid}),
            )
        opened = client.post("/api/assets/import?name=hidden-title.opju", data=hidden).get_json()
    panel = opened["imported_chart"]
    assert panel["chart"]["model"]["axes"][0].get("ylabel") == (
        None if legacy else "Pooled linear fit"
    )
    assert (hide in panel["overrides"]) == (not legacy)
    if legacy:
        edits = panel["overrides"] + [dict(gid="axes_0", prop="grid_x", value=True)]
    elif action == "show-linked-title":
        edits = [e for e in panel["overrides"] if e != hide]
    else:
        edits = panel["overrides"] + [dict(formula, value="Renamed while hidden")]
    hot = _render(client, panel["chart"], edits, file=opened["id"])
    saved = post_origin_copy(
        client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    copy = read_origin_copy(result)
    if action == "show-linked-title":
        assert copy == linked
    elif legacy:
        assert copy != hidden and formula["value"].encode() in copy
    else:
        assert formula["value"].encode() not in copy
    cold = client.post("/api/assets/import?name=reopened.opju", data=copy).get_json()
    p = cold["imported_chart"]
    assert (hide in p["overrides"]) == (action != "show-linked-title")
    assert p["chart"]["model"]["axes"][0]["ylabel"] == (
        "Renamed while hidden" if action == "rename-while-hidden" else "Pooled linear fit"
    )
    replay = _render(client, p["chart"], p["overrides"], file=cold["id"])
    if legacy:
        # The new inspector exposes the dormant title. Its invisible object
        # adds SVG metadata, while both canvases still draw identical pixels.
        def png(asset, chart, patches):
            response = client.post(
                "/api/engine/preview_png", json=dict(id=asset, chart=chart, patches=patches, w=900)
            )
            assert response.status_code == 200
            return response.data

        assert png(cold["id"], p["chart"], p["overrides"]) == png(
            opened["id"], panel["chart"], edits
        )
    else:
        assert replay["svg"] == hot["svg"]


def test_showing_a_hidden_origin_legend_restores_the_original_graph_and_file(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    layout = {}
    originchart.import_page(
        raw, {"matplotlib": "test", "numpy": "test", "tavotto": "test"}, layout=layout
    )
    a, z = layout["legend"].record
    header = bytearray(raw[a:z])
    originwrite._replace_sparse(header, 40, bytes([opju.sparse(header, 0, 41)[40] | 16]))
    hidden = originwrite._assemble(raw, {(a, z): header})
    assert sum(i != j for i, j in zip(raw, hidden, strict=True)) == 1
    opened = client.post("/api/assets/import?name=hidden.opju", data=hidden).get_json()
    panel = opened["imported_chart"]
    visible = dict(gid="axes_0.legend", prop="visible", value=False)
    assert visible in panel["overrides"]
    # The reset button removes the override. It must restore both the spacing
    # measured while hidden and the native graph object flag.
    edits = [e for e in panel["overrides"] if e != visible]
    hot = _render(client, panel["chart"], edits, file=opened["id"])
    saved = post_origin_copy(
        client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    assert read_origin_copy(result) == raw


def test_iris_tick_title_and_legend_typefaces_reopen_from_origin_copy(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    asset = client.post("/api/assets/import?name=fonts.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    base = panel["overrides"]
    serif = {
        "axes_0.xlabel",
        "axes_0.xticks",
        "fig.texts_0",
        *(f"axes_0.legend.texts_{i}" for i in range(4)),
    }
    families = {p["gid"]: p["value"] for p in base if p["prop"] == "fontfamily"}
    assert families == dict.fromkeys(serif | {"axes_0.ylabel", "axes_0.yticks"}, "Arial")
    edits = base + [
        dict(gid=gid, prop="fontfamily", value="Times New Roman") for gid in sorted(serif)
    ]
    edits.append(dict(gid="axes_0.xticks", prop="color", value="#238230"))
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    response = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    saved = read_origin_copy(result)
    _, chart, reopened, _ = originchart.import_page(saved, m._chart_engine_identity())
    assert chart["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    faces = {p["gid"]: p["value"] for p in reopened if p["prop"] == "fontfamily"}
    assert faces == {gid: ("Times New Roman" if gid in serif else "Arial") for gid in families}
    assert dict(gid="axes_0.xticks", prop="color", value="#238230") in reopened
    assert dict(gid="axes_0.yticks", prop="color", value="#333333") in reopened


def test_iris_mixed_tick_directions_reopen_as_editable_native_marks(project):

    client, _ = project
    original = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()

    def axis_records(blob):
        (page,), _, _ = opju.read_graphs(blob)
        _, _, (start,), stop = page
        records = []
        for match in opju.AXIS_FORMAT.finditer(blob, start, stop):
            length, payload = opju.varint(blob, match.start() + 1)
            records.append((payload, payload + length))
        assert len(records) == 12
        return records

    a, z = axis_records(original)[3]
    native = bytearray(original[a:z])
    assert opju.sparse(native, 0, 76)[37] == 0xA0
    originwrite._replace_sparse(native, 37, b"\x90")
    mixed = original[:a] + native + original[z:]
    source = client.post("/api/assets/import?name=mixed.opju", data=mixed).get_json()
    panel = source["imported_chart"]
    marks = panel["chart"]["model"]["axes"][0]["tick_marks"]
    assert marks["x_major"] == dict(near=True, far=False, direction="in", width=2, color="spine")
    assert marks["x_minor"] == dict(near=True, far=False, direction="out", width=2.2, color="spine")

    def bottom_arms(chart, patches, file):
        rendered = _render(client, chart, patches, file=file)
        root = ET.fromstring(rendered["svg"])
        paths = {el.get("id"): el.get("d") for el in root.iter(NS + "path")}
        spans = {}
        # X=5 and X=4.75 in the native fixture, on the bottom spine.
        for mark in root.iter(NS + "use"):
            if mark.get("y") == "492.36" and mark.get("x") in ("247.32", "213.12"):
                path = paths[mark.get("{http://www.w3.org/1999/xlink}href")[1:]]
                y = list(map(float, NUMBER.findall(path)))[1::2]
                spans[mark.get("x")] = sorted(y)
        return rendered, spans

    _, before = bottom_arms(panel["chart"], panel["overrides"], source["id"])

    # The stored arms are 8 and 4 nominal units. Compare each endpoint
    # in the same 600 dpi coordinates as Viewer Copy Page.
    def device_offsets(spans):
        return {x: [round(y * 600 / 72) for y in offsets] for x, offsets in spans.items()}

    assert device_offsets(before) == {"247.32": [-69, 0], "213.12": [0, 34]}
    edits = panel["overrides"] + [dict(gid="axes_0.xticks", prop="direction", value="inout")]
    hot, after = bottom_arms(panel["chart"], edits, source["id"])
    assert device_offsets(after) == {"247.32": [-34, 34], "213.12": [-17, 17]}
    reply = post_origin_copy(
        client, source["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert reply.status_code == 201, reply.get_json()
    output = reply.get_json()
    saved = read_origin_copy(output)
    for index, ((src_a, src_z), (dst_a, dst_z)) in enumerate(
        zip(axis_records(mixed), axis_records(saved), strict=True)
    ):
        src = opju.sparse(mixed[src_a:src_z], 0, 76)
        dst = opju.sparse(saved[dst_a:dst_z], 0, 76)
        if index == 3:
            assert (src[37], opju.uint16(src, 74)) == (0x90, 80)
            assert (dst[37], opju.uint16(dst, 74)) == (0xF0, 40)
        else:
            assert dst == src
    reopened = client.post("/api/assets/import?name=saved.opju", data=saved).get_json()
    cold = reopened["imported_chart"]
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert bottom_arms(cold["chart"], cold["overrides"], reopened["id"])[1] == after


def test_iris_edits_both_tick_pens_without_changing_the_other_axis(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    uploaded = client.post("/api/assets/import?name=iris.opju", data=raw).get_json()
    panel = uploaded["imported_chart"]
    edits = panel["overrides"] + [
        dict(gid="axes_0.xticks", prop="width", value=5),
        dict(gid="axes_0.xticks", prop="minor_width", value=1),
    ]
    hot = _render(client, panel["chart"], edits, file=uploaded["id"])
    result = post_origin_copy(
        client, uploaded["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert result.status_code == 201, result.get_json()
    result = result.get_json()
    saved = read_origin_copy(result)

    def styles(blob):
        (page,), _, _ = opju.read_graphs(blob)
        return originaxisstyle.read(blob, page[2][0], page[3])

    original, candidate = styles(raw), styles(saved)
    source = original.edges["x", "near"]
    edited = candidate.edges["x", "near"]
    assert source.value("major") == 1000 and source.value("minor") == originaxisstyle.AUTO
    assert edited.value("major") == 2500 and edited.value("minor") == 500
    assert source.suffix == edited.suffix
    assert source.value("minor_length") == edited.value("minor_length") == originaxisstyle.AUTO
    for side in (("x", "far"), ("y", "near"), ("y", "far")):
        src, dst = original.edges[side], candidate.edges[side]
        assert original.body[src.start : src.end] == candidate.body[dst.start : dst.end]
    reopened = client.post("/api/assets/import?name=pens.opju", data=saved).get_json()
    model = reopened["imported_chart"]["chart"]["model"]
    marks = model["axes"][0]["tick_marks"]
    assert [marks[k]["width"] for k in ("x_major", "x_minor", "y_major", "y_minor")] == [
        5,
        1,
        2,
        2.2,
    ]
    assert model["dataset"] == panel["chart"]["model"]["dataset"]


@pytest.mark.parametrize(
    "name, archived",
    [
        ("XOffsetSym", False),
        ("2Ys_StackedCol", False),
        ("2Ys_StackedCol", True),
        ("TimeSeriesExplorer", False),
        ("TimeSeriesExplorer", True),
    ],
)
def test_origin_extended_tick_pens_survive_native_copy(project, monkeypatch, name, archived):

    source = (
        Path(__file__).parent / "fixtures" / "origin" / "originlab" / f"{name}.opju"
    ).read_bytes()
    client, _ = project

    def upload(file, data):
        return import_origin_page(client, f"{file}.opju", data)

    with monkeypatch.context() as old:
        if archived:
            old.setattr(originaxisstyle, "_tick_display_end", lambda *args: None)
        file, panel = upload("original", source)
    changes = {
        "XOffsetSym": [
            ("axes_0.xticks", "width", 4.5),
            ("axes_0.xticks", "minor_width", 3),
            ("axes_0.yticks", "width", 5.5),
            ("axes_0.yticks", "minor_width", 4),
        ],
        "2Ys_StackedCol": [("axes_0.xticks", "width", 4.5), ("axes_0.yticks", "minor_width", 2)],
        "TimeSeriesExplorer": [("axes_0.xticks", "width", 3.5), ("axes_1.yticks", "width", 2.5)],
    }[name]
    chart = panel["chart"]
    if name == "XOffsetSym":
        # Independent Viewer pens are 13 device units at 600 dpi (nominally 1.5 pt).
        assert {mark["width"] for mark in chart["model"]["axes"][0]["tick_marks"].values()} == {1.5}
        assert "axis_format" not in panel["omissions"]
    patches = [*panel["overrides"], *(dict(gid=g, prop=k, value=v) for g, k, v in changes)]
    hot = _render(client, chart, patches, file=file)
    response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    output = response.get_json()
    saved = read_origin_copy(output)
    other, reopened = upload("reopened", saved)
    cold = _render(client, reopened["chart"], reopened["overrides"], file=other)
    assert reopened["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    for gid, prop, expected in changes:
        assert _values(_element(hot, gid))[prop] == _values(_element(cold, gid))[prop] == expected

    def settings(raw):
        (graph,), _, _ = opju.read_graphs(raw)
        start, *other_layers = graph[2]
        return originaxisstyle.read(raw, start, other_layers[0] if other_layers else graph[3])

    original, copied = settings(source), settings(saved)
    if name == "XOffsetSym":
        for dim, widths in (("x", (2250, 1500)), ("y", (2750, 2000))):
            before = original.edges[dim, "near"]
            after = copied.edges[dim, "near"]
            assert before.value("major") == before.value("minor") == originaxisstyle.AUTO
            assert (after.value("major"), after.value("minor")) == widths
            assert after.scalars[91] == before.scalars[91] and after.suffix == before.suffix
    if name == "2Ys_StackedCol":
        near = copied.edges["y", "near"]
        assert near.value("minor") == 1000
        # Carry an old panel's 0.8-pt default into the copy when its other pen is edited.
        assert near.value("major") == (400 if archived else originaxisstyle.AUTO)
        a, b = (s.edges["y", "far"] for s in (original, copied))
        assert original.body[a.start : a.end] == copied.body[b.start : b.end]
    if name == "TimeSeriesExplorer":
        assert reopened["chart"]["model"]["range_views"] == chart["model"]["range_views"]
        assert original.edges["x", "near"].data_from(114).startswith(b"\x0ayyyy-MM-dd")
        assert copied.edges["x", "near"].value("major") == 1750


@pytest.mark.parametrize("legacy,fixed", [(True, 2), (False, 2.5), (False, 4)])
def test_independent_minor_length_reopens_and_stays_fixed_after_a_major_edit(
    project, monkeypatch, legacy, fixed
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    with monkeypatch.context() as mp:
        if legacy:
            render = originsave.origin_render
            mp.setattr(
                originsave,
                "origin_render",
                lambda *args, **kwargs: render(*args, **kwargs, native_tick_marks=False),
            )
        first = client.post("/api/assets/import?name=length.opju", data=raw).get_json()
    panel = first["imported_chart"]
    # The old canvas used matplotlib's 2pt minor marks and has no tick group object.
    assert ("tick_marks" not in panel["chart"]["model"]["axes"][0]) == legacy
    edits = panel["overrides"] + [dict(gid="axes_0.xlabel", prop="text", value="Fixed marks")]
    if not legacy:
        edits.append(dict(gid="axes_0.xticks", prop="minor_length", value=fixed))
    hot = _render(client, panel["chart"], edits, file=first["id"])
    assert _values(_element(hot, "axes_0.xticks"))["minor_length"] == fixed
    reply = post_origin_copy(
        client, first["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    if legacy:
        assert reply.status_code == 409 and reply.json["code"] == "origin_copy_axis_layout", (
            reply.json
        )
        upgrade = reply.json["params"]
        assert upgrade["patches"] == [
            dict(gid=f"axes_0.{dim}ticks", prop="minor_length", value=fixed) for dim in "xy"
        ]
        request = dict(
            id=first["id"],
            origin_source=panel["origin_source"],
            chart=upgrade["chart"],
            chart_source=upgrade["source"],
            patches=edits + upgrade["patches"],
        )
        preview = client.post("/api/engine/render", json={**request, "inline_svg": True})
        assert preview.status_code == 200, preview.json
        reply = client.post(
            "/api/assets/origin-copy",
            json={**request, "chart_revision": preview.json["chart_revision"]},
        )
    assert reply.status_code == 201, reply.get_json()
    obj = reply.get_json()
    saved = read_origin_copy(obj)
    (page,), _, _ = opju.read_graphs(saved)
    cart = originaxisstyle.read(saved, page[2][0], page[3])
    assert cart.edges["x", "near"].value("minor_length") == fixed * 10
    assert cart.edges["y", "near"].value("minor_length") == (20 if legacy else originaxisstyle.AUTO)
    opened = client.post("/api/assets/import?name=fixed.opju", data=saved).get_json()
    reopened = opened["imported_chart"]
    ax = reopened["chart"]["model"]["axes"][0]
    assert ax["tick_marks"]["x_minor"]["length"] == fixed
    assert "x" not in ax.get("minor_tick_length_ratio", {})
    later = reopened["overrides"] + [dict(gid="axes_0.xticks", prop="length", value=12)]
    rendered = _render(client, reopened["chart"], later, file=opened["id"])
    assert _values(_element(rendered, "axes_0.xticks"))["minor_length"] == fixed


@pytest.mark.parametrize("older_panel", [False, True], ids=["native-anchor", "cached-anchor"])
def test_iris_axis_title_angles_and_dragged_annotation_reopen_and_reset(
    project, monkeypatch, older_panel
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    asset = client.post("/api/assets/import?name=iris.opju", data=raw).get_json()
    dataset = asset["imported_chart"]["chart"]["model"]["dataset"]
    gids = ("axes_0.xlabel", "axes_0.ylabel", "fig.texts_0")
    original = _render(
        client,
        asset["imported_chart"]["chart"],
        asset["imported_chart"]["overrides"],
        file=asset["id"],
    )
    original_anchor = _element(original, gids[2])["anchor"]
    original_note = asset["imported_chart"]["chart"]["model"]["texts"][0]
    cached = {original_note["id"]: (original_note["x"], original_note["y"])}
    last_anchor = original_anchor
    for angles, caption, anchor in (
        ((15, 85, 12.5), "Sepal length (cm)", [0.46, 0.29]),
        ((330, 85, 0), "Sepal dimension (cm)", [0.39, 0.4473]),
        ((330, 85, 0), "Sepal dimension (cm)", None),
    ):
        panel = asset["imported_chart"]
        patches = (
            panel["overrides"]
            + [
                dict(gid=gid, prop="rotation", value=value)
                for gid, value in zip(gids, angles, strict=True)
            ]
            + [dict(gid=gids[0], prop="text", value=caption)]
        )
        if anchor is not None:
            patches.append(dict(gid=gids[2], prop="pos_frac", value=anchor))
        hot = _render(client, panel["chart"], patches, file=asset["id"])
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        with monkeypatch.context() as mp:
            use_cache = older_panel and anchor == [0.39, 0.4473]
            if use_cache:
                read = originsave.origin_render
                mp.setattr(
                    originsave,
                    "origin_render",
                    lambda *args, **kw: read(*args, **kw, saved_note_positions=cached),
                )
            asset = client.post(
                "/api/assets/import?name=edited.opju",
                data=read_origin_copy(saved),
            ).get_json()
        cold = asset["imported_chart"]
        rendered = _render(client, cold["chart"], cold["overrides"], file=asset["id"])
        assert tuple(_values(_element(rendered, gid))["rotation"] for gid in gids) == angles
        if anchor is not None:
            last_anchor = original_anchor if use_cache else anchor
        assert _element(rendered, gids[2])["anchor"] == pytest.approx(last_anchor)
        assert all((p["gid"], p["prop"]) != (gids[2], "pos_frac") for p in cold["overrides"])
        assert cold["chart"]["model"]["axes"][0]["xlabel"] == caption
        assert cold["chart"]["model"]["dataset"] == dataset


def _tick_text(view, axis):
    return [
        _values(item)["text"]
        for item in view["manifest"]["elements"]
        if item["gid"].startswith(f"axes_0.{axis}ticklabels_")
    ]


def _with_divisors(raw, changes):
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    _, x, z = next(
        (h, a, b) for h, a, b in opju.framed_prefixes(raw, layer, stop, 105) if h[70:73] == b"XB\0"
    )
    at = opju.record_frame(raw, x)[0]

    def frame(record):
        packed = originwrite._literal_runs(record)
        return b"\x80" + opju.encode_varint(len(packed)) + packed

    header = bytearray(len(opju.sparse_packet(raw[x:z], 1024)))
    header[2] = 6
    header[40] = 16
    parts = []
    for name, value in changes:
        header[70:72] = name
        text = value.ljust(20, b"\0")
        struct.pack_into("<I", header, 35, len(text))
        parts.append(frame(header) + b"\0" + frame(text) + bytes(4) + b"\n" + bytes(3))
    return originwrite._assemble(raw, {(at, z): b"".join(parts) + raw[at:z]})


@pytest.mark.parametrize("archived", [False, True])
def test_axis_divisors_follow_precision_edits_without_rescaling_data(
    project, monkeypatch, archived
):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/iris.opju"
    raw = _with_divisors(
        fixture.read_bytes(), [(b"OB", b"250*4/100"), (b"OL", b"1e-2"), (b"OR", b"300")]
    )
    with monkeypatch.context() as mp:
        if archived:
            mp.setattr(originaxisstyle, "tick_divisor", lambda _, text: (1, text))
        asset, page = import_origin_page(client, "Scaled.opju", raw)
    chart = page["chart"]
    axis = chart["model"]["axes"][0]
    assert axis["xlim"] == [4.2, 8.05] and axis["ylim"] == [0.6, 8.1]
    patches = [*page["overrides"]]

    def save():
        hot = _render(client, chart, patches, file=asset)
        return post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot), hot

    if archived:
        response, old = save()
        assert _tick_text(old, "x")[0] == "4.5"
        assert response.status_code == 409, response.get_json()
        assert response.json["code"] == "origin_copy_axis_layout"
        fix = response.json["params"]["axes"][axis["id"]]
        assert set(fix) == {"tick_divisors"}
        axis.update(fix)
    assert axis["tick_divisors"] == dict(x=10, y=0.01)
    base = _render(client, chart, patches, file=asset)
    assert list(map(float, _tick_text(base, "x"))) == pytest.approx(
        [0.45 + 0.05 * i for i in range(8)]
    )
    assert list(map(float, _tick_text(base, "y"))) == list(range(100, 801, 100))
    patches += [
        dict(gid="axes_0.xticks", prop="format", value="%.2f"),
        dict(gid="axes_0.yticks", prop="major_step", value=2),
    ]
    response, hot = save()
    assert _tick_text(hot, "x") == [f"{(4.5 + i / 2) / 10:.2f}" for i in range(8)]
    assert _tick_text(hot, "y") == ["200", "400", "600", "800"]
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.json)
    reopened, cold = import_origin_page(client, "Reopened.opju", saved)
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert _render(client, cold["chart"], cold["overrides"], file=reopened)["svg"] == hot["svg"]


def test_comma_divisors_are_portable_only_on_the_owned_edges(project):
    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    # The locale marker is independent of the layout version.
    raw = _with_divisors(
        source.replace(b"CPYUA 4.", b"CPYUA 4,", 1),
        [(b"OB", b"0,95"), (b"OL", b"0,001"), (b"OT", b"0,002")],
    )
    asset, page = import_origin_page(client, "Comma.opju", raw)
    chart = page["chart"]
    assert chart["model"]["axes"][0]["tick_divisors"] == {"x": 0.95, "y": 0.001}
    patches = [*page["overrides"], dict(gid="axes_0.ylabel", prop="color", value="#087976")]
    hot = _render(client, chart, patches, file=asset)
    reply = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved = read_origin_copy(reply.json)
    (_, _, [layer], stop), *_ = originchart.select_page(saved, None)
    values = {
        bytes(h[70:72]): opju.indexed_text_frame(saved, end + 1, stop)[0]
        for h, _, end in opju.framed_prefixes(saved, layer, stop, 105)
        if h[:3] == b"\0\0\x06" and h[70:72] in (b"OB", b"OL", b"OT")
    }
    assert values == {b"OB": b"95e-2", b"OL": b"1e-3", b"OT": b"0,002"}
    asset, page = import_origin_page(client, "Portable.opju", saved)
    assert _render(client, page["chart"], page["overrides"], file=asset)["svg"] == hot["svg"]


def test_secondary_labels_use_their_own_divisor_at_shared_positions(project):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/YSharedDoubleX.opju"
    raw = _with_divisors(fixture.read_bytes(), [(b"OT", b"8"), (b"OB", b"10\x00old")])
    asset, page = import_origin_page(client, "Split.opju", raw)
    chart = page["chart"]
    assert chart["model"]["axes"][0]["tick_divisors"] == {"x": 10, "top": 8}
    base = _render(client, chart, page["overrides"], file=asset)

    def top(view):
        return [
            (float(el.get("x")), el.text)
            for el in ET.fromstring(view["svg"]).iter(NS + "text")
            if 40 < float(el.get("y")) < 65
        ]

    assert [label for x, label in top(base)] == ["0.0", "0.3", "0.5", "0.8", "1.0", "1.3"]
    assert list(map(float, _tick_text(base, "x"))) == [0, 0.2, 0.4, 0.6, 0.8, 1]
    patches = [*page["overrides"], dict(gid="axes_1.xticks", prop="format", value="%.2f")]
    hot = _render(client, chart, patches, file=asset)
    assert [label for x, label in top(hot)] == [f"{i / 4:.2f}" for i in range(6)]
    assert [x for x, label in top(hot)] == pytest.approx([x for x, label in top(base)])
    response = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.json)
    assert b"10\x00old" in saved
    other, cold = import_origin_page(client, "Reopened.opju", saved)
    assert _render(client, cold["chart"], cold["overrides"], file=other)["svg"] == hot["svg"]


def test_mirrored_y_labels_share_one_divisor_and_reject_conflicts(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/PosNegBar.opju").read_bytes()
    # The first of the two existing zero fields belongs to the right edge.
    zero = b"\x80\x03\x010\x90"
    assert raw.count(zero) == 2
    raw = raw.replace(zero, b"\x80\x03\x012\x90", 1)
    with pytest.raises(opju.OriginFormatError, match="Different tick divisors"):
        originchart.import_page(raw, dict(tavotto="t", matplotlib="m", numpy="n"))
    raw = _with_divisors(raw, [(b"OL", b"2")])
    asset, page = import_origin_page(client, "Mirrored.opju", raw)
    chart = page["chart"]
    assert chart["model"]["axes"][0]["tick_divisors"] == {"y": 2}
    patches = page["overrides"]
    hot = _render(client, chart, patches, file=asset)
    labels = _tick_text(hot, "y")
    assert sorted(labels) == sorted(["-1.0", "-0.5", "0.0", "0.5", "1.0"] * 2)
    response = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    key, cold = import_origin_page(client, "Reopened.opju", read_origin_copy(response.json))
    assert _render(client, cold["chart"], cold["overrides"], file=key)["svg"] == hot["svg"]


def test_independent_right_y_keeps_its_own_units_when_the_scale_changes(project):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackedCol.opju"
    raw = _with_divisors(fixture.read_bytes(), [(b"OL", b"1000"), (b"OR", b"2")])
    asset, page = import_origin_page(client, "TwoUnits.opju", raw)
    chart = page["chart"]
    left, right = chart["model"]["axes"]
    assert left["tick_divisors"] == {"y": 1000} and right["tick_divisors"] == {"y": 2}
    patches = [*page["overrides"], dict(gid="axes_1.yticks", prop="major_step", value=0.4)]
    hot = _render(client, chart, patches, file=asset)

    def labels(index):
        return [
            float(_values(el)["text"])
            for el in hot["manifest"]["elements"]
            if el["gid"].startswith(f"axes_{index}.yticklabels_")
        ]

    assert max(labels(0)) == 30
    assert labels(1) == pytest.approx([0, 0.2, 0.4, 0.6, 0.8, 1])
    response = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    key, cold = import_origin_page(client, "Reopened.opju", read_origin_copy(response.json))
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert _render(client, cold["chart"], cold["overrides"], file=key)["svg"] == hot["svg"]


def test_ambiguous_or_invalid_tick_divisors_fail_before_display():
    source = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    for terms in ((b"1/0",), (b"1e999",), (b"2*var",), (b"0,2",), (b"10", b"100")):
        raw = _with_divisors(source, [(b"OB", v) for v in terms])
        with pytest.raises(opju.OriginFormatError, match="divisor"):
            originchart.import_page(raw, dict(tavotto="t", matplotlib="m", numpy="n"))


@pytest.mark.parametrize("name", ["iris.opju", "originlab/LogLog.opju"])
def test_native_tick_number_formats_reopen_and_reset_without_changing_the_other_side(project, name):

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin" / name).read_bytes()
    logarithmic = "LogLog" in name
    expected = (
        ["0.1", "1", "10", "100"] if logarithmic else [f"{4.5 + 0.5 * i:.1f}" for i in range(8)]
    )
    panel = client.post("/api/assets/import?name=source.opju", data=source).get_json()
    model = panel["imported_chart"]["chart"]["model"]
    dataset = model["dataset"]

    def opposite_labels(raw):
        layout = {}
        originchart.import_page(raw, model["engine"], layout=layout)
        return [
            opju.sparse(raw[span[1] : span[2]], 0, 80)
            for span in (layout["axis_frames"][4], layout["axis_frames"][10])
        ]

    for precision in (True, False):
        imported = panel["imported_chart"]
        patches = list(imported["overrides"])
        if precision:
            base = _render(client, imported["chart"], patches, file=panel["id"])
            assert _tick_text(base, "x") == expected
        x_format = "%.2f" if precision else "auto"
        y_format = "%.1f" if precision else "auto"
        patches.extend(
            [
                dict(gid="axes_0.xticks", prop="format", value=x_format),
                dict(gid="axes_0.yticks", prop="format", value=y_format),
            ]
        )
        hot = _render(client, imported["chart"], patches, file=panel["id"])
        response = post_origin_copy(
            client, panel["id"], imported, chart=imported["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        obj = response.get_json()
        raw = read_origin_copy(obj)
        assert opposite_labels(raw) == opposite_labels(source)
        panel = client.post("/api/assets/import?name=saved.opju", data=raw).get_json()
        again = panel["imported_chart"]
        assert again["chart"]["model"]["dataset"] == dataset
        cold = _render(client, again["chart"], again["overrides"], file=panel["id"])
        assert _tick_text(cold, "x") == _tick_text(hot, "x")
        assert _tick_text(cold, "y") == _tick_text(hot, "y")
        if precision:
            assert _tick_text(cold, "x") == [f"{float(v):.2f}" for v in expected]
        elif logarithmic:
            assert _tick_text(cold, "y") == ["0.001", "0.01", "0.1", "1", "10", "100"]
            assert _tick_text(cold, "x") == expected
        else:
            assert _tick_text(cold, "x") == expected


@pytest.mark.parametrize("widen", [False, True])
def test_legacy_log_ticks_save_the_powers_visible_in_the_old_panel(project, monkeypatch, widen):
    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    with monkeypatch.context() as mp:
        render = originsave.origin_render
        mp.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: render(*a, **kw, decimal_axes=(), log_tick_axes=()),
        )
        asset = client.post("/api/assets/import?name=legacy.opju", data=source).get_json()
    panel = asset["imported_chart"]
    assert "decimal_exponents" not in panel["chart"]["model"]["axes"][0]
    edits = panel["overrides"] + [dict(gid="axes_0.xlabel", prop="text", value="Time")]
    if widen:
        edits.append(dict(gid="axes_0", prop="xlim", value=[1e-6, 1e9]))
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    response = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    if widen:
        # The old worker omitted whole decade marks and grids. A native label
        # stride still draws them, which is neither the preview nor the original:
        # the range is left out and listed.
        noted_origin_copy(response, ("axes_0", "xlim", "unsupported"))
        return
    assert response.status_code == 201, response.get_json()
    obj = response.get_json()
    raw = read_origin_copy(obj)
    cold = client.post("/api/assets/import?name=legacy-edit.opju", data=raw).get_json()
    replay = cold["imported_chart"]
    assert "decimal_exponents" not in replay["chart"]["model"]["axes"][0]
    checked = _render(client, replay["chart"], replay["overrides"], file=cold["id"])
    for dim in ("x", "y"):

        def labels(view):
            return [
                (e["gid"], _values(e)["text"])
                for e in view["manifest"]["elements"]
                if e["gid"].startswith(f"axes_0.{dim}ticklabels_")
            ]

        assert labels(checked) == labels(hot)
        assert labels(checked) and "10^" in labels(checked)[0][1]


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


def test_descending_log_source_keeps_label_phase_across_two_range_edits(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    page, *_ = originchart.select_page(raw, "Graph2")
    pos = page[2][0]
    start, end = opju.record_frame(raw, pos)
    layer = bytearray(raw[pos:end])
    originwrite._replace_sparse(layer, 15, struct.pack("<3d", 1e6, 0.1, -2), allow_resize=True)
    raw = originwrite._assemble(
        raw, {(start, end): b"\x80" + originwrite._varbytes(len(layer)) + layer}
    )
    asset = client.post("/api/assets/import?name=descending.opju", data=raw).get_json()
    dataset = asset["imported_chart"]["chart"]["model"]["dataset"]

    def labels(snapshot):
        return [
            _values(e)["text"]
            for e in snapshot["manifest"]["elements"]
            if e["gid"].startswith("axes_0.xticklabels_")
        ]

    for limits, expected in (
        ([0.001, 1e5], ["0.001", "0.1", "10", "1000", "100000"]),
        ([0.034, 7e5], ["1", "100", "10000"]),
    ):
        panel = asset["imported_chart"]
        edits = panel["overrides"] + [dict(gid="axes_0", prop="xlim", value=limits)]
        hot = _render(client, panel["chart"], edits, file=asset["id"])
        assert labels(hot) == expected
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        raw = read_origin_copy(saved)
        page, *_ = originchart.select_page(raw, "Graph2")
        assert struct.unpack_from("<3d", opju.sparse(raw, page[2][0], 39), 15) == (
            limits[1],
            limits[0],
            -2,
        )
        asset = client.post("/api/assets/import?name=edited.opju", data=raw).get_json()
        cold = asset["imported_chart"]
        axis = cold["chart"]["model"]["axes"][0]
        assert axis["invert_x"] and axis["log_ticks"]["x"]["label_from"] == "upper"
        assert cold["chart"]["model"]["dataset"] == dataset
        assert (
            labels(_render(client, cold["chart"], cold["overrides"], file=asset["id"])) == expected
        )


def test_log_interval_copy_keeps_every_grid_and_independent_minor_visibility(project):
    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    asset = client.post("/api/assets/import?name=log.opju", data=source).get_json()

    def check(snapshot, visible):
        elements = snapshot["manifest"]["elements"]
        labels = [
            _values(e)["text"] for e in elements if e["gid"].startswith("axes_0.xticklabels_")
        ]
        assert labels == [f"{10.0**power:.2f}" for power in range(-12, 13, 2)]
        grids = [
            grid
            for group in ET.fromstring(snapshot["svg"]).iter()
            if group.get("id", "").startswith(("xtick_", "tv-grid-x_"))
            for grid in group.findall(".//{*}path[@clip-path]")
        ]
        minor = sum("stroke-dasharray" in grid.get("style", "") for grid in grids)
        # Origin Viewer shows 13 labelled decades in both copies. With
        # subdivisions off, the other 12 decades use the secondary pen.
        assert len(grids) - minor == (25 if visible else 13)
        assert minor == (192 if visible else 12)

    for visible in (False, True):
        panel = asset["imported_chart"]
        edits = panel["overrides"] + [
            dict(gid="axes_0", prop="xlim", value=[1e-12, 1e12]),
            dict(gid="axes_0.xticks", prop="format", value="%.2f"),
            dict(gid="axes_0.xticks", prop="minor_visible", value=visible),
        ]
        hot = _render(client, panel["chart"], edits, file=asset["id"])
        check(hot, visible)
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        native = read_origin_copy(saved)
        asset = client.post("/api/assets/import?name=new-log.opju", data=native).get_json()
        cold = asset["imported_chart"]
        assert panel["chart"]["model"]["dataset"] == cold["chart"]["model"]["dataset"]
        check(_render(client, cold["chart"], cold["overrides"], file=asset["id"]), visible)


def test_archived_raincloud_keeps_far_labels_and_mirrored_pens(project, monkeypatch):

    client, root = project
    raw = manual_bins("raincloud")
    with monkeypatch.context() as old:
        old.setattr(
            originchart,
            "import_selected_page",
            partial(originchart.import_selected_page, native_frame=False),
        )
        asset, panel = import_origin_page(client, "cloud.opju", raw)
    (source,) = root.rglob("*.opju")
    chart = panel["chart"]
    assert "frame_stroke" not in chart["model"]["axes"][0]
    edits = [*panel["overrides"], dict(gid="axes_0", prop="spine_top_linewidth", value=3)]
    hot = _render(client, chart, edits, file=asset)
    reply = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved = read_origin_copy(reply.get_json())
    assert source.read_bytes() == raw
    new_id, new_panel = import_origin_page(client, "reopened.opju", saved)
    reopened = new_panel["chart"]
    assert reopened["model"]["dataset"] == chart["model"]["dataset"]
    cold = _render(client, reopened, new_panel["overrides"], file=new_id)

    # The Y range is reversed, so the far X labels belong below the plot.
    _, top, _, height = chart["model"]["axes"][0]["rect"]

    def positions(render):
        pens = _values(_element(render, "axes_0"))
        assert pens["spine_top_linewidth"] == pens["spine_bottom_linewidth"] == 3
        ticks = [
            (node.text, float(node.get("x")), float(node.get("y")))
            for node in ET.fromstring(render["svg"]).iter(NS + "text")
            if (node.text or "").isdecimal()
        ]
        assert sorted(int(label) for label, _, _ in ticks) == [2, 4, 6, 8, 10]
        assert all(y > top + height for _, _, y in ticks)
        return ticks

    assert positions(cold) == positions(hot)


@pytest.mark.parametrize("legacy", [False, True], ids=["native-frame", "older-layout"])
def test_origin_plot_frame_uses_the_bottom_pen_on_only_missing_edges(project, monkeypatch, legacy):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    with monkeypatch.context() as old:
        if legacy:
            importer = originchart.import_selected_page
            old.setattr(
                originchart,
                "import_selected_page",
                lambda *a, **kw: importer(*a, **{**kw, "native_frame": False}),
            )
        asset = client.post("/api/assets/import?name=source.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    model = panel["chart"]["model"]
    assert ("frame_stroke" in model["axes"][0]) != legacy

    def frame_edges(render):
        group = ET.fromstring(render["svg"]).find(".//*[@id='axes_0.artists_0']")
        if group is None:
            return []
        paths = []
        for node in group.findall("{*}path"):
            move, x0, y0, line, x1, y1 = node.attrib["d"].split()
            assert (move, line) == ("M", "L")
            paths.append((tuple(map(float, (x0, y0, x1, y1))), node.attrib["style"]))
        return paths

    original = _render(client, panel["chart"], panel["overrides"], file=asset["id"])
    # Independent measurements from Origin Viewer's metafile, in physical page points.
    top = (112.8, 55.2, 638.88, 55.2)
    right = (638.88, 55.2, 638.88, 479.52)
    assert [d for d, _ in frame_edges(original)] == ([] if legacy else [top, right])

    edits = [dict(gid="axes_0", prop="spine_left_linewidth", value=6)]
    rounds = [(edits, False)]
    if not legacy:
        frame_gid = "axes_0.artists_0"
        geometry = _element(original, frame_gid)["geometry"]
        assert geometry["stroke"] and not geometry["fill"] and len(geometry["paths"]) == 2
        # No painted edge remains when all four axes are on. Its inspector
        # remains available and its empty stroke cannot capture the data area.
        all_axes = panel["overrides"] + [
            dict(gid="axes_0", prop="spine_" + side, value=True) for side in ("top", "right")
        ]
        full = _render(client, panel["chart"], all_axes, file=asset["id"])
        geom = _element(full, frame_gid)["geometry"]
        assert not geom["paths"] and not geom["stroke"] and not geom["fill"]
        edits += [
            dict(gid="axes_0", prop="spine_bottom_color", value="#997722"),
            dict(gid="axes_0", prop="spine_bottom_linewidth", value=3),
            dict(gid="axes_0", prop="spine_top", value=True),
        ]
        rounds = [(edits, True), ([dict(gid=frame_gid, prop="visible", value=False)], False)]
    for edit, expected in rounds:
        patches = panel["overrides"] + edit
        hot = _render(client, panel["chart"], patches, file=asset["id"])
        if edit is edits:
            reply = post_origin_copy(
                client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
            )
            bottom = {} if legacy else dict(x=3, x_minor=3)
            patches += shared_tick_widths(reply, y=6, y_minor=6, **bottom)
            hot = _render(client, panel["chart"], patches, file=asset["id"])
        edges = frame_edges(hot)
        assert [d for d, _ in edges] == ([right] if expected else [])
        if expected:
            assert "stroke: #997722" in edges[0][1] and "stroke-width: 3" in edges[0][1]
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        data = read_origin_copy(result)
        (_, _, (start,), _), _, _, _ = originchart.select_page(data, None)
        assert bool(opju.sparse(data, start, 139)[138] & 8) == expected
        asset = client.post("/api/assets/import?name=copy.opju", data=data).get_json()
        panel = asset["imported_chart"]
        assert panel["chart"]["model"]["dataset"] == model["dataset"]
        cold = _render(client, panel["chart"], panel["overrides"], file=asset["id"])
        assert frame_edges(cold) == edges
        assert _values(_element(cold, "axes_0"))["spine_left_linewidth"] == 6
        assert _values(_element(cold, "axes_0.artists_0"))["visible"] == expected


def test_a_mirrored_axis_line_is_drawn_and_written_on_both_edges(project):
    # The layer mirrors both axis lines without ticks and draws no layer frame.
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gStackedLines.opju").read_bytes()
    asset, panel = import_origin_page(client, "Stack.opju", raw)

    def spines(page):
        return {p["prop"]: p["value"] for p in page["overrides"] if p["prop"].startswith("spine_")}

    assert spines(panel)["spine_top"] is True and spines(panel)["spine_right"] is True

    def saved(**edit):
        chart = copy.deepcopy(panel["chart"])
        edits = [
            *panel["overrides"],
            *(dict(gid="axes_0", prop=k, value=v) for k, v in edit.items()),
        ]
        for _ in range(2):
            hot = _render(client, chart, edits, file=asset)
            reply = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
            if reply.status_code != 409:
                break
            for axis in chart["model"]["axes"]:
                axis.update(reply.get_json()["params"]["axes"].get(axis["id"], {}))
        assert reply.status_code == 201, reply.get_json()
        data = read_origin_copy(reply.get_json())
        return spines(import_origin_page(client, "Edited.opju", data)[1])

    hidden = saved(spine_top=False)
    assert hidden["spine_top"] is False
    assert hidden["spine_bottom"] is True and hidden["spine_right"] is True
    # One pen draws the axis and its mirror, in the preview as in the file.
    inked = saved(spine_top_color="#FF0000")
    assert inked["spine_top_color"] == inked["spine_bottom_color"] == "#FF0000"
    assert inked["spine_left_color"] == "#000000"


def test_hiding_minor_ticks_saves_without_their_interval(project):
    client, _ = project
    source = IRIS.parent / "originlab" / "XOffsetSym.opju"
    panel = _open(client, source.read_bytes(), "XOffsetSym")
    hidden = {
        **panel,
        "patches": [
            *panel["patches"],
            dict(gid="axes_0.yticks", prop="minor_visible", value=False),
        ],
    }
    view = _view(client, hidden)
    restored = _open(client, _save(client, hidden, view), "copy")
    cold = _view(client, restored)
    assert cold["svg"] == view["svg"]
    assert not _values(_element(cold, "axes_0.yticks"))["minor_visible"]


def test_hidden_minor_interval_set_by_the_user_is_not_dropped_silently(project):
    client, _ = project
    source = IRIS.parent / "originlab" / "XOffsetSym.opju"
    panel = _open(client, source.read_bytes(), "XOffsetSym")
    gid = "axes_0.yticks"
    step = _values(_element(_view(client, panel), gid))["minor_step"]
    hidden = {
        **panel,
        "patches": [
            *panel["patches"],
            dict(gid=gid, prop="minor_step", value=step / 2),
            dict(gid=gid, prop="minor_visible", value=False),
        ],
    }
    view = _view(client, hidden)
    response = client.post(
        "/api/assets/origin-copy", json={**hidden, "chart_revision": view["chart_revision"]}
    )
    assert response.status_code == 201, response.json
    listed = sorted((e["gid"], e["prop"], e["reason"]) for e in response.json["not_saved"])
    assert listed == [(gid, "minor_mode", "follows"), (gid, "minor_step", "unsupported")]
    # Hidden ticks are stored as none at all, so the copy holds no interval: the two
    # listed settings, and nothing else, differ from the preview.
    copy = _open(client, read_origin_copy(response.json), "copy")
    before, saved = _values_of(view), _values_of(_view(client, copy))
    assert {key for key in before if saved[key] != before[key]} == {
        (gid, "minor_mode"),
        (gid, "minor_step"),
    }
    assert saved[gid, "minor_visible"] is False


@pytest.mark.parametrize("name", ["clusterellipse", "ColumnLine"])
def test_automatic_minor_ticks_are_saved_as_the_interval_they_show(project, name):
    client, _ = project
    panel = _open(client, (IRIS.parent / "originlab" / f"{name}.opju").read_bytes(), name)
    gid = "axes_0.yticks"
    automatic = {
        **panel,
        "patches": [*panel["patches"], dict(gid=gid, prop="minor_mode", value="auto")],
    }
    view = _view(client, automatic)
    cold = _view(client, _open(client, _save(client, automatic, view), "copy"))
    assert cold["svg"] == view["svg"]
    assert _values(_element(cold, gid))["minor_mode"] == "step"


@pytest.mark.parametrize("family", ["Courier New", "Georgia", "Verdana", "SimSun", "SimHei"])
def test_common_tick_fonts_are_written_back(project, family):
    client, _ = project
    panel = _open(client, (IRIS.parent / "originlab" / "ColumnLine.opju").read_bytes(), "font")
    gid = "axes_0.yticks"
    edited = {
        **panel,
        "patches": [*panel["patches"], dict(gid=gid, prop="fontfamily", value=family)],
    }
    response = client.post("/api/engine/render", json={**edited, "inline_svg": True})
    if response.status_code != 200 or response.get_json().get("warnings"):
        pytest.skip(f"{family} is not installed here")
    view = _view(client, edited)
    cold = _view(client, _open(client, _save(client, edited, view), "copy"))
    assert cold["svg"] == view["svg"]
    assert _values(_element(cold, gid))["fontfamily"] == family


@pytest.mark.parametrize("gid", ["axes_0.ylabel", "axes_0.xlabel"])
def test_a_text_background_box_is_written_back(project, gid):
    client, _ = project
    panel = _open(client, (IRIS.parent / "originlab" / "ColumnLine.opju").read_bytes(), "box")
    wanted = {
        "bbox_visible": True,
        "bbox_facecolor": "#ffe080",
        "bbox_edgecolor": "#c00000",
        "bbox_linewidth": 2.0,
        "bbox_pad": 0.2,
    }
    patches = [dict(gid=gid, prop=prop, value=value) for prop, value in wanted.items()]
    edited = {**panel, "patches": [*panel["patches"], *patches]}
    view = _view(client, edited)
    cold = _view(client, _open(client, _save(client, edited, view), "copy"))
    assert cold["svg"] == view["svg"]
    values = _values(_element(cold, gid))
    assert {key: values[key] for key in wanted} == wanted


@pytest.mark.parametrize("name", ["BoxHist", "MeanRef"])
def test_a_boxed_note_is_still_read_after_saving(project, name):
    client, _ = project
    path = IRIS.parent / "originlab" / f"{name}.opju"
    panel = _open(client, path.read_bytes(), name)
    notes = [
        e["gid"]
        for e in _view(client, panel)["manifest"]["elements"]
        if e["gid"].startswith("fig.texts_") or ".texts_" in e["gid"] and "legend" not in e["gid"]
    ]
    wanted = {"bbox_visible": True, "bbox_facecolor": "#80c0ff", "bbox_edgecolor": "none"}
    wanted["bbox_alpha"] = 0.4
    patches = [dict(gid=notes[0], prop=prop, value=value) for prop, value in wanted.items()]
    edited = {**panel, "patches": [*panel["patches"], *patches]}
    view = _view(client, edited)
    cold = _view(client, _open(client, _save(client, edited, view), "copy"))
    assert cold["svg"] == view["svg"]
    values = _values(_element(cold, notes[0]))
    assert {key: values[key] for key in ("bbox_visible", "bbox_alpha")} == {
        "bbox_visible": True,
        "bbox_alpha": 0.4,
    }


@pytest.mark.parametrize(
    ("name", "note"),
    [
        (
            "box-solid",
            dict(bbox_facecolor="#c0e8ff", bbox_edgecolor="#ff0000", bbox_linewidth=2.0),
        ),
        ("box-faded", dict(bbox_edgecolor="none", bbox_alpha=0.4, bbox_pad=0.25)),
    ],
)
def test_boxes_saved_by_origin_are_read(project, name, note):
    client, _ = project
    path = IRIS.parent / "textbox" / f"{name}.opju"
    panel = _open(client, path.read_bytes(), name)
    elements = _view(client, panel)["manifest"]["elements"]
    boxed = [
        _values(e)
        for e in elements
        if e["gid"].startswith("fig.texts_") and _values(e)["bbox_visible"]
    ]
    assert len(boxed) == 1
    for prop, value in note.items():
        assert boxed[0][prop] == value, prop


def test_a_faded_box_with_a_border_asks_before_saving(project):
    client, _ = project
    panel = _open(client, (IRIS.parent / "originlab" / "ColumnLine.opju").read_bytes(), "fade")
    wanted = {"bbox_visible": True, "bbox_linewidth": 1.0, "bbox_alpha": 0.5}
    patches = [dict(gid="axes_0.xlabel", prop=p, value=v) for p, v in wanted.items()]
    edited = {**panel, "patches": [*panel["patches"], *patches]}
    view = _view(client, edited)
    response = client.post(
        "/api/assets/origin-copy",
        json={**edited, "chart_revision": view["chart_revision"], "document_id": "d", "name": "a"},
    )
    assert response.status_code == 409, response.get_json()
    assert response.get_json()["code"] == "origin_copy_text_opacity"
    proposed = response.get_json()["params"]["patches"]
    accepted = {
        **edited,
        "patches": [
            *(
                p
                for p in edited["patches"]
                if (p["gid"], p["prop"]) not in {(q["gid"], q["prop"]) for q in proposed}
            ),
            *proposed,
        ],
    }
    shown = _view(client, accepted)
    cold = _view(client, _open(client, _save(client, accepted, shown), "copy"))
    assert cold["svg"] == shown["svg"]


def _rendered(client, name, page):
    raw = (Path(__file__).parent / "fixtures/origin" / name).read_bytes()
    asset = client.post(f"/api/assets/import?name=x.opju&page={page}", data=raw).get_json()
    panel = asset["imported_chart"]
    hot = _render(client, panel["chart"], panel["overrides"], file=asset["id"])
    return panel["chart"]["model"], list(ET.fromstring(hot["svg"]).iter())


def test_heatmap_grid_set_above_the_data_is_not_covered_by_its_cells(project):
    client, _ = project
    model, elements = _rendered(client, "originlab/HeatmapLabel.opju", "Graph2")
    assert any(ax.get("grid_on_top") for ax in model["axes"])
    grids = [i for i, e in enumerate(elements) if (e.get("id") or "").startswith("tv-grid-")]
    fills = [
        max(i for i, e in enumerate(elements) if e in set(group.iter()))
        for group in elements
        if re.fullmatch(r"axes_\d+\.fill_\d+", group.get("id") or "")
    ]
    assert grids and fills and min(grids) > max(fills)


def test_no_grid_line_is_ruled_along_an_axis_end_that_has_no_frame(project):
    client, _ = project
    model, elements = _rendered(client, "originlab/gradbars.opju", "Graph1")
    assert not any(ax.get("grid_on_top") for ax in model["axes"])
    lines = [
        float(path.get("d").split()[2])
        for group in elements
        if (group.get("id") or "").startswith("tv-grid-y")
        for path in group.iter(f"{NS}path")
    ]
    # 四行之间三条，加上被 X 轴线盖住的底端一条；没有框线的顶端那条 Origin 不画。
    top = model["axes"][0]["rect"][1]
    assert len(lines) == 4 and min(lines) > top + 1


def test_marker_only_group_legend_frame_ends_inside_the_page_without_moving_the_legend(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Schoeller.opju").read_bytes()
    asset = client.post("/api/assets/import?name=x.opju&page=Graph3", data=raw).get_json()
    panel = asset["imported_chart"]
    hot = _render(client, panel["chart"], panel["overrides"], file=asset["id"])
    svg = ET.fromstring(hot["svg"])
    [group] = [g for g in svg.iter() if g.get("id") == "axes_0.legend"]
    frame = next(group.iter(f"{NS}path"))
    right = max(float(v) for v in re.findall(r"[-\d.]+", frame.get("d"))[::2])
    page = float(svg.get("viewBox").split()[2])
    legend = next(e for e in hot["manifest"]["elements"] if e["gid"] == "axes_0.legend")
    # 图例盒（选中框、拖动、存回读到的位置）仍是对称内边距的那一个；只有画出的框收回右边。
    box_right = (legend["bbox"][0] + legend["bbox"][2]) * page
    assert box_right - right == pytest.approx((0.34 - 0.125) * 18, abs=0.05)
    assert right < page < box_right


@pytest.mark.parametrize(
    ("name", "clipped"),
    [("originlab/clusterellipse.opju", [True]), ("originlab/xrdpdf.opju", [True, False])],
)
def test_edge_symbols_are_cut_at_the_frame_only_where_the_layer_clips_data(project, name, clipped):
    # Origin 里实测：“数据裁剪到图框”开着时，压在坐标范围端点上的符号被框线切掉一半；
    # xrdpdf 下层没开，基线上的三角整枚伸到框外。
    client, _ = project
    model, elements = _rendered(client, name, "Graph1")
    assert [ax.get("clip_data", False) for ax in model["axes"]] == clipped
    parents = {child: parent for parent in elements for child in parent}
    cut = {}
    for use in (e for e in elements if e.tag.endswith("}use")):
        node, clip, owner = use, bool(use.get("clip-path")), None
        while node in parents:
            node = parents[node]
            clip |= bool(node.get("clip-path"))
            owner = owner or re.match(r"axes_(\d+)\.lines_", node.get("id") or "")
        if owner:
            cut.setdefault(int(owner[1]), set()).add(clip)
    assert cut and all(found == {clipped[axis]} for axis, found in cut.items())
    assert (False in clipped) == any(False in found for found in cut.values())


def test_a_grouped_line_plot_paints_every_symbol_after_every_line(project):
    # 一个数据绘图按分组拆成几条线：Origin 里后一组的连线不压前一组的方块。
    client, _ = project
    _, elements = _rendered(client, "originlab/gLineSymbol.opju", "Graph1")
    order = [e.get("id") or "" for e in elements]
    links = [i for i, g in enumerate(order) if re.fullmatch(r"axes_0\.lines_\d+\.links", g)]
    lines = [i for i, g in enumerate(order) if re.fullmatch(r"axes_0\.lines_\d+", g)]
    assert len(lines) == len(links) == 4 and max(links) < min(lines)
    # 符号留在线自己的组里，连线那一组不带符号
    for found, group in ((False, links), (True, lines)):
        for i in group:
            assert any(e.tag.endswith("}use") for e in elements[i].iter()) is found


@pytest.mark.parametrize(
    ("name", "walled"),
    [("originlab/3DXRDBW.opju", False), ("originlab/glStackedLineSymb.opju", True)],
)
def test_an_open_3d_floor_is_a_bare_fill(project, name, walled):
    # 轴线由来源指定的开口底面，Origin 只铺色；有墙的盒子照画交线。
    client, _ = project
    _, elements = _rendered(client, name, "Graph1")
    floors = [e.get("style") for e in elements if "fill: #ebebeb" in (e.get("style") or "").lower()]
    assert floors and all(("stroke:" in style) == walled for style in floors)


def test_y_title_clears_the_end_label_of_a_log_axis_stored_a_hair_past_it(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    response = client.post("/api/assets/import?name=loglog.opju&page=Graph2", data=raw)
    assert response.status_code == 201, response.get_json()
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    # The saved lower limit is 0.001000000000000001; the 0.001 label is still drawn.
    assert chart["model"]["axes"][0]["ylim"][0] > 0.001
    elements = _render(client, chart, imported["overrides"], file=asset)["manifest"]["elements"]
    boxes = {e["gid"]: e.get("bbox") for e in elements}
    title, labels = boxes["axes_0.ylabel"], boxes["axes_0.yticks"]
    assert title[0] + title[2] < labels[0]


def test_grouped_profile_symbols_stay_over_the_lines_after_composing(project):
    # 合成时数据组按角色搬位置，另画的连线组要跟着走。
    client, _ = project
    _, elements = _rendered(client, "originlab/Schoeller.opju", "Graph3")
    order = [e.get("id") or "" for e in elements]
    lines = [i for i, g in enumerate(order) if re.fullmatch(r"axes_0\.lines_\d+", g)]
    links = [i for i, g in enumerate(order) if re.fullmatch(r"axes_0\.lines_\d+\.links", g)]
    # lines_9 是另一个数据绘图（均值符号），排在这组之前
    assert len(links) == 9 and max(links) < min(i for i in lines if i > min(links))


@pytest.mark.parametrize("hidden", [0, 3])
def test_hiding_one_grouped_line_takes_only_its_own_line_and_symbols(project, hidden):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gLineSymbol.opju").read_bytes()
    asset = client.post("/api/assets/import?name=x.opju&page=Graph1", data=raw).get_json()
    panel = asset["imported_chart"]
    edits = [*panel["overrides"], dict(gid=f"axes_0.lines_{hidden}", prop="visible", value=False)]
    svg = ET.fromstring(_render(client, panel["chart"], edits, file=asset["id"])["svg"])
    drawn = {}
    for group in svg.iter():
        if found := re.fullmatch(r"axes_0\.lines_(\d+)(\.links)?", group.get("id") or ""):
            tag = "path" if found[2] else "use"
            if any(e.tag.endswith("}" + tag) for e in group.iter()):
                drawn.setdefault(int(found[1]), set()).add(tag)
    assert drawn == {i: {"path", "use"} for i in range(4) if i != hidden}


def test_a_grouped_line_carries_its_links_group_wherever_the_line_is_addressed(project):
    # 画布即时预览按 svg_targets 改节点；导出的 SVG 里每个数据点只有一个符号。
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gLineSymbol.opju").read_bytes()
    asset = client.post("/api/assets/import?name=x.opju&page=Graph1", data=raw).get_json()
    panel = asset["imported_chart"]
    hot = _render(client, panel["chart"], panel["overrides"], file=asset["id"])
    for i in range(4):
        gid = f"axes_0.lines_{i}"
        wanted = [f"{gid}.links", gid]
        assert hot["manifest"]["svg_targets"][gid] == {"transform": wanted, "style": wanted}
    svg = ET.fromstring(hot["svg"])
    counts = [
        sum(e.tag.endswith("}use") for e in group.iter())
        for i in range(4)
        for group in [svg.find(f".//*[@id='axes_0.lines_{i}']")]
    ]
    assert counts == [10, 10, 9, 9]
    lines = [e for e in svg.iter() if re.fullmatch(r"axes_0\.lines_\d+(\.links)?", e.get("id", ""))]
    assert sum(e.tag.endswith("}use") for group in lines for e in group.iter()) == sum(counts)


def _values_of(view):
    return {
        (element["gid"], field["prop"]): field["value"]
        for element in view["manifest"]["elements"]
        for field in element["editable"]
        if "value" in field
    }
