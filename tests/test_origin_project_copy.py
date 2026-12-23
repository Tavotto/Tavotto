"""All graph panels submitted for a native save must replay from the same final bytes."""

import copy
import struct
import xml.etree.ElementTree as ET
from hashlib import sha256
from pathlib import Path

import pytest

from support.origin_http import post_origin_binding, read_origin_copy
from tavotto.engine import opju, originaxisstyle, originchart, originpack
from test_chart_native_api import _element, _render, _values, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _page(client, raw, name, graph):
    response = client.post(
        "/api/assets/import", query_string={"name": name, "page": graph}, data=raw
    )
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    chart = asset["imported_chart"]
    return dict(
        id=asset["id"],
        chart=chart["chart"],
        patches=chart["overrides"],
        origin_source=chart["origin_source"],
    )


def _display(client, page):
    hot = _render(client, page["chart"], page["patches"], file=page["id"])
    return {**page, "chart_revision": hot["chart_revision"]}


def test_automatic_frame_follows_its_column_until_an_explicit_colour(project):
    client, root = project
    raw = (FIXTURES / "2Ys_StackedCol.opju").read_bytes()
    panel = _page(client, raw, "Twin.opju", "Graph3")
    asset = root / panel["id"]
    original_svg = asset.read_bytes()
    original = root / "tavottofile" / "chart_sources" / (panel["origin_source"]["sha256"] + ".opju")
    assert original.read_bytes() == raw
    before = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    assert _values(_element(before, "axes_0"))["spine_top_color"].lower() == "#b25757"
    panel["patches"].append(dict(gid="axes_0", prop="spine_top", value=True))
    for i, (fill, chosen, expected) in enumerate(
        [
            ("#113688", None, "#0b255f"),
            ("#1ddea8", None, "#149b75"),
            # Explicitly choosing the current colour must still detach the link.
            (None, "#149b75", "#149b75"),
            ("#f3f7fa", None, "#149b75"),
        ]
    ):
        if fill:
            panel["patches"].append(dict(gid="axes_0.barseries_0", prop="facecolor", value=fill))
        if chosen:
            panel["patches"].append(dict(gid="axes_0", prop="spine_top_color", value=chosen))
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        assert _values(_element(hot, "axes_0"))["spine_top_color"].lower() == expected
        saved = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert saved.status_code == 201, saved.json
        data = read_origin_copy(saved.json)
        panel = _page(client, data, f"Reopened{i}.opju", "Graph3")
        assert ("spine_fill_links" in panel["chart"]["model"]["axes"][0]) == (i < 2)
        assert (
            _render(client, panel["chart"], panel["patches"], file=panel["id"])["svg"] == hot["svg"]
        )
    assert original.read_bytes() == raw
    assert asset.read_bytes() == original_svg


def test_linked_frame_control_saves_the_four_effective_side_pens(project):
    client, _ = project
    raw = (FIXTURES / "2Ys_StackedCol.opju").read_bytes()
    panel = _page(client, raw, "Twin.opju", "Graph3")
    # SpineFrameCard clears the individual settings before a linked edit.
    panel["patches"] = [
        p
        for p in panel["patches"]
        if not (
            p["gid"] == "axes_0"
            and p["prop"].startswith("spine_")
            and p["prop"].endswith(("_color", "_linewidth"))
        )
    ]
    for prop, value in [
        ("spine_top", True),
        ("spine_color", "#117766"),
        ("spine_linewidth", 2.4),
        ("spine_right_color", "#a53186"),
        ("spine_bottom_linewidth", 1.2),
    ]:
        panel["patches"].append(dict(gid="axes_0", prop=prop, value=value))
    hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    saved = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
    )
    assert saved.status_code == 201, saved.json
    data = read_origin_copy(saved.json)
    cold = _page(client, data, "After.opju", "Graph3")
    scene = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert scene["svg"] == hot["svg"]
    axis = _values(_element(scene, "axes_0"))
    for side in ("left", "right", "top", "bottom"):
        assert axis[f"spine_{side}_color"].lower() == ("#a53186" if side == "right" else "#117766")
        assert axis[f"spine_{side}_linewidth"] == (1.2 if side == "bottom" else 2.4)


