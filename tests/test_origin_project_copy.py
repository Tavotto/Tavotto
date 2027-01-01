"""All graph panels submitted for a native save must replay from the same final bytes."""

import copy
import struct
import xml.etree.ElementTree as ET
from hashlib import sha256
from pathlib import Path

import pytest

from support.origin_http import (
    noted_origin_copy,
    post_origin_binding,
    read_origin_copy,
    shared_tick_widths,
)
from tavotto.engine import opju, originaxisstyle, originchart, originpack, originspatialtitles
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

    def save():
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        return hot, client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )

    panel["patches"] += shared_tick_widths(save()[1], x=1.2, x_minor=1.2, y=2.4, y_minor=2.4)
    hot, saved = save()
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
    panel["patches"] += shared_tick_widths(save()[1], x=1.76, x_minor=1.76)
    panel = reopen()
    style = panel["chart"]["model"]["series"][0]["style"]
    assert (style["linewidth"], style["markersize"]) == (2.25104, 10.01264)
    legend = "axes_0.legend"
    assert dict(gid=legend, prop="fontsize", value=19.36) in panel["patches"]
    assert dict(gid=legend, prop="frameon", value=False) in panel["patches"]
    panel["patches"].extend(
        [
            dict(gid=gid, prop="mark_color", value="#A92345"),
            dict(gid=legend, prop="fontsize", value=17.15),
            dict(gid=legend, prop="frameon", value=True),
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


def test_projected_title_uses_second_ordinate_then_detaches_without_breaking_legend(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    panel = _page(client, raw, "Planes.opju", "Graph1")
    data = panel["chart"]["model"]["dataset"]
    # A current panel cannot impersonate an archived one by deleting the links.
    tampered = copy.deepcopy(panel)
    for title in tampered["chart"]["model"]["axes"][0]["spatial_titles"]:
        del title["worksheet_label"]
    rejected = client.post("/api/assets/origin-copy", json=_display(client, tampered))
    assert read_origin_copy(rejected.get_json()) == raw
    noted_origin_copy(rejected, ("axis", "spatial_titles", "unsupported"))
    assert not list((root / "tavottofile/export").glob("*.opju"))
    for name, manual, expected in (
        ("Load", None, "Load (N)"),
        ("Stress", "Force", "Force"),
        ("Return", None, "Force"),
    ):
        chart = panel["chart"]
        response = post_origin_binding(
            client,
            panel["id"],
            chart,  # After the title detaches the legend's comment cell remains linked.
            depth_headers={
                "Book1_C": {"label": name, "unit": "N"} if name != "Return" else {"comment": name}
            },
        )
        assert response.status_code == 200, response.get_json()
        panel["chart"] = response.get_json()
        if manual:
            panel["patches"].append(dict(gid="axes_0.texts_2", prop="text", value=manual))
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        assert _values(_element(hot, "axes_0.texts_2"))["text"] == expected
        assert _values(_element(hot, "axes_0.legend.texts_1"))["text"] == name
        receipt = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert receipt.status_code == 201, receipt.get_json()
        path = root / "tavottofile/export" / receipt.get_json()["file"]
        panel = _page(client, path.read_bytes(), path.name, "Graph1")
        assert panel["chart"]["model"]["dataset"] == data
        titles = panel["chart"]["model"]["axes"][0]["spatial_titles"]
        assert titles[2]["text"] == expected
        assert titles[1]["worksheet_label"]["column"] == "Book1_B"
        if name == "Load":
            assert titles[2]["worksheet_label"]["column"] == "Book1_C"
        else:
            assert "worksheet_label" not in titles[2]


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
        ("waterfallinset", "Graph2", "axes_0.xlabel"),
        ("HorBox", "Graph2", "axes_0.xlabel"),
        ("3DBar2Plane", "Graph1", "axes_0.texts_0"),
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
    assert all("worksheet_label" not in t for t in before.get("spatial_titles", ()))
    panel["patches"].append(dict(gid=gid, prop="color", value="#286899"))
    saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert saved.status_code == 201, saved.get_json()
    path = root / "tavottofile/export" / saved.get_json()["file"]
    fresh = _page(client, path.read_bytes(), path.name, page)
    assert fresh["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    axis = fresh["chart"]["model"]["axes"][0]
    link = (
        axis["spatial_titles"][0]["worksheet_label"]
        if "spatial_titles" in axis
        else axis["axis_label_links"]["x"]
    )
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

    # Two different values for one record: the second page's change is listed.
    saved = client.post(
        "/api/assets/origin-copy", json={"pages": [a, _grid_value(client, b, 1001)]}
    )
    entries = noted_origin_copy(saved, ("grid1", "cells", "shared_conflict"))["not_saved"]
    assert {e["page"] for e in entries if e["kind"] == "data"} == {"Graph2"}
    # A stale view the user did not edit only looks different: nothing went unwritten.
    saved = client.post("/api/assets/origin-copy", json={"pages": [a, _display(client, b)]})
    assert saved.status_code == 201, saved.get_json()
    assert "not_saved" not in saved.get_json(), saved.get_json()["not_saved"]
    Path(saved.get_json()["export_dir"], saved.get_json()["file"]).unlink()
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


def test_mixed_archive_or_stale_panel_never_publishes_a_partial_project(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    a, b = [_page(client, raw, "Two.opju", name) for name in ("Graph1", "Graph2")]
    a["patches"].append(dict(gid="axes_0.barseries_0", prop="facecolor", value="#39705A"))
    a = _display(client, a)
    b["chart_revision"] = "stale"
    for ref, code in [
        (dict(b["origin_source"], sha256="0" * 64), "origin_copy_unavailable"),
        (b["origin_source"], "origin_copy_page_failed"),
    ]:
        rejected = client.post(
            "/api/assets/origin-copy", json={"pages": [a, {**b, "origin_source": ref}]}
        )
        assert rejected.status_code == 409
        assert rejected.get_json()["code"] == code
    assert not list((root / "tavottofile/export").glob("*.opju"))


def test_archived_curtain_names_keep_view_and_worksheet_links_across_copies(project, monkeypatch):

    client, root = project
    raw = (FIXTURES / "3DXRD.opju").read_bytes()
    reader = originchart.import_selected_page
    with monkeypatch.context() as mp:
        mp.setattr(
            originchart,
            "import_selected_page",
            lambda *a, **kw: reader(*a, **{**kw, "native_band_end_labels": False}),
        )
        panel = _page(client, raw, "Curtain.opju", "Graph1")
    original = root / "tavottofile" / "chart_sources" / (panel["origin_source"]["sha256"] + ".opju")
    axis = panel["chart"]["model"]["axes"][0]
    assert "band_end_labels" not in axis
    panel["patches"].append(dict(gid="axes_0", prop="azim", value=65))
    proposal = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert proposal.status_code == 409 and proposal.json["code"] == "origin_copy_axis_layout", (
        proposal.json
    )
    addition = proposal.json["params"]["axes"]["axis"]
    assert set(addition) == {"band_end_labels"}
    axis.update(addition)
    for i, (name, color, size, weight) in enumerate(
        (("Run one", "#007295", 18, "bold"), ("Scan 01", "#AA3049", 13, "normal"))
    ):
        gid = f"axes_0.texts_{5 + i}"
        panel["patches"].extend(
            [
                dict(gid="axes_0.texts_2", prop="text", value=name),
                dict(gid="axes_0.texts_3", prop="visible", value=bool(i)),
                dict(gid="axes_0.texts_2", prop="bbox_visible", value=bool(i)),
                dict(gid=gid, prop="weight", value=weight),
                dict(gid=gid, prop="color", value=color),
                dict(gid=gid, prop="fontsize", value=size),
            ]
        )
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        saved = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert saved.status_code == 201, saved.json
        data = read_origin_copy(saved.json)
        panel = _page(client, data, f"Curtain{i}.opju", "Graph1")
        axis = panel["chart"]["model"]["axes"][0]
        assert axis["depth_projection"]["camera"]["view"]["azim"] == 65
        group = axis["band_end_labels"]
        assert (group["fontsize"], group["bold"], group["white_out"], group["color"]) == (
            size,
            not i,
            bool(i),
            color,
        )
        assert group["items"][0]["text"] == name
        assert group["items"][1] == dict(series_end="band2", text="C", visible=bool(i))
        assert group["items"][-1]["text"] == "U"
        records = opju.read_graphs(data)[2]
        assert opju.worksheet_labels(data, records["Book1_B"].labels)[1] == name
        assert opju.worksheet_labels(data, records["Book1_C"].labels)[1] == ""
        assert data.count(b"=j-1") == raw.count(b"=j-1") > 0
        assert (
            _render(client, panel["chart"], panel["patches"], file=panel["id"])["svg"] == hot["svg"]
        )
    assert original.read_bytes() == raw


def test_cropped_curtain_switches_survive_reopening_then_restoring_the_range(project):
    client, _ = project
    raw = (FIXTURES / "3DXRD.opju").read_bytes()
    panel = _page(client, raw, "Full.opju", "Graph1")
    limits = panel["chart"]["model"]["axes"][0]["xlim"]
    panel["patches"].append(dict(gid="axes_0.texts_3", prop="visible", value=False))
    for i, window in enumerate(([20, 60], limits)):
        panel["patches"].append(dict(gid="axes_0", prop="xlim", value=window))
        saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
        assert saved.status_code == 201, saved.json
        payload = read_origin_copy(saved.json)
        panel = _page(client, payload, f"Window{i}.opju", "Graph1")
        items = panel["chart"]["model"]["axes"][0]["band_end_labels"]["items"]
        assert [x["text"] for x in items if not x["visible"]] == ["C"]
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        assert (">B</text>" in hot["svg"]) == bool(i)
        assert ">C</text>" not in hot["svg"]


def test_archived_waterfall_restores_the_grid_then_saves_two_depth_pens(project, monkeypatch):

    client, root = project
    raw = (FIXTURES / "3DXRDBW.opju").read_bytes()
    reader = originchart.import_selected_page
    with monkeypatch.context() as mp:
        mp.setattr(
            originchart,
            "import_selected_page",
            lambda *a, **kw: reader(*a, **{**kw, "native_spatial_grid": False}),
        )
        panel = _page(client, raw, "Waterfall.opju", "Graph1")
    axis = panel["chart"]["model"]["axes"][0]
    original = root / "tavottofile" / "chart_sources" / (panel["origin_source"]["sha256"] + ".opju")
    dataset = panel["chart"]["model"]["dataset"]
    assert "spatial_major_grid" not in axis
    panel["patches"].append(dict(gid="axes_0", prop="azim", value=65))
    proposal = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert proposal.status_code == 409 and proposal.json["code"] == "origin_copy_axis_layout", (
        proposal.json
    )
    addition = proposal.json["params"]["axes"]["axis"]
    assert set(addition) == {"spatial_major_grid"}
    projection = addition["spatial_major_grid"]["projection"]
    assert projection["faces"] == ["floor"] and projection["depth"]
    assert projection["depth_color"] == "#C0C0C0"
    assert projection["dash_stroke"]["patterns"].keys() == {"--", ":", "-."}
    axis.update(addition)
    for i, color in enumerate((None, "#289546", "#000000")):
        # Resize the tick record before the depth-colour varint grows, then shrinks.
        panel["patches"].extend(
            [
                dict(gid="axes_0.zticks", prop="fontsize", value=6 if i == 1 else 20),
                dict(gid="axes_0", prop="grid_linewidth", value=1 + i),
            ]
        )
        if color:
            panel["patches"].append(dict(gid="axes_0", prop="grid_color", value=color))
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        saved = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert saved.status_code == 201, saved.json
        data = read_origin_copy(saved.json)
        panel = _page(client, data, f"Copy{i}.opju", "Graph1")
        grid = panel["chart"]["model"]["axes"][0]["spatial_major_grid"]
        assert grid["linewidth"] == 1 + i
        assert grid["color"] == (color or "#808080")
        assert grid["projection"]["depth_color"] == (color or "#C0C0C0")
        assert panel["chart"]["model"]["dataset"] == dataset
        assert data.count(b"=j-1") == raw.count(b"=j-1") > 0
        assert (
            _render(client, panel["chart"], panel["patches"], file=panel["id"])["svg"] == hot["svg"]
        )
    assert original.read_bytes() == raw


@pytest.mark.parametrize("major_only", [False, True])
def test_archived_bar_plane_previews_its_scale_edges_before_saving(
    project, monkeypatch, major_only
):

    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    reader = originchart.import_selected_page
    with monkeypatch.context() as mp:
        if major_only:
            previous = originspatialtitles.axis_settings
            mp.setattr(
                originspatialtitles,
                "axis_settings",
                lambda *a, **kw: previous(*a, **{**kw, "minor_ticks": None}),
            )
        else:
            mp.setattr(
                originchart,
                "import_selected_page",
                lambda *a, **kw: reader(*a, **{**kw, "native_spatial_ticks": False}),
            )
        panel = _page(client, raw, "Old.opju", "Graph1")
    axis = panel["chart"]["model"]["axes"][0]
    assert ("axis_edges" in axis["depth_projection"]["camera"]) is major_only
    edits = [
        dict(gid="axes_0.barseries_0", prop="facecolor", value="#39705A"),
        dict(gid="axes_0.texts_0", prop="text", value="Sample X"),
    ]
    panel["patches"].extend(edits)
    r = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "origin_copy_axis_layout"
    assert not list((root / "tavottofile/export").glob("*.opju"))
    delta = r.get_json()["params"]["floor_layout"]
    extra = delta["axes"][axis["id"]].copy()
    camera = extra.pop("camera")
    assert set(camera) == ({"spatial_ticks"} if major_only else {"axis_edges", "spatial_ticks"})
    assert camera["spatial_ticks"]["minor"]["depth_count"] == 1
    axis["depth_projection"]["camera"].update(camera)
    axis.update(extra)
    panel["patches"].extend(delta["patches"])
    saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert saved.status_code == 201, saved.get_json()
    path = root / "tavottofile/export" / saved.get_json()["file"]
    reopened = _page(client, path.read_bytes(), path.name, "Graph1")
    model = reopened["chart"]["model"]
    assert model["axes"][0]["depth_projection"] == axis["depth_projection"]
    assert model["axes"][0]["spatial_titles"][0] == {
        **{k: v for k, v in axis["spatial_titles"][0].items() if k != "worksheet_label"},
        "text": "Sample X",
    }
    assert model["series"][0]["style"]["facecolor"] == "#39705A"
    assert model["dataset"] == panel["chart"]["model"]["dataset"]


def test_archived_depth_font_is_preserved_when_the_ordinate_changes(project, monkeypatch):

    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    reader = originchart.import_selected_page
    depth = "axes_0.zticks"

    def archived(*args, **kwargs):
        # The embedded source and live panel both predate the depth TickSet.
        source, chart, patches, omissions = reader(*args, **kwargs)
        return source, chart, [p for p in patches if p["gid"] != depth], omissions

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", archived)
        panel = _page(client, raw, "Old.opju", "Graph1")
    assert all(p["gid"] != depth for p in panel["patches"])
    panel["patches"].append(dict(gid="axes_0.yticks", prop="fontsize", value=22))
    result = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert result.status_code == 409
    assert result.json["code"] == "origin_copy_axis_font"
    assert result.json["params"]["patches"] == [dict(gid=depth, prop="fontsize", value=22)]
    assert not list((root / "tavottofile/export").glob("*.opju"))
    panel["patches"].extend(result.json["params"]["patches"])
    panel["patches"].extend(
        [
            dict(gid="axes_0", prop="azim", value=40),
            dict(gid="axes_0", prop="grid_visible", value=False),
            dict(gid="axes_0.texts_0", prop="text", value="Edited X"),
            dict(gid="axes_0.yticks", prop="fontsize", value=14),
        ]
    )
    saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert saved.status_code == 201, saved.json
    path = root / "tavottofile/export" / saved.json["file"]
    cold = _page(client, path.read_bytes(), path.name, "Graph1")
    for dim, size in zip("xyz", (18, 14, 22), strict=True):
        assert dict(gid=f"axes_0.{dim}ticks", prop="fontsize", value=size) in cold["patches"]
    axis = cold["chart"]["model"]["axes"][0]
    assert axis["spatial_titles"][0]["text"] == "Edited X"
    assert axis["spatial_major_grid"]["visible"] is False
    assert axis["depth_projection"]["camera"]["view"]["azim"] == 40
    sibling = _page(client, path.read_bytes(), "Sibling.opju", "Graph2")
    assert dict(gid=depth, prop="fontsize", value=18) in sibling["patches"]
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_reenable_subdivisions_after_reopening_a_native_project(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    gid = "axes_0.xticks"
    page = _page(client, raw, "Original.opju", "Graph1")
    for name, props in (
        ("Hidden", {"minor_visible": False}),
        ("Shown", {"minor_visible": True}),
        (
            "Restored",
            {"major_step": 2.5, "minor_mode": "step", "minor_step": 0.625, "minor_visible": True},
        ),
    ):
        page["patches"].extend(dict(gid=gid, prop=k, value=v) for k, v in props.items())
        response = client.post("/api/assets/origin-copy", json=_display(client, page))
        assert response.status_code == 201, response.get_json()
        saved = (root / "tavottofile/export" / response.get_json()["file"]).read_bytes()
        page = _page(client, saved, name + ".opju", "Graph1")
        actual = {p["prop"]: p["value"] for p in page["patches"] if p["gid"] == gid}
        assert actual.items() >= props.items()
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


def test_depth_intervals_preview_before_save_and_preserve_the_sibling_page(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    panel = _page(client, raw, "Spatial.opju", "Graph1")
    gid = "axes_0.zticks"
    # Archived panels have the physical interval in the projection, without these overrides.
    panel["patches"] = [
        p
        for p in panel["patches"]
        if p["gid"] != gid
        or p["prop"]
        not in {"major_mode", "major_step", "minor_mode", "minor_step", "minor_visible"}
    ]
    panel["patches"].append(dict(gid=gid, prop="major_step", value=0.25))
    response = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert response.status_code == 409 and response.json["code"] == "origin_copy_minor_step", (
        response.json
    )
    preview = [dict(gid=gid, prop="minor_step", value=0.25 / 3)]
    assert response.json["params"]["patches"] == preview
    assert not list((root / "tavottofile/export").glob("*.opju"))
    for name, edits, count in [
        ("Adjusted", preview, 2),
        ("Hidden", [dict(gid=gid, prop="minor_visible", value=False)], 0),
        ("Shown", [dict(gid=gid, prop="minor_visible", value=True)], 1),
    ]:
        panel["patches"].extend(edits)
        reply = client.post("/api/assets/origin-copy", json=_display(client, panel))
        assert reply.status_code == 201, reply.json
        saved = (root / "tavottofile/export" / reply.json["file"]).read_bytes()
        panel = _page(client, saved, name + ".opju", "Graph1")
        scale = panel["chart"]["model"]["axes"][0]["depth_projection"]
        assert (
            scale["step"] == 0.25
            and scale["camera"]["spatial_ticks"]["minor"]["depth_count"] == count
        )
    sibling = _page(client, saved, "Sibling.opju", "Graph2")
    scale = sibling["chart"]["model"]["axes"][0]["depth_projection"]
    assert scale["step"] == 0.2 and scale["camera"]["spatial_ticks"]["minor"]["depth_count"] == 1
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


@pytest.mark.usefixtures("point_density_reader")
def test_cyclic_tick_pens_follow_each_edge_until_explicitly_coloured(project):
    client, _ = project
    raw = (FIXTURES / "TerDensity.opju").read_bytes()
    page = _page(client, raw, "Cyclic.opju", "Graph1")
    edges = ["axes_0.lines_" + str(i) for i in range(3)]
    ticks = ["axes_0." + d + "ticks" for d in "xyz"]
    arrows = page["chart"]["model"]["axes"][0]["direction_arrows"]
    assert [a.get("tick_axis") for a in arrows] == ["x", "y", "z", None, None, None]

    def save(patches, inks, labels):
        page["patches"].extend(patches)
        hot = _render(client, page["chart"], page["patches"], file=page["id"])
        reply = client.post(
            "/api/assets/origin-copy", json={**page, "chart_revision": hot["chart_revision"]}
        )
        assert reply.status_code == 201, reply.json
        path = Path(reply.json["export_dir"]) / reply.json["file"]
        cold = _page(client, path.read_bytes(), path.name, "Graph1")
        opened = _render(client, cold["chart"], cold["patches"], file=cold["id"])
        assert hot["svg"] == opened["svg"]
        for result in (hot, opened):
            for index, gid in enumerate(ticks):
                fields = _values(_element(result, gid))
                assert fields["color"].lower() == labels[index]
                assert (
                    fields["mark_color"].lower()
                    == fields["minor_mark_color"].lower()
                    == inks[index]
                )
                assert fields["width"] == fields["minor_width"] == index + 1
        return cold

    # Assigning the current colour explicitly to Y must still break that label link.
    black = "#000000"
    inks = ["#b33f65", "#008a73", "#1641d8"]
    changes = [dict(gid=ticks[1], prop="color", value=black)]
    for i, edge in enumerate(edges):
        changes.extend(
            [
                dict(gid=edge, prop="color", value=inks[i]),
                dict(gid=edge, prop="linewidth", value=i + 1),
            ]
        )
    page = save(changes, inks, [inks[0], black, inks[2]])
    inks.reverse()
    page = save(
        [dict(gid=gid, prop="color", value=ink) for gid, ink in zip(edges, inks, strict=True)],
        inks,
        [inks[0], black, inks[2]],
    )
    explicit = [p["gid"] for p in page["patches"] if p["prop"] == "color" and p["gid"] in ticks]
    assert explicit == [ticks[1]]


@pytest.mark.usefixtures("point_density_reader")
def test_archived_cyclic_directions_keep_their_geometry_and_labels(project, monkeypatch):

    client, _ = project
    raw = (FIXTURES / "TerDensity.opju").read_bytes()
    reader = originchart.import_selected_page

    def previous(*args, **kwargs):
        source, chart, edits, diagnostics = reader(*args, **kwargs)
        for a in chart["model"]["axes"][0]["direction_arrows"]:
            if dim := a.pop("tick_axis", None):
                edits.append(dict(gid=f"axes_0.{dim}ticks", prop="color", value=a["pen"]["color"]))
        return source, chart, edits, diagnostics

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", previous)
        page = _page(client, raw, "Archived.opju", "Graph1")
    page["patches"].append(dict(gid="axes_0.lines_4", prop="color", value="#175b87"))
    reply = client.post("/api/assets/origin-copy", json=_display(client, page))
    assert reply.status_code == 201, reply.json
    path = Path(reply.json["export_dir"]) / reply.json["file"]
    saved = _page(client, path.read_bytes(), path.name, "Graph1")
    # An unrelated edit in an archived panel must not detach the label colours.
    assert not any(p["prop"] == "color" and p["gid"].endswith("ticks") for p in saved["patches"])
    page["chart"]["model"]["axes"][0]["direction_arrows"][0]["end"][0] = 0.75
    refused = client.post("/api/assets/origin-copy", json=_display(client, page))
    # Only the moved arrow is left out: the line colour set beside it is still written.
    written = _page(client, read_origin_copy(refused.json), "Beside.opju", "Graph1")
    shown = _render(client, written["chart"], written["patches"], file=written["id"])
    assert _values(_element(shown, "axes_0.lines_4"))["color"] == "#175b87"
    receipt = noted_origin_copy(refused, ("axis", "direction_arrows", "unsupported"))
    assert not any(e["gid"] == "axes_0.lines_4" for e in receipt["not_saved"])


def test_archived_pair_restores_both_depth_counts_before_native_save(project, monkeypatch):

    client, _ = project
    source = _page(client, (FIXTURES / "2ZsXYZBars.opju").read_bytes(), "Z.opju", "Graph1")
    source["patches"].append(dict(gid="axes_0.z2ticks", prop="minor_step", value=500))
    result = client.post("/api/assets/origin-copy", json=_display(client, source))
    assert result.status_code == 201, result.json
    raw = read_origin_copy(result.json)
    # Earlier imports omitted both sets of minor ticks if the counts differed.
    previous = originspatialtitles.axis_settings
    with monkeypatch.context() as mp:
        mp.setattr(
            originspatialtitles,
            "axis_settings",
            lambda *a, **kw: previous(*a, **{**kw, "minor_ticks": None}),
        )
        panel = _page(client, raw, "Archived.opju", "Graph1")
    axis = panel["chart"]["model"]["axes"][0]
    projection = axis["depth_projection"]
    assert "minor" not in projection["camera"]["spatial_ticks"]
    panel["patches"].append(dict(gid="axes_0.zticks", prop="weight", value="bold"))
    reply = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert reply.status_code == 409 and reply.json["code"] == "origin_copy_axis_layout", reply.json
    delta = reply.json["params"]["floor_layout"]
    assert not delta["patches"], delta["patches"]
    extra = delta["axes"][axis["id"]].copy()
    projection["camera"].update(extra.pop("camera"))
    projection["secondary_z"]["minor_count"] = extra.pop("secondary_minor_count")
    axis.update(extra)
    panel["patches"].extend(delta["patches"])
    preview = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    assert _values(_element(preview, "axes_0.zticks"))["minor_step"] == 10
    assert _values(_element(preview, "axes_0.z2ticks"))["minor_step"] == 500
    saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert saved.status_code == 201, saved.json


def test_paired_depth_roundtrips_independent_subdivisions_and_one_shared_pen(project):
    client, root = project
    raw = (FIXTURES / "2ZsXYZBars.opju").read_bytes()
    panel = _page(client, raw, "Paired.opju", "Graph1")
    z, far = "axes_0.zticks", "axes_0.z2ticks"
    # The original pair had equal counts, so old panels have neither new locator group.
    panel["patches"] = [
        p
        for p in panel["patches"]
        if p["gid"] not in (z, far)
        or p["prop"]
        not in ("major_mode", "major_step", "minor_mode", "minor_step", "minor_visible")
    ]

    def edit(gid, **values):
        panel["patches"].extend(dict(gid=gid, prop=k, value=v) for k, v in values.items())

    def save():
        hot = _render(client, panel["chart"], panel["patches"], file=panel["id"])
        result = client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": hot["chart_revision"]}
        )
        assert result.status_code == 201, result.json
        path = Path(result.json["export_dir"]) / result.json["file"]
        reopened = _page(client, path.read_bytes(), path.name, "Graph1")
        cold = _render(client, reopened["chart"], reopened["patches"], file=reopened["id"])
        assert cold["svg"] == hot["svg"]
        assert reopened["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
        return reopened, _values(_element(cold, z)), _values(_element(cold, far))

    edit(z, major_step=25, minor_step=5, format="%.1f", minor_mark_color="#008A73")
    edit(far, major_step=3000, minor_step=970)
    result = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert result.status_code == 409 and result.json["code"] == "origin_copy_minor_step", (
        result.json
    )
    preview = [dict(gid=far, prop="minor_step", value=1000)]
    assert result.json["params"]["patches"] == preview
    assert not list((root / "tavottofile/export").glob("*.opju"))
    panel["patches"].extend(preview)
    panel, main, other = save()
    assert (main["major_step"], main["minor_step"], main["format"]) == (25, 5, "%.1f")
    assert (other["major_step"], other["minor_step"]) == (3000, 1000)
    assert set(other) == {"major_mode", "major_step", "minor_visible", "minor_mode", "minor_step"}

    edit(z, minor_visible=False)
    panel, main, other = save()
    assert not main["minor_visible"] and other["minor_step"] == 1000
    edit(far, minor_visible=False)
    panel, main, other = save()
    assert not main["minor_visible"] and not other["minor_visible"]
    edit(far, minor_visible=True)
    panel, main, other = save()
    assert not main["minor_visible"] and other["minor_step"] == 1500
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_native_precision_preview_does_not_target_a_replaced_panel(project, monkeypatch):
    client, root = project
    panel = _page(client, (FIXTURES / "3DBar2Plane.opju").read_bytes(), "Spatial.opju", "Graph1")
    panel["patches"].append(dict(gid="axes_0.zticks", prop="length", value=12.76))
    displayed = _display(client, panel)
    path = root / panel["id"]
    read = originchart.import_view

    def replace_after_read(*args, **kwargs):
        result = read(*args, **kwargs)
        path.write_bytes(b"other panel")
        return result

    monkeypatch.setattr(originchart, "import_view", replace_after_read)
    result = client.post("/api/assets/origin-copy", json=displayed)
    assert result.status_code == 409 and result.json["code"] == "origin_copy_unavailable"
    assert result.json["params"]["detail"] == "chart source changed"
    assert path.read_bytes() == b"other panel"
    assert not list((root / "tavottofile/export").glob("*.opju"))


def test_depth_tick_length_previews_native_precision_before_writing_any_page(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    panel = _page(client, raw, "Spatial.opju", "Graph1")
    depth = "axes_0.zticks"
    panel["patches"].extend(
        [
            dict(gid=depth, prop="color", value="#087745"),
            dict(gid=depth, prop="minor_length", value=0),
            dict(gid=depth, prop="length", value=12.76),
        ]
    )
    result = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert result.status_code == 409
    assert result.json["code"] == "origin_copy_scale_tick_length"
    preview = [dict(gid=depth, prop="length", value=12.8)]
    assert result.json["params"]["patches"] == preview
    assert not list((root / "tavottofile/export").glob("*.opju"))
    panel["patches"].extend(preview)
    saved = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert saved.status_code == 201, saved.json
    path = root / "tavottofile/export" / saved.json["file"]
    for graph, lengths, ink in (("Graph1", (12.8, 0), "#087745"), ("Graph2", (8, 4), "#000000")):
        cold = _page(client, path.read_bytes(), path.name, graph)
        state = {(p["gid"], p["prop"]): p["value"] for p in cold["patches"]}
        assert (state[depth, "length"], state[depth, "minor_length"]) == lengths
        assert state.get((depth, "color"), state[depth, "axline_color"]) == ink
        if graph == "Graph2":
            assert (depth, "color") not in state
        assert state["axes_0.yticks", "length"] == 8
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_changed_depth_direction_previews_both_arm_steps_before_native_copy(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    gid = "axes_0.zticks"
    panel = _page(client, raw, "Directed.opju", "Graph1")
    # These values are already on the native grid for a single arm.
    panel["patches"].extend(
        [
            dict(gid=gid, prop="length", value=12.7),
            dict(gid=gid, prop="minor_length", value=7.3),
        ]
    )
    for direction in ("out", "inout", "out"):
        panel["patches"].append(dict(gid=gid, prop="direction", value=direction))
        result = client.post("/api/assets/origin-copy", json=_display(client, panel))
        if direction == "inout":
            assert (
                result.status_code == 409 and result.json["code"] == "origin_copy_scale_tick_length"
            )
            patches = result.json["params"]["patches"]
            assert {(p["gid"], p["prop"]): p["value"] for p in patches} == {
                (gid, "length"): 12.8,
                (gid, "minor_length"): 7.4,
            }
            assert len(list((root / "tavottofile/export").glob("*.opju"))) == 1
            panel["patches"].extend(patches)
            result = client.post("/api/assets/origin-copy", json=_display(client, panel))
        assert result.status_code == 201, result.json
        path = root / "tavottofile/export" / result.json["file"]
        panel = _page(client, path.read_bytes(), path.name, "Graph1")
        state = _values(
            _element(_render(client, panel["chart"], panel["patches"], file=panel["id"]), gid)
        )
        assert state["direction"] == direction
    assert (state["length"], state["minor_length"]) == (12.8, 7.4)
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_archived_floor_preserves_unpainted_tick_pens(project, monkeypatch):

    client, _ = project
    raw = (FIXTURES / "3DConLine.opju").read_bytes()
    reader = originchart.import_selected_page

    def archived(*args, **kwargs):
        source, chart, patches, omissions = reader(*args, **kwargs)
        return (
            source,
            chart,
            [
                p
                for p in patches
                if not (
                    p["gid"].endswith("ticks") and p["prop"] in ("length", "color", "minor_length")
                )
            ],
            omissions,
        )

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", archived)
        panel = _page(client, raw, "Floor.opju", "Graph2")
    ink = dict(gid="axes_0.xticks", prop="color", value="#1641D8")
    panel["patches"].append(ink)
    shown = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    assert {el["gid"] for el in shown["manifest"]["elements"] if el["role"] == "ticks"} == {
        "axes_0.xticks",
        "axes_0.zticks",
    }
    response = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": shown["chart_revision"]}
    )
    assert response.status_code == 201, response.json
    saved = Path(response.json["export_dir"]) / response.json["file"]
    cold = _page(client, saved.read_bytes(), saved.name, "Graph2")
    assert ink in cold["patches"]
    assert dict(gid="axes_0.yticks", prop="axline_color", value="#000000") in cold["patches"]


def test_projected_pens_keep_explicit_and_inherited_styles_separate_on_reopen(project):
    client, root = project
    raw = (FIXTURES / "3DBar2Plane.opju").read_bytes()
    panel = _page(client, raw, "Pens.opju", "Graph1")
    gid = "axes_0.zticks"

    def edit(**props):
        panel["patches"].extend(dict(gid=gid, prop=k, value=v) for k, v in props.items())

    def save():
        result = client.post("/api/assets/origin-copy", json=_display(client, panel))
        assert result.status_code == 201, result.json
        path = Path(result.json["export_dir"]) / result.json["file"]
        return _page(client, path.read_bytes(), path.name, "Graph1")

    # Explicitly choose the currently inherited colour and width. A later
    # axis edit must affect the numerals and minor ticks but not the majors.
    edit(mark_color="#000000", width=1.5, axline_width=1.2512, minor_width=2.4531)
    result = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert result.status_code == 409
    assert result.json["code"] == "origin_copy_scale_tick_width"
    preview = result.json["params"]["patches"]
    assert {p["prop"]: p["value"] for p in preview if p["gid"] == gid} == {
        "axline_width": 1.252,
        "minor_width": 2.454,
    }
    assert not list((root / "tavottofile/export").glob("*.opju"))
    panel["patches"].extend(preview)
    panel = save()
    # Both widths display as 1.25 pt, but the native values differ by 1/500 pt.
    assert dict(gid=gid, prop="axline_width", value=1.252) in panel["patches"]
    edit(axline_color="#D42330", axline_width=1.254)
    panel = save()
    explicit = {p["prop"]: p["value"] for p in panel["patches"] if p["gid"] == gid}
    assert explicit["mark_color"] == "#000000"
    assert explicit["width"] == 1.5
    assert explicit["axline_width"] == 1.254
    assert explicit["minor_width"] == 2.454
    assert "color" not in explicit and "minor_mark_color" not in explicit
    shown = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    depth = next(e for e in shown["manifest"]["elements"] if e["gid"] == gid)
    actual = {f["prop"]: f["value"] for f in depth["editable"]}
    assert actual["color"] == actual["minor_mark_color"] == actual["axline_color"] == "#d42330"
    assert actual["mark_color"] == "#000000"
    assert actual["width"] == 1.5 and actual["axline_width"] == 1.25
    # The inspector reports page points to two decimals. The actual minor
    # ticks, like the stored edit above, retain the full native pen width.
    assert actual["minor_width"] == 2.45
    widths = []
    for path in ET.fromstring(shown["svg"]).iter("{http://www.w3.org/2000/svg}path"):
        style = dict(
            pair.strip().split(": ", 1) for pair in path.get("style", "").split(";") if ": " in pair
        )
        if style.get("stroke") == "#d42330":
            widths.append(style.get("stroke-width"))
    assert widths.count("1.254") == 1 and widths.count("2.454") == 5
    panel["patches"] = [
        p
        for p in panel["patches"]
        if p["gid"] != gid or p["prop"] not in ("mark_color", "minor_width")
    ]
    panel = save()
    assert not any(
        p["gid"] == gid and p["prop"] in ("mark_color", "minor_width") for p in panel["patches"]
    )
    edit(axline_color="#1641D8", axline_width=2)
    reset = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    depth = next(e for e in reset["manifest"]["elements"] if e["gid"] == gid)
    actual = {f["prop"]: f["value"] for f in depth["editable"]}
    assert actual["minor_width"] == 2 and actual["width"] == 1.5
    assert actual["mark_color"] == actual["color"] == "#1641d8"
    (archive,) = root.rglob(sha256(raw).hexdigest() + ".opju")
    assert archive.read_bytes() == raw


def test_connected_column_legend_recovers_native_keys_and_keeps_a_caption_edit(
    project, monkeypatch
):
    from dataclasses import replace

    client, root = project
    raw = (FIXTURES / "3DConLine.opju").read_bytes()
    gid = "axes_0.legend"
    reader = originchart.import_selected_page

    def cached(*args, **kwargs):
        source, chart, patches, omissions = reader(*args, **kwargs)
        box = kwargs["layout"]["legend"]
        kwargs["layout"]["legend"] = replace(
            box, anchor_corner=None, font_relative_keys=False, bottom_left_drag=False
        )
        legend = chart["binding"]["legend"][0]
        for key in ("frame_outset", "anchor", "row_padding", "handle_height"):
            del legend[key]
        legend["rect"] = list(box.previous_rect)
        patches = [p for p in patches if not p["gid"].startswith(gid)]
        patches.extend(
            dict(gid=gid, prop=k, value=v)
            for k, v in dict(
                frameon=True,
                fontsize=17,
                borderpad=0,
                labelspacing=0,
                handletextpad=0,
                loc_frac=[box.left / box.page_width, box.bottom / box.page_height],
            ).items()
        )
        return source, chart, patches, omissions

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", cached)
        panel = _page(client, raw, "Connected.opju", "Graph2")
    name = dict(gid=gid + ".texts_1", prop="text", value="Control")
    panel["patches"].append(name)
    preview = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_legend_layout", (
        preview.json
    )
    assert not list((root / "tavottofile/export").glob("*.opju"))
    params = preview.json["params"]
    panel["chart"]["binding"]["legend"][0].update(params["sample_layouts"]["main"])
    panel["patches"].extend(params["patches"])
    panel["patches"].extend(
        [
            dict(gid=gid, prop="fontsize", value=20.5),
            dict(gid=gid, prop="frameon", value=True),
            dict(gid=gid, prop="facecolor", value="none"),
            dict(gid=gid, prop="edgecolor", value="#176073"),
            dict(gid=gid, prop="frame_linewidth", value=1),
        ]
    )
    result = client.post("/api/assets/origin-copy", json=_display(client, panel))
    assert result.status_code == 201, result.json
    saved = root / "tavottofile/export" / result.json["file"]
    cold = _page(client, saved.read_bytes(), saved.name, "Graph2")
    legend = cold["chart"]["binding"]["legend"][0]
    assert [(e["label"], e["series"]) for e in legend["entries"]] == [
        ("B", "plot1"),
        ("Control", "plot2"),
        ("D", "plot3"),
    ]
    settings = {p["prop"]: p["value"] for p in cold["patches"] if p["gid"] == gid}
    assert (
        settings.items()
        >= dict(fontsize=20.5, edgecolor="#176073", frame_linewidth=1, facecolor="none").items()
    )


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
        noted_origin_copy(response, ("axes_0.lines_0", "color", "unsupported"))
        assert list(root.rglob("*.opju")) == [source]


@pytest.mark.parametrize("scale", [(1, 1), (0.8, 0.8), (0.9, 0.7)])
def test_moved_ternary_layer_takes_its_frame_lines_with_it(project, scale):
    client, _ = project
    raw = (FIXTURES / "Ternary0at1node.opju").read_bytes()
    panel = _page(client, raw, "Ternary.opju", "Graph1")

    def frame(result):
        root = ET.fromstring(result["svg"])
        (group,) = (g for g in root.iter() if g.get("id", "").endswith("ternary_guides"))
        return [[float(line.get(key)) for key in ("x1", "y1", "x2", "y2")] for line in group]

    before = _render(client, panel["chart"], panel["patches"], file=panel["id"])
    x, y, w, h = _values(_element(before, "axes_0"))["position"]
    moved = [x + 0.03, y + 0.02, w * scale[0], h * scale[1]]
    patches = [p for p in panel["patches"] if p["prop"] != "position"]
    patches.append(dict(gid="axes_0", prop="position", value=moved))
    for _ in range(2):
        page = _display(client, {**panel, "patches": patches})
        saved = client.post("/api/assets/origin-copy", json=page)
        if saved.status_code == 201:
            break
        # Origin stores the layer rectangle in page units.
        (rounded,) = saved.json["params"]["patches"]
        patches = [*patches[:-1], rounded]
    assert saved.status_code == 201, saved.json
    shown = _render(client, panel["chart"], patches, file=panel["id"])
    reopened = _page(client, read_origin_copy(saved.json), "Reopened.opju", "Graph1")
    native = _render(client, reopened["chart"], reopened["patches"], file=reopened["id"])
    assert frame(shown) != frame(before)
    for actual, expected in zip(frame(shown), frame(native), strict=True):
        assert actual == pytest.approx(expected, abs=1e-6)
