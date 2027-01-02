"""Origin HTTP tests for linked axes, secondary rulers and transformed labels."""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    import_origin_page,
    noted_origin_copy,
    post_origin_copy,
    read_origin_copy,
)
from tavotto import app as m
from tavotto.engine import (
    chartregions,
    opju,
    originaxisstyle,
    originchart,
    originsave,
    originwrite,
    paletteplan,
)
from test_chart_native_api import (
    NS,
    _element,
    _png,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def test_two_ordinates_share_only_their_linked_worksheet_abscissa(project):
    from tavotto.engine import originpack

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackColLine.opju").read_bytes()
    (_, _, starts, stop), *_ = originchart.select_page(raw, None)

    def curves(shared):
        # Keep the linked layer and its original tick records. The two X columns
        # both contain [1, 2, 3], so equality of the samples cannot establish a link.
        changes = {}
        for lo, hi in zip(starts, [starts[1], stop], strict=True):
            for record, at, _ in opju.plot_headers(raw, lo, hi):
                fields = {6: 0, 17: 1, 76: 200}  # independent straight lines
                if shared:
                    fields[35] = 1
                originpack.replace_header_fields(
                    raw,
                    changes,
                    opju.record_frame(raw, at),
                    [(k, record[k : k + 1], bytes([v])) for k, v in fields.items()],
                )
        return originpack.assemble(raw, changes)

    with pytest.raises(opju.OriginFormatError, match="Linked graph layers"):
        originchart.import_page(curves(False), m._chart_engine_identity())
    linked = curves(True)
    file, panel = import_origin_page(client, "two-y.opju", linked)
    chart = panel["chart"]
    model = chart["model"]
    a, b = model["axes"]
    assert model["shared_x_ranges"] == [[a["id"], b["id"]]]
    assert b["y_axis_side"] == "right" and b["ylabel"] == "line"
    edits = [
        *panel["overrides"],
        dict(gid="axes_0", prop="xlim", value=[0, 5]),
        dict(gid="axes_1", prop="xlim", value=[0, 4]),
        dict(gid="axes_1", prop="ylim", value=[0, 3]),
        dict(gid="axes_1.lines_0", prop="color", value="#8833AA"),
        dict(gid="axes_0.xticks", prop="visible", value=False),
    ]
    hot = _render(client, chart, edits, file=file)
    assert [_values(_element(hot, gid))["xlim"] for gid in ("axes_0", "axes_1")] == [[0, 4]] * 2
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    fresh, page = import_origin_page(client, "saved.opju", read_origin_copy(reply.json))
    cold = page["chart"]["model"]
    left, right = cold["axes"]
    assert left["xlim"] == right["xlim"] == [0, 4]
    assert left["ylim"] == a["ylim"] and right["ylim"] == [0, 3]
    assert cold["dataset"] == model["dataset"]
    assert _render(client, page["chart"], page["overrides"], file=fresh)["svg"] == hot["svg"]

    # A dormant X break touches both original limits. Expanding the range
    # puts it inside the axes, where Viewer compresses just this layer.
    (_, _, (lo, hi), _), *_ = originchart.select_page(linked, None)
    at = opju.axis_format_frames(linked, lo, hi)[0][0] - 6
    row = struct.pack("<2xB8x4d2x", 0x12, *a["xlim"], 1, 50)
    packet = bytes([len(row)]) + row
    dormant = linked[:at] + b"\x80" + bytes([len(packet)]) + packet + linked[at:]
    file, panel = import_origin_page(client, "dormant.opju", dormant)
    hot = _render(client, panel["chart"], edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    noted_origin_copy(reply, ("axes_0", "xlim", "unsupported"), ("axes_1", "xlim", "unsupported"))


@pytest.mark.parametrize("line_first", [False, True])
def test_separate_outline_preserves_the_solid_fill_in_either_edit_order(project, line_first):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/YSharedDoubleX.opju").read_bytes()
    asset, panel = import_origin_page(client, "double-x.opju", raw)
    gid = "axes_0.lines_0"
    changes = [
        dict(gid=gid, prop="markeredgecolor", value="#F130BB"),
        dict(gid=gid, prop="color", value="#991155"),
    ]
    if line_first:
        changes.reverse()
    edits = [*panel["overrides"], *changes]
    hot = _render(client, panel["chart"], edits, file=asset)
    response = post_origin_copy(
        client, asset, panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert response.status_code == 201, response.get_json()
    saved = read_origin_copy(response.get_json())
    (_, _, (layer,), end), *_ = originchart.select_page(saved, None)
    (marker, *_), *_ = opju.plot_headers(saved, layer, end)
    # The native automatic fill switches to white when the outline is activated.
    assert marker[24] == 1
    assert opju.color(marker, 302) == "#991155"
    assert opju.color(marker, 306) == "#F130BB"
    copy, restored = import_origin_page(client, "after.opju", saved)
    cold = _render(client, restored["chart"], restored["overrides"], file=copy)
    assert hot["svg"] == cold["svg"]


def test_origin_dual_x_edges_keep_independent_labels_on_a_shared_scale(project):

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/YSharedDoubleX.opju").read_bytes()

    def upload(raw):
        response = client.post("/api/assets/import?name=double-x.opju", data=raw)
        assert response.status_code == 201, response.get_json()
        return response.get_json()

    def inspect(view, positions, upper_format, lower_format, title):
        svg = ET.fromstring(view["svg"])
        text = [(float(el.get("x")), float(el.get("y")), el.text) for el in svg.iter(NS + "text")]
        # The original Viewer EMF has separate text runs above and below the layer.
        top = [(x, label) for x, y, label in text if 40 < y < 65]
        bottom = [(x, label) for x, y, label in text if 505 < y < 530]
        assert [label for _, label in top] == [upper_format % i for i in positions]
        assert [label for _, label in bottom] == [lower_format % i for i in positions]
        assert [x for x, _ in top] == pytest.approx([x for x, _ in bottom], abs=1e-5)
        assert [label for _, y, label in text if y < 32] == [title]
        return svg.find(".//*[@id='axes_0.lines_0']")

    def b_values(raw):
        record = originchart.select_page(raw, None)[2]["Book1_B"]
        return opju._column(raw, record, opju.MAX_JSON_NODES)

    a = upload(source)
    p = a["imported_chart"]
    original = _render(client, p["chart"], p["overrides"], file=a["id"])
    trace = inspect(original, range(0, 11, 2), "%.1f", "%d", "X2")
    # Eight marker centres measured in the Origin Viewer EMF+ (1/600 inch units).
    native = [
        (1694, 1875),
        (2239, 929),
        (2854, 1363),
        (3246, 2709),
        (3504, 3798),
        (4136, 3798),
        (4911, 2324),
        (5140, 978),
    ]
    markers = list(trace.iter(NS + "use"))
    assert len(markers) == len(native)
    for el, (x, y) in zip(markers, native, strict=True):
        assert (float(el.get("x")), float(el.get("y"))) == pytest.approx(
            (x * 0.12, y * 0.12), abs=0.061
        )
    for edits, positions, upper, lower, title in (
        (
            [
                ("axes_1.xticks", "format", "%.2f"),
                ("axes_1.xticks", "fontsize", 24),
                ("axes_1.xticks", "weight", "bold"),
                ("axes_0.xticks", "style", "italic"),
                ("axes_0", "xlim", [0, 8]),
                ("axes_0.xticks", "major_step", 1),
                ("axes_0.xticks", "minor_step", 0.5),
                ("axes_0.lines_0", "color", "#991155"),
            ],
            range(9),
            "%.2f",
            "%d",
            "X2",
        ),
        (
            [
                ("axes_0.xticks", "format", "%.3f"),
                ("axes_0.lines_0", "markerfacecolor", "#19a855"),
                ("fig.texts_0", "text", "Second X"),
            ],
            range(9),
            "%.2f",
            "%.3f",
            "Second X",
        ),
    ):
        patches = [*p["overrides"], *(dict(gid=g, prop=k, value=v) for g, k, v in edits)]
        hot = _render(client, p["chart"], patches, file=a["id"])
        inspect(hot, positions, upper, lower, title)
        response = post_origin_copy(
            client, a["id"], p, chart=p["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        raw = read_origin_copy(saved)
        assert b_values(raw) == b_values(source)
        a = upload(raw)
        p = a["imported_chart"]
        cold = _render(client, p["chart"], p["overrides"], file=a["id"])
        line = inspect(cold, positions, upper, lower, title)
        upper_face = _values(_element(cold, "axes_1.xticks"))
        lower_face = _values(_element(cold, "axes_0.xticks"))
        assert (upper_face["weight"], upper_face["style"]) == ("bold", "normal")
        assert (lower_face["weight"], lower_face["style"]) == ("normal", "italic")
        assert "#991155" in line.find(NS + "path").get("style")
        if title == "Second X":
            assert "#19a855" in next(line.iter(NS + "use")).get("style")


def test_automatic_top_title_tracks_native_labels_and_respects_a_drag(project):
    client, root = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/YSharedDoubleX.opju").read_bytes()
    asset = client.post("/api/assets/import?name=double.opju", data=source).get_json()
    ticks = "axes_1.xticks"
    title = "fig.texts_0"

    def position(view):
        text = ET.fromstring(view["svg"]).find(".//*[@id='fig.texts_0']/" + NS + "text")
        return float(text.get("x")), float(text.get("y"))

    # Native baselines in pt from independent Origin Viewer 10.4 EMF controls.
    # Edits in this sequence must also preserve the source's automatic minor arms.
    for props, y in [
        ([], 26.64),
        ([(ticks, "fontsize", 24)], 18.60),
        ([(ticks, "fontsize", 18), (ticks, "rotation", 90)], 15.72),
        ([(ticks, "visible", False)], 50.64),
        ([(ticks, "visible", True), (ticks, "rotation", 0), (ticks, "length", 16)], 13.44),
        ([(ticks, "length", 8), (title, "fontsize", 32)], 24.72),
    ]:
        panel = asset["imported_chart"]
        edits = panel["overrides"] + [dict(gid=g, prop=k, value=v) for g, k, v in props]
        hot = _render(client, panel["chart"], edits, file=asset["id"])
        assert position(hot) == pytest.approx((401.28, y), abs=0.55)
        if not props:
            continue
        result = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert result.status_code == 201, result.get_json()
        saved = result.get_json()
        raw = read_origin_copy(saved)
        reopened = client.post("/api/assets/import?name=cold.opju", data=raw).get_json()
        cold = reopened["imported_chart"]
        assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
        reopened_view = _render(client, cold["chart"], cold["overrides"], file=reopened["id"])
        assert position(reopened_view) == position(hot)
        assert (
            _png(client, cold["chart"], cold["overrides"], file=reopened["id"], expected_size=None)[
                0
            ]["png"]
            == _png(client, panel["chart"], edits, file=asset["id"], expected_size=None)[0]["png"]
        )
        assert (root / asset["id"]).read_bytes() != raw
        asset = reopened

    panel = asset["imported_chart"]
    edits = panel["overrides"] + [
        dict(gid=title, prop="pos_frac", value=[0.3, 0.4]),
        dict(gid=ticks, prop="fontsize", value=30),
    ]
    pinned = _render(client, panel["chart"], edits, file=asset["id"])
    assert position(pinned) == pytest.approx((0.3 * 771.84, 0.4 * 590.76), abs=1e-5)


def test_secondary_tick_save_targets_the_right_layer_of_a_three_panel_page(project):

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    layout = {}
    originchart.import_page(source, m._chart_engine_identity(), layout=layout)
    changes = {}
    for index, precision in ((1, 1), (2, 2)):
        # Enable upper labels and marks in the last two panels of this actual project.
        # The manifest numbers all three host axes before their two children.
        frames = layout["layers"][index]["layout"]["axis_frames"]
        for frame, offset, data in (
            (frames[4], 37, bytes((0x80, 0x40 + precision))),
            (frames[5], 38, b"\x40"),
        ):
            start, payload, end = frame
            record = bytearray(source[payload:end])
            originwrite._replace_sparse(record, offset, data, allow_resize=True)
            changes[start, end] = b"\x80" + originwrite._varbytes(len(record)) + record
    raw = originwrite._assemble(source, changes)
    response = client.post("/api/assets/import?name=panels.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    panel = asset["imported_chart"]

    def formats(patches):
        return {p["gid"]: p["value"] for p in patches if p["prop"] == "format"}

    assert formats(panel["overrides"]) == {"axes_3.xticks": "%.1f", "axes_4.xticks": "%.2f"}
    edits = [*panel["overrides"], dict(gid="axes_4.xticks", prop="format", value="%.3f")]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    response = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    new = read_origin_copy(saved)
    cold_layout = {}
    _, _, cold, _ = originchart.import_page(new, m._chart_engine_identity(), layout=cold_layout)
    assert formats(cold) == {"axes_3.xticks": "%.1f", "axes_4.xticks": "%.3f"}
    for index, precision in ((1, 1), (2, 3)):
        _, a, z = cold_layout["layers"][index]["layout"]["axis_frames"][4]
        assert opju.sparse(new[a:z], 0, 39)[37:39] == bytes((0x80, 0x40 + precision))


def test_linked_axis_inherits_the_curve_pen_until_explicitly_recoloured(project):
    from tavotto.engine import originpack

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TimeSeriesExplorer.opju").read_bytes()
    (_, _, (_, start), stop), *_ = originchart.select_page(raw, None)
    at, _, end = opju.axis_format_frames(raw, start, stop)[9]
    changes = {}
    originpack.replace_header_fields(
        raw, changes, (at, end), [(362, bytes(4), originaxisstyle.INHERITED_INK)]
    )
    file, panel = import_origin_page(client, "pens.opju", originpack.assemble(raw, changes))
    chart = panel["chart"]
    edits = [*panel["overrides"], dict(gid="axes_1.lines_0", prop="color", value="#BC168A")]
    for override, expected in ((None, "#bc168a"), ("#0A408B", "#0a408b")):
        if override:
            edits.append(dict(gid="axes_1", prop="spine_left_color", value=override))
        hot = _render(client, chart, edits, file=file)
        assert _values(_element(hot, "axes_1"))["spine_left_color"].lower() == expected
        assert _values(_element(hot, "axes_1.yticks"))["color"].lower() == expected
        saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
        assert saved.status_code == 201, saved.json
        copy, cold = import_origin_page(client, "again.opju", read_origin_copy(saved.json))
        linked = cold["chart"]["model"]["axes"][1].get("curve_inks", {})
        assert ("left" in linked) == (override is None)
        assert _render(client, cold["chart"], cold["overrides"], file=copy)["svg"] == hot["svg"]


def test_origin_overview_span_moves_and_resizes_with_native_colours(project):

    # Remove the detail layer in this control so the test isolates the native
    # selection rectangle from the project's two-layer interaction script.
    original = (
        Path(__file__).parent / "fixtures/origin/originlab/TimeSeriesExplorer.opju"
    ).read_bytes()
    (name, header, (_, detail), stop), *records = originchart.select_page(original, None)
    layout = {}
    engine = dict(tavotto="test", matplotlib="test", numpy="test")
    originchart.import_selected_page(
        original, ((name, header, [detail], stop), *records), engine, layout=layout
    )
    end = layout["axis_frames"][-1][-1]
    separator = bytes(5) + b"\n"
    assert original[end : end + 6] == separator
    end += 6
    for _ in range(6):  # Native Z-axis furniture follows the X and Y records.
        assert original[end] == 128
        length, pos = opju.varint(original, end + 1)
        end = pos + length
    assert original[end : end + 7] == separator + b"\0"
    data = originwrite._assemble(original, {(opju.record_frame(original, detail)[0], end + 7): b""})

    client, _ = project

    upload = partial(import_origin_page, client, "Overview.opju")

    target, panel = upload(data)
    chart = panel["chart"]
    gid = "axes_0.patches_0"
    patches = [
        *panel["overrides"],
        dict(gid=gid, prop="pos_frac", value=[0.40, 5127 / 5700]),
        dict(gid=gid, prop="size_frac", value=[0.16, 747 / 5700]),
        dict(gid=gid, prop="facecolor", value="#298cc0"),
        dict(gid=gid, prop="edgecolor", value="#206398"),
        dict(gid=gid, prop="linewidth", value=2.5),
    ]

    def save(edits):
        hot = _render(client, chart, edits, file=target)
        return hot, post_origin_copy(client, target, panel, chart=chart, patches=edits, render=hot)

    hot, result = save(patches)
    assert result.status_code == 201, result.get_json()
    file = result.get_json()
    path = Path(file["export_dir"]) / file["file"]
    saved = path.read_bytes()
    cold_id, cold = upload(saved)
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_id)
    # Origin Viewer independently reopened this edit. Its EMF has fill BGRA
    # C0 8C 29 B2, a 21-unit pen at 600 dpi, and corners (4800,4380)–(6720,5127).
    shape = _element(replay, gid)
    assert shape["shape_bounds"] == pytest.approx(
        [4800 / 12000, 4380 / 5700, 1920 / 12000, 747 / 5700]
    )
    assert _element(hot, gid)["shape_bounds"] == pytest.approx(shape["shape_bounds"])
    assert shape["geometry"]["fill_alpha"] == 0.7
    values = _values(shape)
    assert [values[p] for p in ("facecolor", "edgecolor", "linewidth")] == [
        "#298cc0",
        "#206398",
        2.5,
    ]
    assert (
        _png(client, chart, patches, file=target, expected_size=None)[0]["png"]
        == _png(client, cold["chart"], cold["overrides"], file=cold_id, expected_size=None)[0][
            "png"
        ]
    )

    def range_action(raw):
        fields = {}
        originchart.import_page(raw, engine, fields=fields)
        (_, end), _, _ = fields["axes:axis", "x_span_0_linewidth"]
        assert raw[end : end + 5] == bytes(4) + b"\n"
        size, start = opju.varint(raw, end + 5)
        return raw[start : start + size]

    assert b"OriginRangeSliderAfterMove" in range_action(data)
    assert range_action(saved) == range_action(data)

    _, recolour = save([*patches, dict(gid="axes_0", prop="facecolor", value="#4B8FB1")])
    assert recolour.status_code == 201, recolour.get_json()
    recolour_copy = recolour.get_json()
    recoloured = read_origin_copy(recolour_copy)
    _, fresh = upload(recoloured)
    assert fresh["chart"]["model"]["axes"][0]["background"] == {"color": "#4B8FB1", "alpha": 1}
    assert (
        fresh["chart"]["model"]["axes"][0]["x_spans"]
        == cold["chart"]["model"]["axes"][0]["x_spans"]
    )
    _, rejected = save([*patches, dict(gid=gid, prop="size_frac", value=[0.16, 0.08])])
    noted_origin_copy(rejected, (gid, "size_frac", "unsupported"))
    assert path.read_bytes() == saved


@pytest.mark.parametrize(
    "project_name, graph_page, archived",
    [
        ("2Ys_StackedCol", "Graph3", False),
        ("BeAf2Ys", "Graph1", False),
        ("2Ys_StackedCol", "Graph3", True),
    ],
)
def test_independent_right_tick_pens_roundtrip(
    project, monkeypatch, project_name, graph_page, archived
):
    from tavotto.engine import originaxisstyle, originchart, originlayers

    client, directory = project
    source = Path(__file__).parent / "fixtures" / "origin" / "originlab" / (project_name + ".opju")
    original = source.read_bytes()

    def upload(raw):
        response = client.post(f"/api/assets/import?name=Axes.opju&page={graph_page}", data=raw)
        assert response.status_code == 201, response.get_json()
        asset = response.get_json()
        return asset["id"], asset["imported_chart"]

    with monkeypatch.context() as old:
        if archived:
            old.setattr(originaxisstyle, "_opposite_pens", lambda *_: None)
            bind_page = originlayers.bound_page

            def without_tick_inks(root, engine, axes, *args, **kwargs):
                for axis in axes:
                    axis.pop("tick_label_spines", None)
                    for mark in axis.get("tick_marks", {}).values():
                        mark.pop("color", None)
                return bind_page(root, engine, axes, *args, **kwargs)

            old.setattr(originlayers, "bound_page", without_tick_inks)
        file_id, panel = upload(original)
    dataset = panel["chart"]["model"]["dataset"]

    def edge(raw):
        (_, _, [layer], stop), *_ = originchart.select_page(raw, graph_page)
        cartesian = originaxisstyle.read(raw, layer, stop)
        return cartesian.edges["y", "far"]

    def values(rendered, side=1):
        return _values(_element(rendered, f"axes_{side}.yticks"))

    opened = _render(client, panel["chart"], panel["overrides"], file=file_id)
    left = values(opened, 0)
    stages = [
        (dict(length=9, width=4, minor_width=3), 4.5, originaxisstyle.AUTO),
        (dict(direction="inout", length=14, minor_length=6), 6, 30),
        (dict(direction="out"), 6, 60),
    ]
    if archived:
        stages = [(dict(length=9), 3.4, 34)]
    for changes, expected_length, raw_length in stages:
        body = dict(
            id=file_id,
            chart=panel["chart"],
            chart_source=panel["chart_source"],
            origin_source=panel["origin_source"],
            patches=[
                *panel["overrides"],
                *(dict(gid="axes_1.yticks", prop=k, value=v) for k, v in changes.items()),
            ],
        )

        def save():
            hot = client.post("/api/engine/render", json=body)
            assert hot.status_code == 200, hot.get_json()
            return client.post(
                "/api/assets/origin-copy",
                json={
                    **body,
                    "chart_revision": hot.get_json()["chart_revision"],
                },
            )

        saved = save()
        if archived:
            export = directory / "tavottofile" / "export"
            assert not list(export.glob("*.opju"))
            assert saved.status_code == 409 and saved.json["code"] == "origin_copy_axis_layout"
            adopted = saved.json["params"]
            adopted_axes = adopted["chart"]["model"]["axes"]
            assert [ax["tick_label_spines"] for ax in adopted_axes] == [
                {"x": "bottom", "y": "left"},
                {"y": "right"},
            ]
            assert all(
                ax["tick_marks"]["y_" + level]["color"] == "spine"
                for ax in adopted_axes
                for level in ("major", "minor")
            )
            body.update(chart=adopted["chart"], chart_source=adopted["source"])
            body["patches"] += adopted["patches"]
            left = {
                **left,
                "mark_color": "#404040",
                "minor_mark_color": "#404040",
                "color": "#404040",
            }
            saved = save()
            assert (
                saved.status_code == 409 and saved.json["code"] == "origin_copy_scale_tick_length"
            )
            assert saved.json["params"]["patches"] == [
                dict(gid="axes_1.yticks", prop="minor_length", value=3.4)
            ]
            body["patches"] += saved.json["params"]["patches"]
            saved = save()

        assert saved.status_code == 201, saved.get_json()
        receipt = saved.get_json()
        raw = read_origin_copy(receipt)
        native = edge(raw)
        baseline = edge(original)
        assert native.independent_scale == baseline.independent_scale
        assert native.scalars[38] == baseline.scalars[38] and native.suffix == baseline.suffix
        assert native.value("minor_length") == raw_length
        if not archived:
            assert (native.value("major"), native.value("minor")) == (2000, 1500)
        file_id, panel = upload(raw)
        assert panel["chart"]["model"]["dataset"] == dataset
        cold = _render(client, panel["chart"], panel["overrides"], file=file_id)
        assert values(cold, 0) == left
        right = values(cold)
        assert {k: right[k] for k in changes} == changes
        assert right["minor_length"] == expected_length


@pytest.mark.parametrize(
    "sample, page, has_stored_ink",
    [
        ("XOffsetSym", "Graph3", True),
        ("BoxStyle", "Graph1", False),
        ("gStackedCol", "Graph2", True),
    ],
)
def test_cartesian_tick_colours_keep_axis_links_and_native_pens(
    project, sample, page, has_stored_ink
):

    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{sample}.opju").read_bytes()

    def near_edge(content, dim):
        (_, _, [layer], stop), *_ = originchart.select_page(content, page)
        return originaxisstyle.read(content, layer, stop).edges[dim, "near"]

    def open_chart(content):
        response = client.post(f"/api/assets/import?name=Ordinary.opju&page={page}", data=content)
        assert response.status_code == 201, response.json
        panel = response.json["imported_chart"]
        return dict(
            id=response.json["id"],
            chart=panel["chart"],
            chart_source=panel["chart_source"],
            origin_source=panel["origin_source"],
            patches=panel["overrides"],
        )

    def render(body):
        response = client.post("/api/engine/render", json=body)
        assert response.status_code == 200, response.json
        return response.json

    def paints(rendered):
        rows = (_values(_element(rendered, f"axes_0.{dim}ticks")) for dim in ("x", "y"))
        return [
            [row[prop].lower() for prop in ("mark_color", "minor_mark_color", "color")]
            for row in rows
        ]

    source = open_chart(raw)
    source_model = source["chart"]["model"]
    assert source_model["axes"][0]["tick_label_spines"] == {"x": "bottom", "y": "left"}
    assert (171 in near_edge(raw, "x").scalars) is has_stored_ink
    assert (172 in near_edge(raw, "y").scalars) is has_stored_ink

    stages = [
        (
            [
                dict(gid="axes_0", prop="spine_bottom_color", value="#805717"),
                dict(gid="axes_0", prop="spine_left_color", value="#12956B"),
            ],
            [["#805717"] * 3, ["#12956b"] * 3],
            None,
        ),
        (
            [
                dict(gid="axes_0.xticks", prop="mark_color", value="#C43628"),
                dict(gid="axes_0.yticks", prop="minor_mark_color", value="#0033E4"),
                dict(gid="axes_0.yticks", prop="color", value="#4823A5"),
                dict(gid="axes_0", prop="spine_bottom_color", value="#243B72"),
                dict(gid="axes_0", prop="spine_left_color", value="#006050"),
            ],
            [["#c43628", "#243b72", "#243b72"], ["#006050", "#0033e4", "#4823a5"]],
            "#4823A5",
        ),
    ]
    for edits, expected, fixed_label in stages:
        body = {**source, "patches": [*source["patches"], *edits]}
        hot = render(body)
        assert paints(hot) == expected
        saved = client.post(
            "/api/assets/origin-copy", json={**body, "chart_revision": hot["chart_revision"]}
        )
        assert saved.status_code == 201, saved.json
        candidate = read_origin_copy(saved.json)
        x, y = near_edge(candidate, "x"), near_edge(candidate, "y")
        assert x.tick_ink("minor") == y.tick_ink("major") == originaxisstyle.INHERITED_INK
        if fixed_label:
            assert opju.color(x.tick_ink("major"), 0) == "#C43628"
            assert opju.color(y.tick_ink("minor"), 0) == "#0033E4"
            assert source["chart"]["model"]["axes"][0]["tick_label_spines"] == {
                "x": "bottom",
                "y": "left",
            }
        else:
            assert x.tick_ink("major") == y.tick_ink("minor") == originaxisstyle.INHERITED_INK
            assert (171 in x.scalars) is has_stored_ink
            assert (172 in y.scalars) is has_stored_ink
        source = open_chart(candidate)
        assert source["chart"]["model"]["dataset"] == source_model["dataset"]
        assert paints(render(source)) == expected
        if not fixed_label:
            # Hiding a row must preserve the link, including through a cold
            # import. The next stage changes the spine again after Show.
            hide = dict(gid="axes_0.xticks", prop="visible", value=False)
            hidden = {**source, "patches": [*source["patches"], hide]}
            frame = render(hidden)
            saved = client.post(
                "/api/assets/origin-copy",
                json={**hidden, "chart_revision": frame["chart_revision"]},
            )
            assert saved.status_code == 201, saved.json
            source = open_chart(read_origin_copy(saved.json))
            assert hide in source["patches"]
            source["patches"].append(dict(gid="axes_0.xticks", prop="visible", value=True))
            assert paints(render(source)) == expected
        if fixed_label:
            assert source["chart"]["model"]["axes"][0]["tick_label_spines"] == {"x": "bottom"}
            assert any(
                p == dict(gid="axes_0.yticks", prop="color", value=fixed_label)
                for p in source["patches"]
            )


@pytest.mark.parametrize(
    "project_name, page, inherited",
    [("2Ys_StackedCol", "Graph3", "#404040"), ("BeAf2Ys", "Graph1", "#000000")],
)
def test_independent_tick_colours_follow_their_axes_until_edited(
    project, project_name, page, inherited
):

    client, _ = project
    original = (
        Path(__file__).parent / f"fixtures/origin/originlab/{project_name}.opju"
    ).read_bytes()
    left_gid, right_gid = "axes_0.yticks", "axes_1.yticks"

    def upload(raw):
        response = client.post(f"/api/assets/import?name=Colour.opju&page={page}", data=raw)
        assert response.status_code == 201, response.json
        return response.json["id"], response.json["imported_chart"]

    def render(body):
        response = client.post("/api/engine/render", json=body)
        assert response.status_code == 200, response.json
        return response.json

    def body(file_id, panel):
        return dict(
            id=file_id,
            chart=panel["chart"],
            chart_source=panel["chart_source"],
            origin_source=panel["origin_source"],
            patches=panel["overrides"],
        )

    def colors(frame):
        return [
            [
                _values(_element(frame, gid))[prop].lower()
                for prop in ("mark_color", "minor_mark_color", "color")
            ]
            for gid in (left_gid, right_gid)
        ]

    def edit(gid, prop, value):
        return dict(gid=gid, prop=prop, value=value)

    file_id, panel = upload(original)
    source_model = panel["chart"]["model"]
    current = body(file_id, panel)
    opened = render(current)
    assert colors(opened) == [[inherited] * 3] * 2

    stages = [
        (
            [
                edit("axes_0", "spine_left_color", "#805717"),
                edit("axes_0", "spine_right_color", "#12956B"),
            ],
            [["#805717"] * 3, ["#12956b"] * 3],
            [[None] * 3] * 2,
        ),
        (
            [
                edit(left_gid, "mark_color", "#C43628"),
                edit(right_gid, "mark_color", "#921685"),
                edit(right_gid, "color", "#4823A5"),
            ],
            [["#c43628", "#805717", "#805717"], ["#921685", "#12956b", "#4823a5"]],
            [["#C43628", None, None], ["#921685", None, "#4823A5"]],
        ),
        (
            [
                edit(left_gid, "minor_mark_color", "#0033E4"),
                edit(right_gid, "minor_mark_color", "#40406A"),
                edit("axes_0", "spine_left_color", "#243B72"),
                edit("axes_0", "spine_right_color", "#006050"),
            ],
            [["#c43628", "#0033e4", "#243b72"], ["#921685", "#40406a", "#4823a5"]],
            [["#C43628", "#0033E4", None], ["#921685", "#40406A", "#4823A5"]],
        ),
    ]
    for edits, expected_colors, expected_native in stages:
        current["patches"] = [*current["patches"], *edits]
        hot = render(current)
        assert colors(hot) == expected_colors
        saved = client.post(
            "/api/assets/origin-copy", json={**current, "chart_revision": hot["chart_revision"]}
        )
        assert saved.status_code == 201, saved.json
        path = Path(saved.json["export_dir"]) / saved.json["file"]
        raw = path.read_bytes()
        (_, _, [start], stop), *_ = originchart.select_page(raw, page)
        cartesian = originaxisstyle.read(raw, start, stop)
        layout = {}
        originchart.import_page(raw, source_model["engine"], page=page, layout=layout)
        for side, row, expected in zip(("near", "far"), (8, 10), expected_native, strict=True):
            edge = cartesian.edges["y", side]
            _, a, z = layout["axis_frames"][row]
            label = opju.sparse(raw[a:z], 0, 366)[362:366]
            inks = [edge.tick_ink("major"), edge.tick_ink("minor"), label]
            for ink, color in zip(inks, expected, strict=True):
                if color is None:
                    assert ink == originaxisstyle.INHERITED_INK
                else:
                    assert opju.color(ink, 0) == color
        file_id, panel = upload(raw)
        assert panel["chart"]["model"]["dataset"] == source_model["dataset"]
        current = body(file_id, panel)
        cold = render(current)
        assert colors(cold) == expected_colors


@pytest.mark.parametrize("archived", [False, True])
def test_named_origin_tick_keeps_its_position_through_edits_zoom_and_native_reopen(
    project, monkeypatch, archived
):

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/BoxHist.opju"

    upload = partial(import_origin_page, client, "BoxHist.opju")

    with monkeypatch.context() as old:
        if archived:
            # Before literal named ticks were understood, this display packet
            # hid the following pens and the absent worksheet X kept its token.
            parse = originaxisstyle._tick_display_end
            old.setattr(
                originaxisstyle,
                "_tick_display_end",
                lambda bits, data, pos, version: (
                    None if data[pos] else parse(bits, data, pos, version)
                ),
            )
            import_page = originchart.import_selected_page

            def archived_page(*args, **kwargs):
                svg, state, patches, omissions = import_page(*args, **kwargs)
                state["model"]["axes"][0]["ylabel"] = "%(?X)"
                return svg, state, patches, omissions

            old.setattr(originchart, "import_selected_page", archived_page)
        asset, page = upload(source.read_bytes())

    chart = page["chart"]
    axis = chart["model"]["axes"][0]
    patches = [*page["overrides"], dict(gid="axes_0.lines_2", prop="color", value="#9944CC")]

    def save(hot):
        return post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)

    if archived:
        assert "named_ticks" not in axis and axis["ylabel"] == "%(?X)"
        response = save(_render(client, chart, patches, file=asset))
        assert response.status_code == 409, response.get_json()
        upgrade = response.get_json()
        assert upgrade["code"] == "origin_copy_axis_layout"
        axis.update(upgrade["params"]["axes"][axis["id"]])
    else:
        assert page["omissions"] == []
    assert axis["ylabel"] == "% (?X)"
    assert axis["named_ticks"] == {"x": [{"value": 5019, "label": "5019"}]}
    patches.extend(
        dict(gid=gid, prop=prop, value=value)
        for gid, prop, value in (
            ("axes_0.xticks", "visible", True),
            ("axes_0", "ticks_bottom", True),
            ("axes_0.xticks", "width", 3),
            ("axes_0.xticks", "major_step", 500),
        )
    )
    opened = _render(client, chart, patches, file=asset)
    gid = next(
        e["gid"]
        for e in opened["manifest"]["elements"]
        if e["gid"].startswith("axes_0.xticklabels_") and _values(e)["text"] == "5019"
    )
    # Change the regular tick count twice after selecting the special tick.
    patches.extend(
        [
            dict(gid=gid, prop="text", value="Peak μ"),
            dict(gid="axes_0", prop="xlim", value=[4000, 5350]),
            dict(gid="axes_0.xticks", prop="major_step", value=1000),
        ]
    )
    hot = _render(client, chart, patches, file=asset)
    assert _values(_element(hot, gid))["text"] == "Peak μ"
    response = save(hot)
    assert response.status_code == 201, response.get_json()
    out = response.get_json()
    cold_file, cold = upload(read_origin_copy(out))
    reopened = cold["chart"]["model"]["axes"][0]
    assert reopened["named_ticks"] == {"x": [{"value": 5019, "label": "Peak μ"}]}
    assert reopened["xlim"] == [4000, 5350]
    assert reopened["tick_marks"]["x_major"]["width"] == 3
    assert reopened["ylabel"] == "% (?X)"
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_file)
    assert _values(_element(replay, gid))["text"] == "Peak μ"
    assert _values(_element(replay, "axes_0.lines_2"))["color"].lower() == "#9944cc"


@pytest.mark.parametrize("supported", [True, False])
def test_exchanged_title_preview_uses_the_edited_layout_and_preserves_the_linked_token(
    project, supported
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxHist.opju").read_bytes()

    upload = partial(import_origin_page, client, "Titles.opju")

    if not supported:
        fields = {}
        originchart.import_page(
            raw, {"tavotto": "t", "numpy": "n", "matplotlib": "m"}, fields=fields
        )
        (start, end), _, _ = fields["axes_0.xlabel", "fontsize"]
        size, pos = opju.varint(raw, start + 1)
        packet = bytearray(raw[pos : pos + size])
        originwrite._replace_sparse(packet, 8, b"\x7f", allow_resize=True, prefix_size=2)
        replacement = b"\x80" + opju.encode_varint(len(packet)) + packet + raw[pos + size : end]
        raw = originwrite._assemble(raw, {(start, end): replacement})
    asset, original = upload(raw)
    assert not original["omissions"]
    edits = original["overrides"] + [
        dict(gid="axes_0.xlabel", prop="visible", value=True),
        dict(gid="axes_0.ylabel", prop="visible", value=True),
        dict(gid="axes_0.xlabel", prop="text", value="Observations"),
    ]
    chart = original["chart"]
    hot = _render(client, chart, edits, file=asset)
    result = post_origin_copy(client, asset, original, chart=chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    output = result.get_json()
    assert output["preview"] == ("updated_with_secondary" if supported else "retained")
    candidate = read_origin_copy(output)
    _, after = upload(candidate)
    axis = after["chart"]["model"]["axes"][0]
    assert axis["xlabel"] == "Observations" and axis["ylabel"] == "% (?X)"
    assert after["omissions"] == ([] if supported else ["axis_format"])

    def thumbnails(contents):
        return [contents[a:z] for a, z in opju.preview_directory(contents)[2]]

    assert (thumbnails(raw) != thumbnails(candidate)) == supported

    def ylabel_record(contents):
        fields = {}
        originchart.import_page(contents, chart["model"]["engine"], fields=fields)
        span, _, encoding = fields["axes_0.ylabel", "text"]
        assert encoding == "linked_text"
        return contents[slice(*span)]

    assert ylabel_record(raw) == ylabel_record(candidate)


@pytest.mark.parametrize("archived", [False, True])
def test_exchanged_axis_titles_reopen_with_their_alignment_and_native_drag_offsets(
    project, monkeypatch, archived
):
    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxHist.opju").read_bytes()

    def upload(name, data):
        return import_origin_page(client, f"{name}.opju", data)

    with monkeypatch.context() as previous:
        if archived:
            render = originsave.origin_render
            previous.setattr(
                originsave,
                "origin_render",
                lambda *a, **kw: render(*a, **kw, native_title_alignment=False),
            )
        asset, page = upload("Titles", raw)
    chart = page["chart"]
    axis = chart["model"]["axes"][0]
    edits = [*page["overrides"], dict(gid="axes_0.lines_2", prop="color", value="#675393")]

    def save():
        state = _render(client, chart, edits, file=asset)
        response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=state)
        return response, state

    if archived:
        assert "alignment" not in axis["xlabel_tick_clearance"] and "left_ylabel_layout" not in axis
        response, _ = save()
        assert response.status_code == 409, response.get_json()
        assert response.get_json()["code"] == "origin_copy_axis_layout"
        assert not list(root.rglob("*-edited.opju"))
        axis.update(response.get_json()["params"]["axes"][axis["id"]])

    for field in ("xlabel_tick_clearance", "left_ylabel_layout"):
        assert axis[field]["alignment"] == {"ha": "left", "va": "top"}
    edits.extend(
        dict(gid=gid, prop=k, value=v)
        for gid, k, v in (
            ("axes_0.xlabel", "visible", True),
            ("axes_0.ylabel", "visible", True),
            ("axes_0.xlabel", "text", "Observations"),
            ("axes_0.xticks", "visible", True),
            ("axes_0", "ticks_bottom", True),
        )
    )
    view = _render(client, chart, edits, file=asset)

    def title(svg, gid):
        el = ET.fromstring(svg).find(f".//*[@id='{gid}']/{NS}text")
        assert el is not None
        return [float(el.attrib[key]) for key in ("x", "y")]

    # Text baseline starts in the official Viewer EMF at 600 dpi.
    assert title(view["svg"], "axes_0.xlabel") == pytest.approx([301.68, 597.72], abs=0.8)
    assert title(view["svg"], "axes_0.ylabel") == pytest.approx([33, 318.96], abs=0.8)
    edits.extend(
        dict(gid=gid, prop=k, value=v)
        for gid, k, v in (
            ("axes_0.xlabel", "ha", "right"),
            ("axes_0.xlabel", "va", "bottom"),
            ("axes_0.ylabel", "ha", "center"),
            ("axes_0.ylabel", "va", "center"),
            ("axes_0.xlabel", "fontsize", 18),
            ("axes_0.ylabel", "fontsize", 16),
            ("axes_0.xlabel", "pos_frac", [0.52, 0.91]),
            ("axes_0.ylabel", "pos_frac", [0.12, 0.53]),
        )
    )
    response, _ = save()
    assert response.status_code == 409, response.get_json()
    error = response.get_json()
    assert error["code"] == "origin_copy_title_position"
    snapped = error["params"]["patches"]
    assert {p["gid"] for p in snapped} == {"axes_0.xlabel", "axes_0.ylabel"}
    assert not list(root.rglob("*-edited.opju"))
    edits.extend(snapped)
    response, hot = save()
    assert response.status_code == 201, response.get_json()
    out = response.get_json()
    assert out["preview"] == "updated_with_secondary"
    cold_asset, cold = upload("Reopen", read_origin_copy(out))
    assert not cold["omissions"]
    model = cold["chart"]["model"]
    assert model["dataset"] == chart["model"]["dataset"]
    for field, align in (
        ("xlabel_tick_clearance", {"ha": "right", "va": "bottom"}),
        ("left_ylabel_layout", {"ha": "center", "va": "center"}),
    ):
        policy = model["axes"][0][field]
        assert policy["alignment"] == align
        assert all(policy["offset_pt"])
    restored = _render(client, cold["chart"], cold["overrides"], file=cold_asset)
    for gid in ("axes_0.xlabel", "axes_0.ylabel"):
        assert title(hot["svg"], gid) == title(restored["svg"], gid)
    assert _values(_element(restored, "axes_0.lines_2"))["color"].lower() == "#675393"


@pytest.mark.parametrize(
    "name, page, child, expected",
    [
        # 半边小提琴：x、y 都直链，从哪一层改都一起走。
        ("ViolinSplitConf", "Graph1", False, {"xlim": [0.5, 3.8], "ylim": [25, 96.5]}),
        ("ViolinSplitConf", "Graph1", True, {"xlim": [0.5, 3.8], "ylim": [25, 96.5]}),
        ("gpyramid", "Graph2", False, {"xlim": [-11, 110], "ylim": [-1.1, 16.5]}),
    ],
)
def test_linked_layers_follow_an_edited_range(project, name, page, child, expected):
    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    file, panel = import_origin_page(client, f"{name}.opju&page={page}", raw)
    chart = panel["chart"]
    assert {link["dimension"] for link in chart["model"]["axis_links"]} == {"x", "y"}
    owner = "axes_1" if child else "axes_0"
    edits = [*panel["overrides"], *(dict(gid=owner, prop=k, value=v) for k, v in expected.items())]
    hot = _render(client, chart, edits, file=file)
    for gid in ("axes_0", "axes_1"):
        for prop, value in expected.items():
            # 金字塔一侧是反向轴，只比范围两端。
            assert sorted(_values(_element(hot, gid))[prop]) == pytest.approx(value)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    _, saved = import_origin_page(client, f"saved.opju&page={page}", read_origin_copy(reply.json))
    for axis in saved["chart"]["model"]["axes"]:
        for prop, value in expected.items():
            assert axis[prop] == pytest.approx(value)


def test_an_offset_link_only_drives_the_linked_layer(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/DistBoxData.opju").read_bytes()
    file, panel = import_origin_page(client, "dist.opju", raw)
    chart = panel["chart"]

    def limits(edits):
        hot = _render(client, chart, [*panel["overrides"], *edits], file=file)
        # 纵向是反向的类目轴，只比范围两端。
        return [
            {k: sorted(_values(_element(hot, gid))[k]) for k in ("xlim", "ylim")}
            for gid in ("axes_0", "axes_1")
        ]

    # 页面纵向是 Origin 的 x（自定义偏移 0.3），横向是 Origin 的 y（直链）。
    parent, child = limits([dict(gid="axes_0", prop="ylim", value=[0, 9])])
    assert child["ylim"] == pytest.approx([0.3, 9.3])
    parent, child = limits([dict(gid="axes_1", prop="ylim", value=[1, 9])])
    assert parent["ylim"] == pytest.approx([0, 4.5]) and child["ylim"] == pytest.approx([1, 9])
    parent, child = limits([dict(gid="axes_1", prop="xlim", value=[2.7, 5])])
    assert parent["xlim"] == pytest.approx([2.7, 5])


@pytest.mark.parametrize(
    "name, page, child, turned, followed",
    [
        ("ViolinSplitConf", "Graph1", False, "x", True),
        ("ViolinSplitConf", "Graph1", True, "y", True),
        # gpyramid 页面横向是恒等公式联动：两侧的反向各管各的。
        ("gpyramid", "Graph2", False, "x", False),
    ],
)
def test_linked_layers_turn_and_go_logarithmic_together(
    project, name, page, child, turned, followed
):
    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    file, panel = import_origin_page(client, f"{name}.opju&page={page}", raw)
    chart = panel["chart"]
    owner, other = ("axes_1", "axes_0") if child else ("axes_0", "axes_1")
    prop = "invert_" + turned

    def state(extra):
        hot = _render(client, chart, [*panel["overrides"], *extra], file=file)
        return {gid: _values(_element(hot, gid)) for gid in (owner, other)}

    before = state([])
    after = state([dict(gid=owner, prop=prop, value=not before[owner][prop])])
    assert after[owner][prop] != before[owner][prop]
    assert (after[other][prop] != before[other][prop]) is followed
    if name == "ViolinSplitConf":
        logged = state([dict(gid=owner, prop="yscale", value="log")])
        assert logged[other]["yscale"] == "log"


@pytest.mark.parametrize("child", [False, True])
def test_page_wide_axis_sync_moves_every_layer_in_its_range(project, child):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/StackedColMultiP.opju").read_bytes()
    file, panel = import_origin_page(client, "stack.opju&page=Graph2", raw)
    chart = panel["chart"]
    owner = "axes_1" if child else "axes_0"
    edits = [*panel["overrides"], dict(gid=owner, prop="ylim", value=[0, 3.6])]
    hot = _render(client, chart, edits, file=file)
    for gid in ("axes_0", "axes_1"):
        assert _values(_element(hot, gid))["ylim"] == pytest.approx([0, 3.6])


def test_an_unreadable_sync_range_holds_every_layer_and_says_so(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/StackedColMultiP.opju").read_bytes()
    # 同长改掉首:末写法，读不准时两层的范围都不许改。
    assert raw.count(b'ExcludeLayer="1:2"') == 1
    raw = raw.replace(b'ExcludeLayer="1:2"', b'ExcludeLayer="1-2"')
    file, panel = import_origin_page(client, "stack.opju&page=Graph2", raw)
    assert "axis_format" in panel["omissions"]
    hot = _render(client, panel["chart"], panel["overrides"], file=file)
    for gid in ("axes_0", "axes_1"):
        assert not {"xlim", "ylim", "xscale", "yscale"} & set(_values(_element(hot, gid)))


def test_an_edited_offset_follower_reopens_still_editable(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/DistBoxData.opju").read_bytes()
    file, panel = import_origin_page(client, "dist.opju", raw)
    chart = panel["chart"]
    edits = [*panel["overrides"], dict(gid="axes_1", prop="ylim", value=[1, 9])]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    _, saved = import_origin_page(client, "saved.opju", read_origin_copy(reply.json))
    model = saved["chart"]["model"]
    assert "locked_ranges" not in model and len(model["axis_links"]) == 2
    assert [sorted(a["ylim"]) for a in model["axes"]] == [[0, 4.5], [1, 9]]


@pytest.mark.parametrize("owner", ["axes_0", "axes_1"])
def test_turning_one_linked_layer_saves_both(project, owner):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gpyramid.opju").read_bytes()
    file, panel = import_origin_page(client, "pyramid.opju", raw)
    chart = panel["chart"]
    edits = [*panel["overrides"], dict(gid=owner, prop="invert_y", value=False)]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    assert not [x for x in reply.json.get("not_saved", ()) if x["prop"] == "invert_y"]
    _, saved = import_origin_page(client, "saved.opju", read_origin_copy(reply.json))
    assert [a["invert_y"] for a in saved["chart"]["model"]["axes"]] == [False, False]


@pytest.mark.parametrize("owner", ["axes_0", "axes_1"])
@pytest.mark.parametrize("descending", [False, True])
def test_a_linked_range_edit_keeps_each_layers_direction(project, owner, descending):
    """金字塔左右两层横向相反：只改范围，两层的朝向和条形的生长方向都不许变。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gpyramid.opju").read_bytes()
    file, panel = import_origin_page(client, "pyramid.opju&page=Graph2", raw)
    chart = panel["chart"]
    gids = ("axes_0", "axes_1")
    before = _render(client, chart, panel["overrides"], file=file)
    turns = [_values(_element(before, gid))["invert_x"] for gid in gids]
    assert turns == [True, False]
    # 界面按轴现在的朝向写端点；按升序写在反向轴上也只表示范围。
    turned = turns[gids.index(owner)]
    value = [121, -11] if turned and descending else [-11, 121]
    edits = [*panel["overrides"], dict(gid=owner, prop="xlim", value=value)]
    hot = _render(client, chart, edits, file=file)

    def growth(render, gid):
        """第一根条从数值零点往左还是往右长。"""
        path = ET.fromstring(render["svg"]).find(f".//*[@id='{gid}.barseries_0.bar_0']/{NS}path")
        xs = [float(v) for v in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", path.get("d"))][::2]
        left, width = _element(render, gid)["bbox"][0::2]
        middle = (min(xs) + max(xs)) / 2
        return middle > (left + width / 2) * float(ET.fromstring(render["svg"]).get("width")[:-2])

    for gid, turn in zip(gids, turns, strict=True):
        values = _values(_element(hot, gid))
        assert values["invert_x"] is turn
        assert sorted(values["xlim"]) == pytest.approx([-11, 121])
    assert [growth(hot, g) for g in gids] == [growth(before, g) for g in gids]
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    assert not reply.json.get("not_saved")
    _, saved = import_origin_page(client, "saved.opju&page=Graph2", read_origin_copy(reply.json))
    for axis, turn in zip(saved["chart"]["model"]["axes"], turns, strict=True):
        assert axis["xlim"] == pytest.approx([-11, 121]) and bool(axis.get("invert_x")) is turn


@pytest.mark.parametrize("span, linked", [(b"1:2", True), (b"2:3", False)])
def test_page_sync_on_a_paired_panel_page_links_or_holds(project, span, linked):
    """三层成对面板开了跨层同步：同向的两层一起走，横竖混着的不许改范围。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BeAfBar.opju").read_bytes()
    record = re.search(rb'SynSettingVal="([0-9]+)" ExcludeLayer="1:2"', raw)
    value = str(0x1120000).zfill(len(record[1])).encode()
    patched = (
        raw[: record.start(1)]
        + value
        + raw[record.end(1) : record.end() - 4]
        + span
        + raw[record.end() - 1 :]
    )
    assert len(patched) == len(raw)
    file, panel = import_origin_page(client, "paired.opju&page=Graph1", patched)
    model = panel["chart"]["model"]
    if linked:
        assert {(a["parent"], a["child"]) for a in model["axis_links"]} == {
            tuple(axis["id"] for axis in model["axes"][:2])
        }
        assert "locked_ranges" not in model
    else:
        assert "axis_links" not in model
        assert {a["axes"] for a in model["locked_ranges"]} == {a["id"] for a in model["axes"][1:]}
        assert "axis_format" in panel["omissions"]
        # 改不了的范围只列给属性栏显示，不在任何写入口读的那张表里。
        page = _render(client, panel["chart"], panel["overrides"], file=file)
        held = {"xlim", "ylim", "xscale", "yscale", "invert_x", "invert_y"}
        for gid, locked in (("axes_0", set()), ("axes_1", held), ("axes_2", held)):
            element = _element(page, gid)
            assert {f["prop"] for f in element.get("locked_fields", ())} == locked
            assert {f["prop"] for f in element["editable"]} & held == held - locked
        # 经接口硬写的不进副本，逐项列出。
        forced = [
            dict(gid="axes_1", prop="xlim", value=[0, 99]),
            dict(gid="axes_1", prop="invert_x", value=True),
        ]
        edits = [*panel["overrides"], *forced]
        hot = _render(client, panel["chart"], edits, file=file)
        reply = post_origin_copy(
            client, file, panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert reply.status_code == 201, reply.json
        unsaved = {(e["gid"], e["prop"]): e["reason"] for e in reply.json["not_saved"]}
        assert unsaved[("axes_1", "xlim")] == unsaved[("axes_1", "invert_x")] == "unsupported"
        copy, saved = import_origin_page(
            client, "saved.opju&page=Graph1", read_origin_copy(reply.json)
        )
        again = _render(client, saved["chart"], saved["overrides"], file=copy)
        for prop in ("xlim", "invert_x"):
            now = {f["prop"]: f["value"] for f in _element(again, "axes_1")["locked_fields"]}
            was = {f["prop"]: f["value"] for f in _element(page, "axes_1")["locked_fields"]}
            assert now[prop] == was[prop]


@pytest.mark.parametrize(
    "owner, scales",
    [
        # 子层画得出对数、父层画不出：只改子层，父层不跟。
        ("axes_1", {"axes_0": "linear", "axes_1": "log"}),
        # 改的这一层自己画不出：照常出图，刻度类型不改。
        ("axes_0", {"axes_0": "linear", "axes_1": "linear"}),
    ],
)
def test_a_logarithm_one_layer_cannot_draw_never_blanks_the_page(project, owner, scales):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gpyramid.opju").read_bytes()
    file, panel = import_origin_page(client, "pyramid.opju&page=Graph2", raw)
    edits = [*panel["overrides"], dict(gid=owner, prop="xscale", value="log")]
    hot = _render(client, panel["chart"], edits, file=file)
    assert {g: _values(_element(hot, g))["xscale"] for g in scales} == scales
    reply = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    assert (owner, "xscale") in {(e["gid"], e["prop"]) for e in reply.json["not_saved"]}


@pytest.mark.parametrize(
    "name, page",
    [("gpyramid", "Graph2"), ("DistBoxData", "Graph1"), ("StackedColMultiP", "Graph2")],
)
def test_a_layer_placed_inside_its_parent_moves_and_resizes_with_it(project, name, page):
    """按父层百分比定位的子层：挪父层它跟着走，挪自己只动自己；存回重开一致。"""
    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    file, panel = import_origin_page(client, f"{name}.opju&page={page}", raw)
    chart = panel["chart"]
    assert len(chart["model"]["frame_links"]) == 1

    def boxes(edits):
        hot = _render(client, chart, [*panel["overrides"], *edits], file=file)
        return hot, [_values(_element(hot, gid))["position"] for gid in ("axes_0", "axes_1")]

    _, before = boxes([])

    def moved(box):
        return [box[0] + 0.03, box[1] + 0.02, box[2] * 0.8, box[3] * 0.85]

    edit = dict(gid="axes_0", prop="position", value=moved(before[0]))
    hot, after = boxes([edit])
    (px, py, pw, ph), (cx, cy, cw, ch) = before
    across, up = after[0][2] / pw, after[0][3] / ph
    assert after[1] == pytest.approx(
        [after[0][0] + (cx - px) * across, after[0][1] + (cy - py) * up, cw * across, ch * up]
    )
    # 子层的框线与刻度跟着框走。
    frame = _element(hot, "axes_1")["bbox"]
    assert frame == pytest.approx(
        [after[1][0], 1 - after[1][1] - after[1][3], after[1][2], after[1][3]], abs=0.002
    )
    reply = post_origin_copy(
        client, file, panel, chart=chart, patches=[*panel["overrides"], edit], render=hot
    )
    assert reply.status_code == 201, reply.json
    assert not reply.json.get("not_saved")
    copy, saved = import_origin_page(
        client, f"saved.opju&page={page}", read_origin_copy(reply.json)
    )
    again = _render(client, saved["chart"], saved["overrides"], file=copy)
    for gid, box in zip(("axes_0", "axes_1"), after, strict=True):
        assert _values(_element(again, gid))["position"] == pytest.approx(box, abs=0.001)

    _, alone = boxes([dict(gid="axes_1", prop="position", value=moved(before[1]))])
    assert alone[0] == before[0] and alone[1] == pytest.approx(moved(before[1]))
    # 子层自己挪过后照它自己的位置。
    _, both = boxes([dict(gid="axes_1", prop="position", value=moved(before[1])), edit])
    assert both[1] == pytest.approx(moved(before[1]))


def test_an_independently_placed_layer_stays_where_it_is(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/ViolinSplitConf.opju").read_bytes()
    file, panel = import_origin_page(client, "violin.opju&page=Graph1", raw)
    assert "frame_links" not in panel["chart"]["model"]
    start = _render(client, panel["chart"], panel["overrides"], file=file)
    box = _values(_element(start, "axes_0"))["position"]
    edit = dict(gid="axes_0", prop="position", value=[box[0] + 0.03, *box[1:]])
    hot = _render(client, panel["chart"], [*panel["overrides"], edit], file=file)
    assert _values(_element(hot, "axes_1"))["position"] == pytest.approx(
        _values(_element(start, "axes_1"))["position"]
    )


def test_a_page_whose_child_layer_keeps_page_placed_text_does_not_move_it(project):
    """子层的标题按页面位置摆、跟不过去时，整页不带动。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BeAfBar.opju").read_bytes()
    _, panel = import_origin_page(client, "beaf.opju&page=Graph1", raw)
    assert "frame_links" not in panel["chart"]["model"]


def _writer(project, name, page):
    """按界面与各写入口同一套规则累积覆盖项（原位替换、清竞争项），每写一次渲染一次。"""
    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    file, panel = import_origin_page(client, f"{name}.opju&page={page}", raw)
    chart = panel["chart"]
    state = {"overrides": list(panel["overrides"])}
    state["hot"] = _render(client, chart, state["overrides"], file=file)

    def write(gid, prop, value):
        state["overrides"] = paletteplan.apply_writes(
            state["overrides"],
            state["hot"]["manifest"],
            [dict(gid=gid, prop=prop, value=value)],
            [],
        )
        state["hot"] = _render(client, chart, state["overrides"], file=file)
        return read(prop)

    def read(prop):
        return [_values(_element(state["hot"], g))[prop] for g in ("axes_0", "axes_1")]

    def reset(gid, prop):
        state["overrides"] = [o for o in state["overrides"] if (o["gid"], o["prop"]) != (gid, prop)]
        state["hot"] = _render(client, chart, state["overrides"], file=file)
        return read(prop)

    write.read, write.reset = read, reset
    return write


@pytest.mark.parametrize("first, second", [(0, 1), (1, 0)])
def test_the_stacked_column_page_links_x_both_ways_and_keeps_y_apart(project, first, second):
    """以 Origin 2027 脚本实测为准：改任一层的 x 另一层跟着走，y 两层各自独立。

    Viewer 只按存值画，改存值看起来像两层互不相干；别据此取消联动。
    """
    write = _writer(project, "2Ys_StackColLine", "Graph1")
    gids = ("axes_0", "axes_1")
    for index, value in ((first, [0.2, 4.1]), (second, [0.3, 4.3])):
        assert write(gids[index], "xlim", value) == [value, value]
    before = write.read("ylim")
    after = write(gids[first], "ylim", [-1, 9])
    assert after[first] == [-1, 9] and after[second] == before[second]


@pytest.mark.parametrize("owner, other", [("axes_0", "axes_1"), ("axes_1", "axes_0")])
def test_resetting_a_linked_override_returns_both_layers_to_the_file(project, owner, other):
    write = _writer(project, "ViolinSplitConf", "Graph1")
    original = write.read("ylim")
    write(other, "ylim", [20, 100])
    write(owner, "ylim", [30, 110])
    # 让位的旧值不会在恢复默认后冒出来。
    assert write.reset(owner, "ylim") == original


@pytest.mark.parametrize(
    "prop, values",
    [
        ("ylim", ([20, 100], [30, 110], [40, 120])),
        ("invert_y", (True, False, True)),
        ("yscale", ("log", "linear", "log")),
    ],
)
@pytest.mark.parametrize("first, second", [("axes_0", "axes_1"), ("axes_1", "axes_0")])
def test_the_latest_write_on_either_linked_layer_wins(project, prop, values, first, second):
    write = _writer(project, "ViolinSplitConf", "Graph1")
    for gid, value in zip((first, second, first), values, strict=True):
        assert write(gid, prop, value) == [value, value]


def test_an_offset_follower_keeps_its_own_later_range_until_the_parent_is_written(project):
    write = _writer(project, "DistBoxData", "Graph1")

    def limits(gid, value):
        return [sorted(v) for v in write(gid, "ylim", value)]

    assert limits("axes_0", [0, 9])[1] == pytest.approx([0.3, 9.3])
    parent, child = limits("axes_1", [1, 8])
    assert parent == pytest.approx([0, 9]) and child == pytest.approx([1, 8])
    parent, child = limits("axes_0", [0, 6])
    assert child == pytest.approx([0.3, 6.3])
    # 子层只改自己，不清父层；恢复默认后回到跟随父层。
    limits("axes_1", [2, 7])
    parent, child = [sorted(v) for v in write.reset("axes_1", "ylim")]
    assert parent == pytest.approx([0, 6]) and child == pytest.approx([0.3, 6.3])


def test_archived_range_models_name_the_same_competing_axes():
    class Axis:
        def __init__(self, gid):
            self.get_gid = lambda: gid

    by_key = {"a": Axis("axes_0"), "b": Axis("axes_1")}
    translated = (dict(parent="a", child="b", dimension="y", offset=0.3), by_key)
    assert chartregions.linked_covers((), {}, translated, ()) == [
        ("axes_0", "ylim", ["axes_1"]),
        ("axes_1", "ylim", ["axes_0"]),
    ]
    found = chartregions.linked_covers((), {}, None, [list(by_key.values())])
    assert {(gid, prop) for gid, prop, _ in found} == {
        (gid, prop) for gid in ("axes_0", "axes_1") for prop in ("xlim", "invert_x", "xscale")
    }


def test_hiding_objects_never_changes_how_the_others_stack(project):
    """藏一段文字、藏到一个系列不剩、再恢复：其余对象的叠放次序不变。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Speedometer.opju").read_bytes()
    file, panel = import_origin_page(client, "dial.opju&page=Graph1", raw)
    watched = ("axes_1.xaxis", "axes_0.patches_0", "axes_1.lines_0")

    def draw(*hidden):
        patches = [*panel["overrides"], *(dict(gid=g, prop="visible", value=False) for g in hidden)]
        hot = _render(client, panel["chart"], patches, file=file)
        ids = [node.get("id") for node in ET.fromstring(hot["svg"]).iter()]
        # 藏掉的对象只剩一个空占位，不画东西，不参与次序比较。
        return hot, [i for i in ids if i in watched and i not in hidden]

    before, drawn = draw()
    assert sorted(drawn) == sorted(watched)
    elements = before["manifest"]["elements"]
    captions = [e["gid"] for e in elements if e["role"] == "text"]
    for gid in captions:
        assert draw(gid)[1] == drawn, gid
    sectors = [e["gid"] for e in elements if e["gid"].startswith("axes_0.patches_")]
    assert draw(*sectors, "axes_1.lines_0")[1] == ["axes_1.xaxis"]
    assert draw()[0]["svg"] == before["svg"]


def test_a_render_with_hidden_objects_draws_a_bounded_number_of_times(project, monkeypatch):
    """藏了对象不许反复重画；同样的请求两次结果逐字节相同。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Speedometer.opju").read_bytes()
    file, panel = import_origin_page(client, "dial.opju&page=Graph1", raw)
    hot = _render(client, panel["chart"], panel["overrides"], file=file)
    gid = next(e["gid"] for e in hot["manifest"]["elements"] if e["role"] == "text")
    patches = [*panel["overrides"], dict(gid=gid, prop="visible", value=False)]
    producer = m._chart_scaffold_via_worker
    calls = []

    def counted(*args, **kwargs):
        calls.append(None)
        if len(calls) > 2:
            raise AssertionError("one render kept redrawing")
        return producer(*args, **kwargs)

    monkeypatch.setattr(m, "_chart_scaffold_via_worker", counted)
    renders = []
    for _ in range(2):
        calls.clear()
        renders.append(_render(client, panel["chart"], patches, file=file)["svg"])
    assert renders[0] == renders[1]


@pytest.mark.parametrize(
    ("source", "page", "recorded"),
    [
        ("originlab/Speedometer.opju", "Graph1", "source_slots"),
        ("originlab/WaferMap.opju", "Graph1", None),
    ],
)
def test_the_stacking_is_recorded_only_where_hiding_could_change_it(
    project, source, page, recorded
):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin" / source).read_bytes()
    file, panel = import_origin_page(client, f"page.opju&page={page}", raw)
    chart = panel["chart"]
    assert chart["binding"].get("stacking") == recorded
    if recorded:
        # 没有记录的旧面板照原来的画法走；没藏东西时两者逐字节相同。
        old = {**chart, "binding": {k: v for k, v in chart["binding"].items() if k != "stacking"}}
        new = _render(client, chart, panel["overrides"], file=file)["svg"]
        assert _render(client, old, panel["overrides"], file=file)["svg"] == new