def test_automatic_spines_and_labels_use_the_column_on_each_ordinate(project):
    from tavotto.engine import opju, originaxisstyle, originchart, originwrite

    client, _ = project
    raw = (FIXTURES / "2Ys_StackedCol.opju").read_bytes()
    (_, _, [start], end), *_ = originchart.select_page(raw, "Graph3")
    frames = opju.axis_format_frames(raw, start, end)
    changes = {}
    for index in (3, 9, 11):
        tag, first, last = frames[index]
        packet = bytearray(raw[first:last])
        originwrite._replace_sparse(packet, 362, originaxisstyle.INHERITED_INK, allow_resize=True)
        changes[tag, last] = b"\x80" + opju.encode_varint(len(packet)) + packet
    panel = _page(client, originwrite._assemble(raw, changes), "Axes.opju", "Graph3")
    for i, (primary, secondary) in enumerate((("#b25757", "#668099"), ("#0b255f", "#149b75"))):
        if i:
            panel["patches"].extend(
                [
                    dict(gid="axes_0.barseries_0", prop="facecolor", value="#113688"),
                    dict(gid="axes_1.barseries_0", prop="facecolor", value="#1ddea8"),
                ]
            )
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        axis = _values(_element(hot, "axes_0"))
        for side in ("bottom", "top", "left", "right"):
            assert axis[f"spine_{side}_color"].lower() == (
                secondary if side == "right" else primary
            )
        for gid, colour in (
            ("axes_0.xticks", primary),
            ("axes_0.yticks", primary),
            ("axes_1.yticks", secondary),
        ):
            fields = _values(_element(hot, gid))
            assert fields["color"].lower() == colour
            assert fields["mark_color"].lower() == colour


def test_archived_tick_geometry_preserves_edits_and_matches_viewer(project, monkeypatch):

    client, root = project
    raw = (FIXTURES / "BarStyle.opju").read_bytes()
    read = originchart.import_selected_page

    def previous(*args, **kwargs):
        page = read(*args, **kwargs)
        del page[1]["model"]["axes"][0]["tick_geometry"]
        return page

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", previous)
        panel = _page(client, raw, "Archived.opju", "Graph1")
    source = (root / panel["id"]).read_bytes()
    gid = "axes_0.yticks"
    panel["patches"].extend(
        [
            dict(gid=gid, prop="length", value=44),
            dict(gid=gid, prop="mark_color", value="#A92345"),
            dict(gid=gid, prop="minor_mark_color", value="#176483"),
        ]
    )
    before = _display(client, panel)
    upgrade = client.post("/api/assets/origin-copy", json=before)
    assert upgrade.status_code == 409 and upgrade.json["code"] == "origin_copy_axis_layout"
    change = upgrade.json["params"]
    assert change["patches"] == []
    assert not list((root / "tavottofile/export").glob("*.opju"))
    panel.update(chart=change["chart"], chart_source=change["source"])
    hot = client.post("/api/engine/render", json={**panel, "inline_svg": True}).get_json()
    values = _values(_element(hot, gid))
    assert (values["length"], values["minor_length"], values["width"]) == (44, 22, 1.5)
    # Copy Page in Viewer at 600 dpi. Check the actual path and pick geometry,
    # not just the values returned to the inspector.
    svg = ET.fromstring(hot["svg"])
    page_width = float(svg.attrib["viewBox"].split()[2]) * 600 / 72
    paths = _element(hot, "axes_0")["tickmarks"]["y"]["paths"]
    lengths = {
        round(abs(path["points"][-1][0] - path["points"][0][0]) * page_width) for path in paths
    }
    assert lengths == {377, 189}
    for ink, expected in (("#a92345", 377), ("#176483", 189)):
        (marker,) = [m for m in svg.findall(".//{*}path") if ink in m.get("style", "")]
        start, end = marker.attrib["d"].split("L")
        assert round((float(start.split()[1]) - float(end.split()[0])) * 600 / 72) == expected
    saved = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
    )
    assert saved.status_code == 201, saved.json
    data = read_origin_copy(saved.json)
    cold = _page(client, data, "Reopened.opju", "Graph1")
    assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
    assert (root / panel["id"]).read_bytes() == source


def test_automatic_minor_arms_keep_following_after_save_and_direction_change(project):

    client, _ = project
    raw = (FIXTURES / "MeanRef.opju").read_bytes()
    page = _page(client, raw, "Scaled.opju", "Graph2")
    gid = "axes_0.yticks"
    # At layer factor .88, native 17.9 gives 8.9 per minor arm. Changing
    # to two 18.1 arms then gives two 9.0 arms. A user-specified length
    # overrides the automatic one even when it happens to be equal.
    for direction, length, fixed, expected, field in [
        ("out", 15.752, False, 7.832, originaxisstyle.AUTO),
        ("inout", 31.856, False, 15.84, originaxisstyle.AUTO),
        ("inout", 31.856, True, 15.84, 90),
        ("inout", 35.2, False, 15.84, 90),
    ]:
        page["patches"].extend(
            [
                dict(gid=gid, prop="length", value=length),
                dict(gid=gid, prop="direction", value=direction),
            ]
        )
        if fixed:
            page["patches"].append(dict(gid=gid, prop="minor_length", value=expected))
        hot = _render(client, page["chart"], page["patches"], file=page["id"])
        assert _values(_element(hot, gid))["minor_length"] == pytest.approx(expected, abs=0.005)
        saved = client.post(
            "/api/assets/origin-copy", json={**page, "chart_revision": hot["chart_revision"]}
        )
        assert saved.status_code == 201, saved.json
        raw = read_origin_copy(saved.json)
        (_, _, [layer], stop), *_ = originchart.select_page(raw, "Graph2")
        cart = originaxisstyle.read(raw, layer, stop)
        assert cart.edges["y", "near"].value("minor_length") == field
        page = _page(client, raw, saved.json["file"], "Graph2")
        assert _render(client, page["chart"], page["patches"], file=page["id"])["svg"] == hot["svg"]


def _resize_layer(raw, scale):
    (_, _, (layer,), _), *_ = originchart.select_page(raw, None)
    changes = {}
    originpack.replace_header_fields(
        raw,
        changes,
        opju.record_frame(raw, layer),
        [(139, struct.pack("<d", 1), struct.pack("<d", scale))],
    )
    return originpack.assemble(raw, changes)


def test_scaled_opposite_ruler_keeps_automatic_pens_until_explicitly_edited(project):
    client, _ = project
    raw = _resize_layer((FIXTURES / "YSharedDoubleX.opju").read_bytes(), 0.8)
    panel = _page(client, raw, "Double.opju", "Graph1")

    def saved(edits):
        panel["patches"].extend(edits)
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        response = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert response.status_code == 201, response.json
        data = read_origin_copy(response.json)
        cold = _page(client, data, response.json["file"], "Graph1")
        assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == hot["svg"]
        return data, cold

    def axes(data):
        (_, _, (layer,), stop), *_ = originchart.select_page(data, None)
        return originaxisstyle.read(data, layer, stop)

    data, panel = saved([dict(gid="axes_0.lines_0", prop="color", value="#991155")])
    assert axes(data).body == axes(raw).body
    top = "axes_1.xticks"
    values = {e["prop"]: e["value"] for e in panel["patches"] if e["gid"] == top}
    assert (values["width"], values["length"], values["fontsize"]) == (1.2, 6.4, 14.4)
    changed, panel = saved(
        [
            dict(gid=top, prop="width", value=2.4),
            dict(gid=top, prop="length", value=5.6),
            dict(gid=top, prop="fontsize", value=16),
        ]
    )
    marks = axes(changed).edges
    assert marks["x", "far"].value("major") == 1500
    assert marks["x", "far"].value("minor") == originaxisstyle.AUTO
    assert marks["x", "near"].value("major") == originaxisstyle.AUTO


@pytest.mark.parametrize(
    "name,linewidth,length,fontsize,grid,scale",
    [
        ("MeanRef", 1.32, 7.04, 15.84, 0.44, None),
        ("MeanConnBox", 1.9, 7.6, 17.1, 0.475, None),
        ("gStackedCol", 1.245, 6.64, 14.94, 0.415, None),
        ("gLine", 0.855, 4.56, 10.26, 0.285, 0.57),
        ("clusterscatters", 0.855, 4.56, 10.26, 0.285, 0.57),
        # A triangulation stores 1.4, but applying it to these axes would
        # disagree with the original page and Viewer.
        ("Delaunay", 0.89, 4.8, 10, 0.3, None),
    ],
)
def test_flat_layer_pens_and_type_share_page_units(name, linewidth, length, fontsize, grid, scale):
    from test_origin_chart import ENGINE

    raw = (FIXTURES / (name + ".opju")).read_bytes()
    if scale is not None:
        raw = _resize_layer(raw, scale)
    _, chart, patches, _ = originchart.import_page(raw, ENGINE)
    axis = chart["model"]["axes"][0]
    values = {(p["gid"], p["prop"]): p["value"] for p in patches}
    assert values["axes_0", "spine_bottom_linewidth"] == linewidth
    assert values["axes_0.yticks", "length"] == length
    assert values["axes_0.yticks", "fontsize"] == fontsize
    assert axis["gridlines"]["y_major"]["linewidth"] == grid
    if name != "Delaunay":
        assert axis["tick_marks"]["y_major"]["width"] == linewidth


@pytest.mark.parametrize("archived", [None, "axes", "curves", "both"])
def test_scaled_native_pens_preview_together_and_survive_a_second_save(
    project, monkeypatch, archived
):

    client, root = project
    raw = (FIXTURES / "MeanRef.opju").read_bytes()
    read = originchart.import_selected_page

    def nominal(*args, **kwargs):
        if archived in ("axes", "both"):
            kwargs["native_cartesian_scale"] = False
        result = read(*args, **kwargs)
        if archived in ("curves", "both"):
            result[1]["model"]["series"][0]["style"].update(linewidth=1.5, markersize=2)
        return result

    with monkeypatch.context() as mp:
        if archived:
            mp.setattr(originchart, "import_selected_page", nominal)
        panel = _page(client, raw, "Spectra.opju", "Graph2")

    def save():
        hot = client.post("/api/engine/render", json={**panel, "inline_svg": True})
        assert hot.status_code == 200, hot.json
        result = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot.json["chart_revision"]}
        )
        return hot.json["svg"], result

    def reopen():
        svg, result = save()
        assert result.status_code == 201, result.json
        data = read_origin_copy(result.json)
        cold = _page(client, data, result.json["file"], "Graph2")
        assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
        assert _render(client, cold["chart"], cold["patches"], file=cold["id"])["svg"] == svg
        return cold

    gid = "axes_0.yticks"
    member = "axes_0.lines_2"
    panel["patches"].extend(
        [
            dict(gid=member, prop="linewidth", value=2.251),
            dict(gid=member, prop="markersize", value=10.012),
            dict(gid=gid, prop="width", value=3.2),
            dict(gid=gid, prop="minor_width", value=1.8),
            dict(gid=gid, prop="minor_length", value=5.5),
            dict(gid="axes_0", prop="spine_bottom_linewidth", value=1.76),
            dict(gid="axes_0.xlabel", prop="text", value="Wavelength"),
        ]
    )
    if archived:
        _, upgrade = save()
        assert upgrade.status_code == 409 and upgrade.json["code"] == "origin_copy_axis_layout"
        change = upgrade.json["params"]
        assert all(p["prop"] != "spine_bottom_linewidth" for p in change["patches"])
        reset = change.get("reset_legend_anchors", [])
        assert reset == ([] if archived == "curves" else ["axes_0.legend"])
        panel["patches"] = [
            p for p in panel["patches"] if p["prop"] != "loc_frac" or p["gid"] not in reset
        ]
        panel.update(chart=change["chart"], chart_source=change["source"])
        panel["patches"].extend(change["patches"])
    style = panel["chart"]["model"]["series"][0]["style"]
    assert (style["linewidth"], style["markersize"]) == (1.32, 1.76)
    _, result = save()
    assert result.status_code == 409 and result.json["code"] == "origin_copy_axis_points"
    assert not list((root / "tavottofile/export").glob("*.opju"))
    points = result.json["params"]["patches"]
    assert {(p["gid"], p["prop"]): p["value"] for p in points} == {
        (gid, "width"): 3.19968,
        (gid, "minor_width"): 1.80048,
        (gid, "minor_length"): 5.456,
        (member, "linewidth"): 2.25104,
        (member, "markersize"): 10.01264,
    }
    panel["patches"].extend(points)
    panel = reopen()
    style = panel["chart"]["model"]["series"][0]["style"]
    assert (style["linewidth"], style["markersize"]) == (2.25104, 10.01264)
    legend = "axes_0.legend"
    assert dict(gid=legend, prop="fontsize", value=19.36) in panel["patches"]
    assert dict(gid=legend, prop="edgecolor", value="none") in panel["patches"]
    panel["patches"].extend(
        [
            dict(gid=gid, prop="mark_color", value="#A92345"),
            dict(gid=legend, prop="fontsize", value=17.15),
            dict(gid=legend, prop="edgecolor", value="#316EAA"),
            dict(gid=legend, prop="frame_linewidth", value=1.2),
            dict(gid=legend, prop="loc_frac", value=[0.25, 0.43]),
            dict(gid=legend + ".texts_1", prop="text", value="Peak B"),
        ]
    )
    _, result = save()
    assert result.status_code == 409 and result.json["code"] == "origin_copy_legend_size"
    advice = result.json["params"]
    assert advice["half_point_legends"] == [legend]
    assert advice["legend_scales"] == {legend: 0.88}
    assert {p["prop"]: p["value"] for p in advice["patches"]} == {
        "fontsize": 17.16,
        "frame_linewidth": 1.20032,
    }
    panel["patches"].extend(advice["patches"])
    cold = reopen()
    assert dict(gid=legend, prop="loc_frac", value=[0.25, 0.43]) in cold["patches"]
    assert dict(gid=legend, prop="fontsize", value=17.16) in cold["patches"]
    assert cold["chart"]["binding"]["legend"][0]["entries"][1]["label"] == "Peak B"
    axis = cold["chart"]["model"]["axes"][0]
    assert axis["xlabel"] == "Wavelength"
    assert axis["tick_marks"]["y_major"]["width"] == 3.19968
    assert axis["tick_marks"]["y_minor"]["length"] == 5.456
    assert dict(gid="axes_0", prop="spine_bottom_linewidth", value=1.76) in cold["patches"]
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def _grid_value(client, panel, value):
    chart = panel["chart"]
    rows = copy.deepcopy(chart["model"]["dataset"]["grids"]["grid1"]["values"])
    assert rows[1][2] == 990
    rows[1][2] = value
    bound = post_origin_binding(
        client,
        panel["id"],
        chart,
        grid_id="grid1",
        grid_text="\n".join("\t".join(map(str, row)) for row in rows),
    )
    assert bound.status_code == 200, bound.get_json()
    return _display(client, {**panel, "chart": bound.get_json()})


def test_show_one_masked_title_and_relabel_the_shared_group_on_canvas(project):

    client, root = project
    raw = (FIXTURES / "DistBoxData.opju").read_bytes()
    panel = _page(client, raw, "Groups.opju", "Graph1")
    original = panel["chart"]["model"]["dataset"]
    title = "axes_1.xlabel"
    tick = "axes_0.yticklabels_0"
    panel["patches"].extend(
        [
            dict(gid=title, prop="visible", value=True),
            dict(gid=tick, prop="text", value="Batch A"),
        ]
    )
    for i in range(2):
        expected = "Batch A" if i == 0 else "Batch A (kg)"
        if i:
            chart = panel["chart"]
            response = post_origin_binding(
                client, panel["id"], chart, depth_headers={"Book1_A": {"unit": "kg"}}
            )
            assert response.status_code == 200, response.get_json()
            panel["chart"] = response.get_json()
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        assert _values(_element(hot, title))["text"] == expected
        assert _values(_element(hot, tick))["text"] == "Batch A"
        result = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert result.status_code == 201, result.get_json()
        path = root / "tavottofile/export" / result.get_json()["file"]
        data = path.read_bytes()
        (_, _, layers, end), _, records, _ = originchart.select_page(data, "Graph1")
        assert opju.worksheet_labels(data, records["Book1_A"].labels)[1:3] == (
            "Batch A",
            "kg" if i else "",
        )
        assert opju.sparse(data, layers[1], 3)[2] == 0x47
        # Exchanged axes draw the native left ordinate horizontally.
        titles = originchart._texts(data, layers[1], end, {}, {})
        assert (titles["YL"][0], titles["XB"][0]) == ("%(?Y)", "%(?X)")
        panel = _page(client, data, path.name, "Graph1")
        assert panel["chart"]["model"]["dataset"] == original
        cold = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        assert _values(_element(cold, title))["text"] == expected
        assert _values(_element(cold, title))["visible"] is True
        for gid in ("axes_0.xlabel", "axes_1.legend", "axes_1.ylabel"):
            assert _values(_element(cold, gid))["visible"] is False


@pytest.mark.parametrize(
    ("name", "page", "gid"),
    [
        ("HorBox", "Graph2", "axes_0.xlabel"),
    ],
)
def test_archived_worksheet_titles_keep_native_links_after_a_style_edit(
    project, monkeypatch, name, page, gid
):

    client, root = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    reader = originchart.import_selected_page
    with monkeypatch.context() as old:
        old.setattr(
            originchart,
            "import_selected_page",
            lambda *args, **kw: reader(*args, **{**kw, "native_worksheet_titles": False}),
        )
        panel = _page(client, raw, name + ".opju", page)
    before = panel["chart"]["model"]["axes"][0]
    assert "axis_label_links" not in before
    panel["patches"].append(dict(gid=gid, prop="color", value="#286899"))
    saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert saved.status_code == 201, saved.get_json()
    path = root / "tavottofile/export" / saved.get_json()["file"]
    fresh = _page(client, path.read_bytes(), path.name, page)
    assert fresh["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    axis = fresh["chart"]["model"]["axes"][0]
    link = axis["axis_label_links"]["x"]
    assert link["column"] == "Book1_A"
    actual = _render(client, fresh["chart"], fresh["patches"], file=fresh["id"])
    assert _values(_element(actual, gid))["color"].lower() == "#286899"


def test_save_shared_native_column_only_when_every_displayed_page_agrees(project, monkeypatch):
    client, root = project
    raw = (FIXTURES / "HeatmapGroup_Preview.opju").read_bytes()
    a, b, unrelated = [
        _page(client, raw, "Heat.opju", name) for name in ("Graph4", "Graph2", "Graph6")
    ]
    a = _grid_value(client, a, 1050)
    unrelated = _display(client, unrelated)
    directory = root / "tavottofile/export"

    # A conflicting write fails on its record. A stale, unedited view supplies no
    # record to conflict with: only replaying the merged project can catch it.
    for other, reason in [
        (_grid_value(client, b, 1001), "origin_copy_shared_conflict"),
        (_display(client, b), "origin_copy_unavailable"),
    ]:
        failure = client.post("/api/assets/origin-copy", json={"pages": [a, other]})
        assert failure.status_code == 409, failure.get_json()
        error = failure.get_json()
        assert error["code"] == "origin_copy_page_failed"
        assert error["params"]["page"] == "Graph2"
        assert error["params"]["reason"] == reason
        if reason == "origin_copy_unavailable":
            assert "Source data differs after replay" in error["params"]["cause"]["detail"]
        assert not list(directory.glob("*.opju"))

    b = _grid_value(client, b, 1050)
    # Share the archive index only within this save. Every displayed panel,
    # including both snapshots of Graph2, must re-read the final copy.
    scans = []
    read = originchart._project_pages

    def observe(data):
        scans.append(sha256(data).digest())
        return read(data)

    panels = [unrelated, a, b, b]
    with monkeypatch.context() as mp:
        mp.setattr(originchart, "_project_pages", observe)
        result = client.post("/api/assets/origin-copy", json={"pages": panels})
    assert result.status_code == 201, result.get_json()
    receipt = result.get_json()
    assert receipt["preview"] == "unchanged"
    assert receipt["pages"] == ["Graph6", "Graph4", "Graph2"]
    assert receipt["sibling_previews"] == dict.fromkeys(
        ["Graph1", "Graph2", "Graph3", "Graph4", "Graph5"], "updated"
    )
    (saved,) = directory.glob("*.opju")
    assert saved.name == receipt["file"] == "Heat-edited.opju"
    assert scans.count(sha256(raw).digest()) == 1
    assert scans[-len(panels) :] == [sha256(saved.read_bytes()).digest()] * len(panels)
    for graph, expected in (("Graph2", 1050), ("Graph4", 1050), ("Graph6", 990)):
        cold = _page(client, saved.read_bytes(), saved.name, graph)
        assert cold["chart"]["model"]["dataset"]["grids"]["grid1"]["values"][1][2] == expected
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_independent_y_scales_preview_and_reopen_both_minor_intervals(project):
    client, root = project
    raw = (FIXTURES / "BeAf2Ys.opju").read_bytes()
    panel = _page(client, raw, "Two scales.opju", "Graph1")
    left, right = "axes_0.yticks", "axes_1.yticks"
    panel["patches"].extend(
        [
            dict(gid=left, prop="minor_step", value=0.82),
            dict(gid=right, prop="minor_step", value=0.041),
        ]
    )
    response = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert response.status_code == 409 and response.json["code"] == "origin_copy_minor_step"
    assert not list((root / "tavottofile/export").glob("*.opju"))
    edits = response.json["params"]["patches"]
    # 2 / 0.82 is closer to 2 than 3, but 2/3 is closer to 0.82 than 2/2.
    assert edits == [
        dict(gid=left, prop="minor_step", value=2 / 3),
        dict(gid=right, prop="minor_step", value=0.1 / 3),
    ]
    panel["patches"].extend(edits)
    response = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert response.status_code == 201, response.json
    data = (root / "tavottofile/export" / response.json["file"]).read_bytes()
    cold = _page(client, data, "Updated.opju", "Graph1")
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert cold["chart"]["model"]["axes"][1]["linear_ticks"]["y"]["minor_count"] == 2
    opened = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    for gid, step in ((left, 2), (right, 0.1)):
        values = _values(_element(opened, gid))
        assert values["major_step"] == step
        assert values["minor_mode"] == "step"
        assert values["minor_step"] == round(step / 3, 6)
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_opposite_subdivisions_use_the_visible_step_and_preserve_the_authored_one(project):
    client, root = project
    raw = (FIXTURES / "2Ys_StackedCol.opju").read_bytes()
    panel = _page(client, raw, "Wide.opju", "Graph3")
    gid = "axes_1.yticks"
    # With 22 requested intervals, the scale draws majors at 0.5 instead of 0.2.
    panel["patches"].extend(
        [
            dict(gid="axes_1", prop="ylim", value=[0, 4.4]),
            dict(gid=gid, prop="minor_step", value=0.124),
        ]
    )
    response = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert response.status_code == 409 and response.json["code"] == "origin_copy_minor_step"
    edits = response.json["params"]["patches"]
    assert edits == [dict(gid=gid, prop="minor_step", value=0.125)]
    panel["patches"].extend(edits)
    response = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert response.status_code == 201, response.json
    data = (root / "tavottofile/export" / response.json["file"]).read_bytes()
    cold = _page(client, data, "Wide copy.opju", "Graph3")
    assert cold["chart"]["model"]["axes"][1]["linear_ticks"]["y"]["minor_count"] == 3
    assert dict(gid=gid, prop="major_step", value=0.2) in cold["patches"]
    opened = _render(client, cold["chart"], cold["patches"], file=cold["id"])
    assert _values(_element(opened, gid))["minor_step"] == 0.125


@pytest.mark.parametrize("archived", [False, True], ids=["lost-binding", "older-asset"])
def test_shared_column_views_may_only_be_absent_on_an_older_asset(project, monkeypatch, archived):

    client, root = project
    raw = (FIXTURES / "XXXYPlots.opju").read_bytes()
    reader = originchart.import_view

    def older_reader(*args, **kwargs):
        result = reader(*args, **kwargs)
        assert result[1]["model"].pop("column_views")
        return result

    with monkeypatch.context() as previous:
        if archived:
            previous.setattr(originchart, "import_view", older_reader)
        panel = _page(client, raw, "Shared.opju", "Graph1")
    if not archived:
        assert panel["chart"]["model"].pop("column_views")
    panel["patches"].append(dict(gid="axes_0.lines_0", prop="color", value="#089d76"))
    response = client.post("/api/assets/origin-copy", json=_display(client, panel))
    (source,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert source.read_bytes() == raw
    if archived:
        assert response.status_code == 201, response.json
        saved = read_origin_copy(response.json)
        cold = _page(client, saved, "Reopened.opju", "Graph1")["chart"]["model"]
        assert cold["column_views"]
        assert cold["dataset"] == panel["chart"]["model"]["dataset"]
        assert cold["series"][0]["style"]["color"].lower() == "#089d76"
    else:
        assert response.status_code == 409, response.json
        assert response.json["code"] == "origin_copy_unavailable"
        assert "binding or dataset differs" in response.json["params"]["detail"]
        assert list(root.rglob("*.opju")) == [source]
