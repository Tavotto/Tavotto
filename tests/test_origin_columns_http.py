"""Origin HTTP tests for column widths, stacks, anchors and fill patterns."""

from __future__ import annotations

import copy
import re
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    as_drawn_sample,
    import_origin_page,
    noted_origin_copy,
    on_reference_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto import app as m
from tavotto.engine import (
    opju,
    originchart,
    origingroupstyle,
    originreplay,
    originsave,
    originwrite,
)
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _png,
    _preview_on_white,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


@pytest.mark.parametrize(
    ("sample", "prop", "value", "members", "independent", "archived"),
    [
        (
            "originlab/ColumnLine",
            "alpha",
            0.6,
            "0.errorbar_2 0.lines_0 0.lines_1 0.barseries_0 0.barseries_1 0.errorbar_3",
            "",
            False,
        ),
        ("tips", "alpha", 0.6, "0.errorbar_1 0.barseries_0", "0.barseries_2 0.errorbar_3", False),
        (
            "originlab/2Ys_StackedCol",
            "linewidth",
            1.25,
            "0.barseries_1 0.barseries_0 1.barseries_0 1.barseries_1",
            "",
            False,
        ),
        # The older first layer already shared its hatch pen. The second did not.
        ("originlab/2Ys_StackColLine", "facecolor", "#2288bb", "1.barseries_0", "", True),
    ],
)
def test_origin_column_pen_roundtrip(
    project, monkeypatch, sample, prop, value, members, independent, archived
):
    client, _ = project
    upload = partial(import_origin_page, client, "columns.opju")
    data = (Path(__file__).parent / "fixtures/origin" / (sample + ".opju")).read_bytes()
    with monkeypatch.context() as old:
        if archived:
            old.setattr(originreplay, "column_controls", lambda *_: (False, False))
        file, panel = upload(data)
    chart = panel["chart"]
    if archived:
        bars = {s["id"]: s for s in chart["model"]["series"] if s["kind"] == "bar"}
        assert bars["layer1_plot2"]["style_sources"]["linewidth"] == "layer1_plot1"
        assert bars["layer2_plot2"]["style"]["linewidth"] == 0.5
        fields = {}
        options = originreplay.archive_options(chart, chart["model"])
        originchart.import_page(data, chart["model"]["engine"], fields=fields, layout={}, **options)
        assert ("series:layer1_plot1", "linewidth") in fields
        assert ("series:layer2_plot1", "linewidth") not in fields
    start, *peers = ["axes_" + gid for gid in members.split()]
    edits = [*panel["overrides"], dict(gid=start, prop=prop, value=value)]
    hot = _render(client, chart, edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    other, fresh = upload(read_origin_copy(saved.get_json()))
    cold = _render(client, fresh["chart"], fresh["overrides"], file=other)
    assert fresh["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert hot["svg"] == cold["svg"]
    for scene in hot, cold:
        for gid in (start, *peers):
            element = _element(scene, gid)
            assert _values(element)[prop] == value
            if peers:
                assert prop in element["alias_pure"]
        for gid in independent.split():
            assert _values(_element(scene, "axes_" + gid))[prop] == 1.0


@pytest.mark.parametrize("archived", [False, True])
def test_column_point_edits_keep_the_sibling_and_parent_brushes(project, monkeypatch, archived):
    from tavotto.engine import originbarcolors, originpack

    client, _ = project
    upload = partial(import_origin_page, client, "columns.opju")
    raw = (Path(__file__).parent / "fixtures/origin/originlab/RngLabelsHisto.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    _, first, _ = next(opju.plot_headers(raw, layer, stop))
    start, end = opju.record_frame(raw, first)

    def frame(record):
        data = originwrite._literal_runs(record)
        return b"\x80" + opju.encode_varint(len(data)) + data

    def point(row, edge):
        header = bytearray(105)
        header[2] = 0x47
        header[35:42] = bytes.fromhex("d001000000c001")
        if row == 3:
            header[40] |= 16
        style = bytearray(427)
        struct.pack_into("<II", style, 0, 0, row)
        style[150:154] = bytes.fromhex("0055aa01")
        style[166:170] = edge
        return frame(header) + b"\0" + frame(style) + b"\0\0\0\0\n"

    # The record order is independent of worksheet row order. Only the
    # second bar has an outline following its custom fill.
    points = point(3, opju.AUTO_COLOR) + point(1, bytes.fromhex("fcffffff"))
    data = originpack.assemble(raw, {(start, end): points + raw[start:end]})
    with monkeypatch.context() as old:
        if archived:
            old.setattr(originbarcolors, "bind_points", lambda *_: None)
        file, panel = upload(data)
    chart = panel["chart"]
    gid = "axes_0.barseries_0.bar_1"
    other = "axes_0.barseries_0.bar_3"
    patches = [*panel["overrides"], dict(gid=gid, prop="facecolor", value="#BC168A")]

    def save():
        hot = _render(client, chart, patches, file=file)
        return hot, post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)

    hot, response = save()
    if archived:
        assert response.status_code == 409 and response.json["code"] == "origin_copy_column_styles"
        defaults = response.json["params"]["patches"]
        assert {(e["gid"], e["prop"]) for e in defaults} == {
            (gid, "edgecolor"),
            (other, "facecolor"),
            (other, "visible"),
        }
        patches.extend(defaults)
        hot, response = save()
    assert response.status_code == 201, response.json
    new_file, page = upload(read_origin_copy(response.json))
    assert page["chart"]["model"]["series"] == chart["model"]["series"]
    cold = _render(client, page["chart"], page["overrides"], file=new_file)
    assert cold["svg"] == hot["svg"]
    actual = {(p["gid"], p["prop"]): p["value"] for p in page["overrides"]}
    assert actual[gid, "facecolor"] == "#BC168A"
    assert actual[gid, "edgecolor"] == actual[other, "facecolor"] == "#0055AA"
    assert actual[other, "visible"] is False

    if not archived:
        # Restore the other bar to the series defaults and edit the linked
        # outline first. The fill must not overwrite the explicit outline.
        patches = [p for p in panel["overrides"] if p["gid"] not in (gid, other)]
        patches.extend(
            [
                dict(gid=gid, prop="edgecolor", value="#1155BB"),
                dict(gid=gid, prop="facecolor", value="#BC168A"),
            ]
        )
        hot, response = save()
        assert response.status_code == 201, response.json
        new_file, page = upload(read_origin_copy(response.json))
        assert all(p["gid"] != other for p in page["overrides"])
        assert {p["prop"]: p["value"] for p in page["overrides"] if p["gid"] == gid} == {
            "facecolor": "#BC168A",
            "edgecolor": "#1155BB",
        }
        assert hot["svg"] == _render(client, page["chart"], page["overrides"], file=new_file)["svg"]


def test_origin_tips_bar_error_and_tick_edits_survive_native_reopen(project):
    client, _ = project
    original = (Path(__file__).parent / "fixtures" / "origin" / "tips.opju").read_bytes()
    opened = client.post("/api/assets/import?name=tips.opju", data=original)
    assert opened.status_code == 201, opened.get_json()
    asset = opened.get_json()
    panel = asset["imported_chart"]
    patches = panel["overrides"] + [
        {"gid": gid, "prop": prop, "value": value}
        for gid, prop, value in (
            ("axes_0.barseries_0", "facecolor", "#0088A6"),
            ("axes_0.barseries_0", "edgecolor", "#772255"),
            ("axes_0.barseries_0", "linewidth", 2),
            ("axes_0.errorbar_3", "color", "#AB2244"),
            ("axes_0.errorbar_3", "linewidth", 4),
            ("axes_0.xticklabels_0", "text", "Thursday"),
            ("axes_0.xticklabels_2", "text", "Sat."),
        )
    ]
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    output = saved.get_json()
    copy = read_origin_copy(output)
    assert copy != original
    result = client.post("/api/assets/import?name=again.opju", data=copy)
    assert result.status_code == 201, result.get_json()
    reopened = result.get_json()["imported_chart"]
    series = reopened["chart"]["model"]["series"]
    assert series[0]["style"]["facecolor"] == "#0088A6"
    assert series[0]["style"]["edgecolor"] == "#772255"
    assert series[0]["style"]["linewidth"] == 2
    assert series[3]["style"]["color"] == "#AB2244"
    assert series[3]["style"]["linewidth"] == 4
    assert [
        p["value"] for p in reopened["overrides"] if p["gid"].startswith("axes_0.xticklabels_")
    ] == ["Thursday", "Fri", "Sat.", "Sun"]
    assert reopened["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]


@pytest.mark.parametrize("legacy", [False, True], ids=["native-width", "older-layout"])
def test_origin_numeric_column_width_tracks_its_own_edited_worksheet(project, monkeypatch, legacy):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/tips.opju").read_bytes()
    with monkeypatch.context() as old:
        if legacy:
            importer = originchart.import_selected_page
            old.setattr(
                originchart,
                "import_selected_page",
                lambda *a, **kw: importer(*a, **{**kw, "native_column_widths": False}),
            )
        asset = client.post("/api/assets/import?name=columns.opju", data=raw).get_json()
    panel, file = asset["imported_chart"], asset["id"]
    chart = panel["chart"]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    bars = [sr for sr in chart["model"]["series"] if sr["kind"] == "bar"]
    # An irregular, out-of-order X column doubles its mean spacing. The other
    # bar series and its error range still bind to their own unchanged X column.
    columns[bars[0]["x"]] = [0.78, 4.78, 2.78, 6.78]
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    gids = ["axes_0.barseries_0", "axes_0.barseries_2"]

    def widths(render):
        return [_values(_element(render, gid))["bar_width"] for gid in gids]

    before = _render(client, chart, panel["overrides"], file=file)
    assert widths(before) == ([0.44, 0.44] if legacy else [0.84, 0.42])
    patches = panel["overrides"] + [dict(gid=gids[0], prop="bar_width", value=0.6)]

    def save(edits):
        hot = _render(client, chart, edits, file=file)
        return post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)

    # A native width word has discrete steps. Reject an unrepresentable edit before publishing.
    response = save([*patches, dict(gid=gids[0], prop="bar_width", value=0.6001)])
    noted_origin_copy(response, (gids[0], "bar_width", "unsupported"))
    saved = save(patches)
    assert saved.status_code == 201, saved.get_json()
    output = saved.get_json()
    path = Path(output["export_dir"]) / output["file"]
    cold = client.post("/api/assets/import?name=cold.opju", data=path.read_bytes()).get_json()
    panel = cold["imported_chart"]
    assert panel["chart"]["model"]["dataset"]["columns"] == columns
    bars = [sr for sr in panel["chart"]["model"]["series"] if sr["kind"] == "bar"]
    assert [sr["style"]["bar_width_fraction"] for sr in bars] == [0.3, 0.44 if legacy else 0.42]
    assert widths(_render(client, panel["chart"], panel["overrides"], file=cold["id"])) == [
        0.6,
        0.44 if legacy else 0.42,
    ]


def test_origin_group_increments_survive_two_native_copies(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    asset = client.post("/api/assets/import?name=group.opju", data=raw).get_json()
    initial = asset["imported_chart"]["chart"]["model"]["dataset"]

    for changes, inks in (
        ([("color", 0, "#089D76"), ("marker", 2, "D")], ["#089D76", "#F14040", "#1A6FDF"]),
        ([("color", 1, "#DD7A11")], ["#089D76", "#DD7A11", "#1A6FDF"]),
    ):
        panel = asset["imported_chart"]
        patches = panel["overrides"] + [
            dict(gid=f"axes_0.lines_{index}", prop=prop, value=value)
            for prop, index, value in changes
        ]
        hot = _render(client, panel["chart"], patches, file=asset["id"])
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        path = Path(saved["export_dir"]) / saved["file"]
        asset = client.post(
            "/api/assets/import?name=edited.opju", data=path.read_bytes()
        ).get_json()
        cold = asset["imported_chart"]["chart"]["model"]
        assert cold["dataset"] == initial
        assert [s["style"]["color"] for s in cold["series"]] == inks
        assert [s["style"]["marker"] for s in cold["series"]] == ["s", "o", "D"]


@pytest.mark.parametrize("old_panel", [False, True])
def test_origin_indexed_stack_keeps_row_labels_heights_and_palette_on_native_save(
    project, monkeypatch, old_panel
):
    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/gStackedCol.opju").read_bytes()
    render = originsave.origin_render

    def previous_reader(*args, **kwargs):
        parsed = render(*args, **kwargs)
        parsed[1]["model"]["axes"][0].pop("row_tick_labels")
        return parsed

    with monkeypatch.context() as mp:
        if old_panel:
            mp.setattr(originsave, "origin_render", previous_reader)
        original = client.post("/api/assets/import?name=columns.opju", data=source).get_json()
    panel = original["imported_chart"]
    chart = panel["chart"]
    data = copy.deepcopy(chart["model"]["dataset"]["columns"])
    data["Book1_A"][1] = 1.25
    data["Book1_B"][0] = 33
    table = worksheet_tsv(data)
    result = post_origin_binding(client, original["id"], chart, dataset_text=table)
    assert result.status_code == 200, result.get_json()
    chart = result.get_json()
    edits = panel["overrides"] + [
        dict(gid="axes_0.barseries_0", prop="facecolor", value="#327AC2"),
        dict(gid="axes_0.barseries_1", prop="bar_width", value=0.24),
        dict(gid="axes_0.barseries_4", prop="bar_width", value=0.28),
        dict(gid="axes_0.barseries_1", prop="bar_width", value=0.21),
    ]
    hot = _render(client, chart, edits, file=original["id"])
    assert _values(_element(hot, "axes_0.xticklabels_2"))["text"] == "1.25"
    saved = post_origin_copy(client, original["id"], panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    path = saved.get_json()
    output = read_origin_copy(path)
    reopened = client.post("/api/assets/import?name=copy.opju", data=output).get_json()
    cold = reopened["imported_chart"]
    model = cold["chart"]["model"]
    assert model["dataset"]["columns"] == data
    assert model["series"][0]["style"]["facecolor"] == "#327AC2"
    assert all(s["indexed_stack"]["span"] == 0.42 for s in model["series"])
    assert [s["style"] for s in model["series"][1:]] == [
        s["style"] for s in panel["chart"]["model"]["series"][1:]
    ]
    _, before = _png(client, chart, edits, file=original["id"], expected_size=None)
    _, after = _png(
        client, cold["chart"], cold["overrides"], file=reopened["id"], expected_size=None
    )
    assert before.size == after.size and before.tobytes() == after.tobytes()


@pytest.mark.parametrize("archived", [False, True])
def test_scaled_column_legend_previews_page_sizes_and_preserves_its_anchor(
    project, monkeypatch, archived
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gStackedCol.opju").read_bytes()
    gid = "axes_0.legend"

    def upload(blob):
        response = client.post("/api/assets/import?name=scaled.opju&page=Graph2", data=blob)
        assert response.status_code == 201, response.json
        page = response.json["imported_chart"]
        return response.json["id"], page

    read = originchart.import_view

    def previous_reader(*args, **kwargs):
        source, chart, overrides, omissions = read(*args, **kwargs)
        nominal = {
            "axes_0.xticks": 18,
            "axes_0.yticks": 18,
            "axes_0.xlabel": 22,
            "axes_0.ylabel": 22,
        }
        previous = [
            dict(p, value=nominal[p["gid"]])
            if p["gid"] in nominal and p["prop"] == "fontsize"
            else p
            for p in overrides
            if (p["gid"], p["prop"]) != ("axes_0.yticks", "fontfamily")
        ]
        return source, chart, previous, omissions

    with monkeypatch.context() as old:
        if archived:
            old.setattr(originchart, "import_view", previous_reader)
        file, panel = upload(raw)
    chart = panel["chart"]
    patches = list(panel["overrides"])
    view = _render(client, chart, patches, file=file)
    assert _values(_element(view, gid))["fontsize"] == 18.26
    # The 18 pt tick records and 22 pt title use the same 83% layer.
    for dim in "xy":
        assert _values(_element(view, f"axes_0.{dim}ticks"))["fontsize"] == (
            18 if archived else 14.94
        )
    assert _values(_element(view, "axes_0.xlabel"))["fontsize"] == (22 if archived else 18.26)
    # The six baselines in Viewer's EMF are 190 device units apart at 600 dpi.
    legend = ET.fromstring(view["svg"]).find(f".//*[@id='{gid}']")
    labels = legend.findall(f".//{NS}text")
    assert [label.text for label in labels] == ["g1"] * 3 + ["g2"] * 3
    assert [float(label.get("y")) for label in labels] == pytest.approx(
        [(1246 + i * 190) * 0.12 for i in range(6)], abs=2.5
    )
    patches.extend(
        [
            dict(gid=gid, prop="loc_frac", value=[0.58, 0.34]),
            dict(gid=gid, prop="fontsize", value=18),
            dict(gid=gid, prop="frame_linewidth", value=1.5),
        ]
    )

    def save():
        hot = _render(client, chart, patches, file=file)
        return hot, post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)

    if archived:
        patches.append(dict(gid="axes_0.xticks", prop="fontsize", value=16.6))
    else:
        patches.extend(
            [
                dict(gid="axes_0.xticks", prop="fontsize", value=16),
                dict(gid="axes_0.yticks", prop="fontsize", value=14),
                dict(gid="axes_0.xlabel", prop="fontsize", value=20),
            ]
        )
    _, preview = save()
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_axis_font"
    assert not list(m.project_export_dir().glob("*.opju"))
    proposed = preview.json["params"]["patches"]
    # The inspector displays 20.00, but the native percentage requires the full value.
    expected = (
        {
            ("axes_0.yticks", "fontfamily"): "Arial",
            ("axes_0.yticks", "fontsize"): 14.94,
            ("axes_0.xlabel", "fontsize"): 18.26,
            ("axes_0.ylabel", "fontsize"): 18.26,
        }
        if archived
        else {
            ("axes_0.xticks", "fontsize"): 15.77,
            ("axes_0.yticks", "fontsize"): 14.11,
            ("axes_0.xlabel", "fontsize"): 20.003,
        }
    )
    assert {(p["gid"], p["prop"]): p["value"] for p in proposed} == expected
    patches.extend(proposed)
    _, preview = save()
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_legend_size"
    assert not list(m.project_export_dir().glob("*.opju"))
    proposal = preview.json["params"]
    assert proposal["legend_scales"] == {gid: 0.83}
    assert {p["prop"]: p["value"] for p in proposal["patches"]} == {
        "fontsize": 18.26,
        "frame_linewidth": 1.50064,
    }
    patches.extend(proposal["patches"])
    hot, saved = save()
    assert saved.status_code == 201, saved.json
    copy_file, cold = upload(read_origin_copy(saved.json))
    after = _render(client, cold["chart"], cold["overrides"], file=copy_file)
    for patch in proposed:
        assert patch in cold["overrides"]
    if archived:
        assert _values(_element(after, "axes_0.xticks"))["fontsize"] == 16.6
    assert hot["svg"] == after["svg"]
    assert _element(after, gid)["anchor"] == pytest.approx([0.58, 0.34])
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]


def test_origin_grouped_quarters_keep_literal_rows_and_independent_brushes(project):
    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()

    open_page = partial(import_origin_page, client, "quarters.opju")

    def save(file, panel, chart, edits, view):
        response = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=view)
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        return open_page(read_origin_copy(result))

    def check_marks(view, fills, outlines, boxes):
        root = ET.fromstring(view["svg"])
        swatches = [
            p
            for p in root.findall(".//*[@id='axes_0.legend']//{*}path")
            if "fill-opacity:" in p.get("style", "")
        ]
        assert len(swatches) == 2
        for i in range(2):
            for row in range(4):
                bar = root.find(f".//*[@id='axes_0.barseries_{i}.bar_{row}']/{{*}}path")
                assert bar is not None
                x, y = zip(
                    *[
                        (float(a), float(b))
                        for a, b in re.findall(r"[ML] ([\d.-]+) ([\d.-]+)", bar.get("d"))
                    ],
                    strict=True,
                )
                left, top, right = boxes[i * 4 + row]
                assert [min(x), min(y), max(x), max(y)] == pytest.approx(
                    [v * 0.12 for v in (left, top, right, 4108)], abs=0.061
                )
                for obj in (bar, swatches[i]):
                    style = dict(
                        item.strip().split(": ", 1) for item in obj.get("style").split(";")
                    )
                    assert (style["fill"], style["stroke"]) == (fills[i], outlines[i])
                    assert float(style["fill-opacity"]) == pytest.approx(178 / 255, abs=1e-6)
                    assert float(style.get("stroke-opacity", 1)) == 1
        return [t.text for t in root.findall(".//{*}text")]

    file, panel = open_page(original)
    chart = panel["chart"]
    # Origin Viewer's EMF+ rectangles are at 600 dpi. Source and edited rectangles
    # were measured independently of the editor's row placement and pigment rules.
    original_boxes = [
        (1262, 1043, 1700),
        (2358, 1656, 2797),
        (3455, 1279, 3894),
        (4552, 902, 4991),
        (1700, 1279, 2139),
        (2797, 2222, 3236),
        (3894, 1091, 4333),
        (4991, 2222, 5429),
    ]
    baseline = _render(client, chart, panel["overrides"], file=file)
    texts = check_marks(baseline, ["#aeccf3", "#fabcbc"], ["#1a6fdf", "#f14040"], original_boxes)
    assert texts[:4] == ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter"]
    # Independent 600 dpi Viewer Copy Page coordinates for the frame, the
    # two EMF+ swatches and the baselines of the linked worksheet captions.
    page = ET.fromstring(baseline["svg"])
    legend = page.find(".//*[@id='axes_0.legend']")
    # Outline centres of the two swatches in Origin 2027's Arial export: its
    # 6 px outlines span 57-108 and 113-164.
    drawn = [(60, 105), (116, 161)]
    for index, (path, box) in enumerate(
        zip(
            legend.findall(f".//{NS}path"),
            [(4759, 203, 5881, 683), (4786, 230, 5192, 430), (4786, 457, 5192, 657)],
            strict=True,
        )
    ):
        coords = list(map(float, NUMBER.findall(path.get("d"))))
        xs, ys = coords[::2], coords[1::2]
        left, top, right, bottom = box
        assert min(xs) == pytest.approx(left * 0.12, abs=1.2)
        if index:
            assert on_reference_page(page, min(ys), max(ys)) == pytest.approx(
                drawn[index - 1], abs=2
            )
        else:
            assert [min(ys), max(ys)] == pytest.approx([top * 0.12, bottom * 0.12], abs=1.2)
        # A substituted font can change the right edge of the text frame.
        if index:
            assert max(xs) == pytest.approx(right * 0.12, abs=0.2)
    for text, caption, baseline_y in zip(
        legend.findall(f".//{NS}text"), ("Male", "Female"), (394, 621), strict=True
    ):
        assert text.text == caption
        assert float(text.get("x")) == pytest.approx(5246 * 0.12, abs=1)
        assert float(text.get("y")) == pytest.approx(baseline_y * 0.12, abs=1)
    props = _values(_element(baseline, "axes_0.legend"))
    assert props["frame_rounded"] is False and props["frame_linewidth"] == 0.5
    assert props["edgecolor"].lower() == "#000000"
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book1_A"] = ["001", "NaN", "第四季", "第四季"]
    columns["Book1_B"][2] = 0.55
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_0", prop="edgecolor", value="#458219"),
        dict(gid="axes_0.barseries_1", prop="facecolor", value="#804126"),
        dict(gid="axes_0.barseries_0", prop="bar_width", value=0.32),
        dict(gid="axes_0.legend", prop="fontsize", value=18),
        dict(gid="axes_0.legend", prop="loc_frac", value=[0.58, 0.34]),
        dict(gid="axes_0.legend", prop="edgecolor", value="#865719"),
        dict(gid="axes_0.legend", prop="facecolor", value="#FFF3E2"),
        dict(gid="axes_0.legend", prop="frame_linewidth", value=1.5),
    ]
    hot = _render(client, chart, edits, file=file)
    edited_boxes = [
        (1349, 1043, 1700),
        (2446, 1656, 2797),
        (3543, 1515, 3894),
        (4640, 902, 4991),
        (1700, 1279, 2051),
        (2797, 2222, 3148),
        (3894, 1091, 4245),
        (4991, 2222, 5342),
    ]
    inks = (["#bdd3ae", "#804126"], ["#458219", "#f14040"])
    assert check_marks(hot, *inks, edited_boxes)[:4] == columns["Book1_A"]
    file, panel = save(file, panel, chart, edits, hot)
    chart = panel["chart"]
    assert chart["model"]["dataset"]["columns"] == columns
    cold = _render(client, chart, panel["overrides"], file=file)
    assert check_marks(cold, *inks, edited_boxes)[:4] == columns["Book1_A"]
    assert cold["svg"] == hot["svg"]
    props = _values(_element(cold, "axes_0.legend"))
    assert props["facecolor"].lower() == "#fff3e2" and props["edgecolor"].lower() == "#865719"
    assert props["fontsize"] == 18 and props["frame_linewidth"] == 1.5
    assert _element(cold, "axes_0.legend")["anchor"] == pytest.approx([0.58, 0.34])
    first, second = (sr["style"] for sr in chart["model"]["series"])
    assert first["face_tint"] == 65 and second["facecolor"] == "#804126"
    # The first member remains linked after reopening. The second keeps its
    # independent fill when a later edit changes both native outline slots.
    edits = [
        *panel["overrides"],
        *(dict(gid=f"axes_0.barseries_{i}", prop="edgecolor", value="#0080ff") for i in range(2)),
    ]
    hot = _render(client, chart, edits, file=file)
    inks = (["#a5d2ff", "#804126"], ["#0080ff", "#0080ff"])
    check_marks(hot, *inks, edited_boxes)
    file, panel = save(file, panel, chart, edits, hot)
    check_marks(_render(client, panel["chart"], panel["overrides"], file=file), *inks, edited_boxes)


@pytest.mark.parametrize("archived_sparse_brush", [False, True])
def test_origin_dual_layer_patterned_stacks_reopen_shared_brush_and_independent_connectors(
    project, monkeypatch, archived_sparse_brush
):

    client, _ = project
    source = (
        Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackColLine.opju"
    ).read_bytes()

    if not archived_sparse_brush:
        monkeypatch.setenv("TAVOTTO_WORKERD", "0")
    upload = partial(import_origin_page, client, "dual.opju")

    def preview(file, chart, edits):
        reply = client.post(
            "/api/engine/preview_png", json=dict(id=file, chart=chart, patches=edits, w=800)
        )
        assert reply.status_code == 200, reply.get_json()
        return reply.data

    with monkeypatch.context() as legacy:
        if archived_sparse_brush:
            # Recreate the earlier model contract when the panel is first imported.
            read_brush = origingroupstyle.column_brush

            def sparse_brush(
                sid, owner, head, record, controller, face, pattern, style, owners, remember
            ):
                links = read_brush(
                    sid, owner, head, record, controller, face, pattern, style, owners, remember
                )
                style["hatch_spacing_pt"] = 11.76
                return links

            legacy.setattr(origingroupstyle, "column_brush", sparse_brush)
        file, panel = upload(source)
    selected_pattern = "\\" if archived_sparse_brush else "++"
    chart, edits = panel["chart"], panel["overrides"]
    axes = chart["model"]["axes"]
    assert [(ax["ylabel"], ax["ylim"]) for ax in axes] == [("column", [0, 60]), ("line", [0, 2.5])]
    assert axes[1]["y_axis_side"] == "right" and "shared_x_ranges" not in chart["model"]
    native = _render(client, chart, edits, file=file)
    if not archived_sparse_brush:
        # The HTTP round trip can sort the model before it reaches the worker.
        scaffold = originsave.origin_render(
            m._origin_host(), source, None, "Graph1", fields={}, layout={}
        )[-1]
        bar = _element(scaffold, "axes_0.barseries_0")
        patterns = next(f["options"] for f in bar["editable"] if f["prop"] == "hatch")
        assert patterns.index("--") < patterns.index("---")
        assert patterns.index("||") < patterns.index("|||")
    tree = ET.fromstring(native["svg"])
    # Viewer Copy Page gives the first bar of each stack and the red connector
    # in 600-dpi page coordinates. These endpoints come from its EMF records.
    for gid, expected in (
        ("axes_0.barseries_0.bar_0", (1335, 1700, 3669, 4108)),
        ("axes_0.barseries_2.bar_0", (1700, 2066, 3295, 4108)),
        ("axes_0.barseries_4.bar_0", (2066, 2432, 2412, 4108)),
    ):
        path = tree.find(f".//*[@id='{gid}']/{{*}}path")
        points = [
            tuple(map(float, xy)) for xy in re.findall(r"[ML] ([\d.-]+) ([\d.-]+)", path.get("d"))
        ]
        xs, ys = zip(*points, strict=True)
        assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx(
            [v * 0.12 for v in expected], abs=0.061
        )
    for index, origin, slope in ((2, (1702, 3297), -1), (4, (2068, 2414), 1)):
        bar = tree.find(f".//*[@id='axes_0.barseries_{index}.bar_0']/{{*}}path")
        identifier = re.search(r"fill: url\(#([^)]*)\)", bar.get("style"))[1]
        tile = tree.find(f".//{{*}}pattern[@id='{identifier}']")
        assert [float(tile.get(field)) for field in ("x", "y")] == pytest.approx(
            [v * 0.12 for v in origin], abs=0.07
        )
        assert float(tile.get("width")) == pytest.approx(98 * 0.12)
        for path in tile.findall("{*}path"):
            x1, y1, x2, y2 = map(float, NUMBER.findall(path.get("d")))
            assert (y2 - y1) / (x2 - x1) == pytest.approx(slope)
            assert float(path.get("stroke-width")) == 0.5
    line = tree.find(".//*[@id='axes_1.lines_0']/{*}path")
    assert [float(s) for s in NUMBER.findall(line.get("d"))] == pytest.approx(
        [0.12 * v for v in (1518, 1675, 2980, 1307, 4442, 1279)], abs=0.11
    )
    assert tree.find(".//*[@id='axes_1.barseries_0.bar_0']/{*}path") is None

    edits = [
        *edits,
        *(
            dict(gid=gid, prop=prop, value=value)
            for gid, prop, value in (
                ("axes_0.barseries_2", "facecolor", "#2295AA"),
                ("axes_0.barseries_0", "facecolor", "#888833"),
                ("axes_0.barseries_2", "facecolor", "#12AA55"),
                ("axes_0.barseries_3", "hatch", selected_pattern),
                ("axes_0.barseries_2", "hatch_linewidth", 1),
                ("axes_1.barseries_1", "visible", True),
                ("axes_1.lines_0", "color", "#329147"),
                ("axes_1.ylabel", "text", "Response"),
            )
        ),
    ]
    hot = _render(client, chart, edits, file=file)
    for i in (0, 2, 4):
        assert _values(_element(hot, f"axes_0.barseries_{i}"))["facecolor"].lower() == "#12aa55"
    for i in (2, 3):
        assert _values(_element(hot, f"axes_0.barseries_{i}"))["hatch"] == selected_pattern
    hot_svg = ET.fromstring(hot["svg"])
    painted = hot_svg.find(".//*[@id='axes_0.barseries_3.bar_0']/{*}path")
    brush = re.search(r"fill: url\(#([^)]*)\)", painted.get("style"))[1]
    tile = hot_svg.find(f".//{{*}}pattern[@id='{brush}']")
    if archived_sparse_brush:
        assert float(tile.get("width")) == pytest.approx(98 * 0.12)
    else:
        directions = set()
        for path in tile.findall("{*}path"):
            x1, y1, x2, y2 = map(float, NUMBER.findall(path.get("d")))
            directions.add((x1 == x2, y1 == y2))
            pen, gap = map(float, path.get("stroke-dasharray").split())
            assert pen == 1 and pen + gap == pytest.approx(47 * 0.12)
        assert directions == {(True, False), (False, True)}
    for i in range(3):
        assert _values(_element(hot, f"axes_1.barseries_{i}"))["visible"] is True
    image = preview(file, chart, edits)
    resp = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert resp.status_code == 201, resp.get_json()
    output = resp.get_json()
    copied = read_origin_copy(output)
    other, cold = upload(copied)
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert preview(other, cold["chart"], cold["overrides"]) == image


def test_straight_column_hatches_remain_continuous_between_the_edges(project):
    import numpy as np

    client, _ = project
    data = (Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackColLine.opju").read_bytes()
    asset = client.post("/api/assets/import?name=columns.opju", data=data).get_json()
    file, panel = asset["id"], asset["imported_chart"]
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_0", prop="hatch", value="--"),
        dict(gid="axes_0.barseries_2", prop="hatch", value="||"),
    ]
    rendered = _render(client, panel["chart"], edits, file=file)
    page = ET.fromstring(rendered["svg"])
    _, _, w, h = map(float, page.get("viewBox").split())
    image = _preview_on_white(client, file, panel["chart"], edits, width=1600)
    red = np.asarray(image)[:, :, 0]
    scale_x, scale_y = red.shape[1] / w, red.shape[0] / h
    for group, horizontal in ((0, True), (2, False)):
        bar = page.find(f".//*[@id='axes_0.barseries_{group}.bar_0']/{{*}}path")
        pts = np.array([float(n) for n in NUMBER.findall(bar.get("d"))]).reshape(-1, 2)
        # Transposing lets the same scan measure a vertical or horizontal stroke.
        channel, along, across = red, scale_x, scale_y
        if not horizontal:
            pts, channel, along, across = pts[:, ::-1], red.T, scale_y, scale_x
        left, top = pts.min(axis=0)
        right = pts[:, 0].max()
        section = slice(round(left * along) + 5, round(right * along) - 5)
        # The middle-density native brush has 47 dots between lines at 600 dpi.
        pitch = 47 * 72 / 600
        y = round((top + 0.25 + 2 * pitch) * across)
        background = channel[round(y + pitch * across / 2), section]
        stroke = channel[y - 1 : y + 2, section].min(axis=0)
        assert len(stroke) > 30
        assert int(background.min()) - int(stroke.max()) > 15
        assert np.ptp(stroke) <= 1


def test_removed_column_fill_or_outline_survives_the_source_opacity(project):
    client, _ = project
    data = (Path(__file__).parent / "fixtures/origin/originlab/BarStyle.opju").read_bytes()
    asset = client.post("/api/assets/import?name=columns.opju", data=data).get_json()
    file, panel = asset["id"], asset["imported_chart"]

    def styles(*edits):
        rendered = _render(client, panel["chart"], [*panel["overrides"], *edits], file=file)
        page = ET.fromstring(rendered["svg"])
        result = []
        for index in range(2):
            path = page.find(f".//*[@id='axes_0.barseries_0.bar_{index}']/{{*}}path")
            result.append(dict(item.split(": ") for item in path.get("style").split("; ")))
        return result

    source = styles()
    assert source[0]["fill"] != "none" and float(source[0]["fill-opacity"]) < 1
    for gid in ("axes_0.barseries_0", "axes_0.barseries_0.bar_0"):
        whole = gid.endswith("barseries_0")
        for index, style in enumerate(styles(dict(gid=gid, prop="facecolor", value="none"))):
            # An SVG path without a fill declaration paints black.
            expected = "none" if whole or index == 0 else source[index]["fill"]
            assert style.get("fill") == expected
        for index, style in enumerate(styles(dict(gid=gid, prop="edgecolor", value="none"))):
            assert style["fill"] == source[index]["fill"]
            assert ("stroke" not in style) == (whole or index == 0)


@pytest.mark.parametrize("archived", [False, True])
def test_origin_cluster_width_uses_the_edited_worksheet_spacing(project, monkeypatch, archived):

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/XOffsetSym.opju"

    def upload(raw):
        reply = client.post("/api/assets/import?name=width.opju", data=raw)
        assert reply.status_code == 201, reply.get_json()
        return reply.get_json()

    with monkeypatch.context() as earlier:
        if archived:
            read_stacks = origingroupstyle.indexed_columns

            def before_width_steps(*args, **kwargs):
                stacks, paints = read_stacks(*args, **kwargs)
                for stack in stacks:
                    stack.pop("span_steps")
                return stacks, paints

            earlier.setattr(origingroupstyle, "indexed_columns", before_width_steps)
        asset = upload(source.read_bytes())
    panel = asset["imported_chart"]
    file, chart = asset["id"], panel["chart"]
    model = chart["model"]
    columns = copy.deepcopy(model["dataset"]["columns"])
    columns["Book1_A"][0] = 12.12
    dataset = worksheet_tsv(columns)
    reply = post_origin_binding(client, file, chart, dataset_text=dataset)
    assert reply.status_code == 200, reply.get_json()
    chart = reply.get_json()
    # The mean interval is 0.94. Three adjacent groups share its 5000 steps.
    # Older panels retain continuous edits; their exactly representable widths still save.
    patches = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_0", prop="bar_width", value=0.15),
        dict(gid="axes_0.barseries_2", prop="bar_width", value=0.188 if archived else 0.22),
    ]
    hot = _render(client, chart, patches, file=file)
    response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    output = response.get_json()
    reopened = upload(read_origin_copy(output))
    cold = reopened["imported_chart"]["chart"]["model"]
    assert cold["dataset"]["columns"] == columns
    stacks = [s["indexed_stack"] for s in cold["series"] if "indexed_stack" in s]
    assert len(stacks) == 3
    assert all(
        s["span_steps"] == 5000 and s["span"] == (3000 if archived else 3511) / 5000 for s in stacks
    )


def test_origin_connected_columns_keep_markers_lines_and_errors_at_the_edited_bar_tops(project):
    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/ColumnLine.opju"

    open_project = partial(import_origin_page, client, "weekly.opju")

    def points(path):
        return [
            (float(x), float(y)) for x, y in re.findall(r"[ML] ([\d.-]+) ([\d.-]+)", path.get("d"))
        ]

    def check_view(view, expected, error_inks, widths, marker_size):
        root = ET.fromstring(view["svg"])
        manifest = view["manifest"]["elements"]
        bars, lines, errors = (
            [element for element in manifest if element["role"] == role]
            for role in ("bar_series", "line", "errorbar")
        )
        assert len(bars) == len(lines) == len(errors) == 2
        for bar, line, interval, native, ink, pen in zip(
            bars, lines, errors, expected, error_inks, widths, strict=True
        ):
            path = root.find(f".//*[@id='{line['gid']}']/{{*}}path")
            centres = points(path)
            use = root.findall(f".//*[@id='{line['gid']}']//{{*}}use")
            markers = [(float(mark.get("x")), float(mark.get("y"))) for mark in use]
            column_tops = []
            for row in range(4):
                shape = root.find(f".//*[@id='{bar['gid']}.bar_{row}']/{{*}}path")
                xs, ys = zip(*points(shape), strict=True)
                column_tops.append(((min(xs) + max(xs)) / 2, min(ys)))
            column_tops.sort(key=lambda point: point[0])
            for reference, centre, marker, top in zip(
                native, centres, markers, column_tops, strict=True
            ):
                # The independent reference is Origin Viewer's 600-dpi EMF+ path.
                wanted = [unit * 0.12 for unit in reference]
                for pair in (centre, marker, top):
                    assert pair == pytest.approx(wanted, abs=0.061)
            lines_before_errors = [
                n.get("id")
                for n in root.iter()
                if n.get("id") in (line["gid"], interval["gid"] + ".members_3")
            ]
            assert lines_before_errors == [line["gid"], interval["gid"] + ".members_3"]
            pen_fields = _values(interval)
            assert pen_fields["color"].lower() == ink
            assert pen_fields["cap_thickness"] == pen_fields["linewidth"] == pen
            assert _values(line)["markersize"] == marker_size
            segments = root.findall(f".//*[@id='{interval['gid']}.members_3']/{{*}}path")
            assert len(segments) == 8
            for segment in segments:
                assert f"stroke: {ink}" in segment.get("style")
            for lower, upper in zip(segments[::2], segments[1::2], strict=True):
                inside = (points(lower)[0], points(upper)[0])
                # Origin Viewer 10.4 Copy Page at 600 dpi: a 10 pt square
                # leaves 80 units between the arms, a circle leaves 90.
                shape = _values(line)["marker"]
                gap = {"s": 80, "o": 90}[shape] * 72 / 600 * (marker_size / 10)
                assert abs(inside[0][1] - inside[1][1]) == pytest.approx(gap, abs=0.001)
        return [n.text for n in root.findall(".//{*}text")]

    file, panel = open_project(source.read_bytes())
    chart = panel["chart"]
    baseline = panel["overrides"]
    original = _render(client, chart, baseline, file=file)
    source_centres = [
        [(1157, 1309), (2192, 1082), (3227, 1172), (4262, 1172)],
        [(1519, 1564), (2554, 1544), (3589, 1236), (4624, 1201)],
    ]
    assert check_view(original, source_centres, ["#f14040", "#1a6fdf"], [0.5, 0.5], 10)[:4] == [
        "Week1",
        "Week2",
        "Week4",
        "Week6",
    ]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book1_A"] = ["第3周", "001", "第3周", "Week6"]
    columns["Book1_B"][1] = 70
    columns["Book1_C"][1] = 4
    columns["Book1_D"][2] = 59.5
    table = worksheet_tsv(columns)
    response = post_origin_binding(client, file, chart, dataset_text=table)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    edits = [
        *baseline,
        *(
            dict(gid="axes_0." + gid, prop=prop, value=value)
            for gid, prop, value in [
                ("barseries_0", "bar_width", 0.27),
                ("barseries_0", "edgecolor", "#458219"),
                ("barseries_1", "facecolor", "#AA907F"),
                ("lines_1", "color", "#514D99"),
                ("lines_0", "marker", "o"),
                ("errorbar_3", "color", "#712645"),
                ("errorbar_3", "capsize", 12),
                ("lines_0", "linewidth", 2.5),
                ("lines_1", "linewidth", 3),
                ("lines_0", "linewidth", 3.5),
                ("lines_1", "markersize", 14),
                ("lines_0", "markerfacecolor", "#8a7215"),
                ("errorbar_2", "cap_thickness", 1.5),
            ]
        ),
    ]
    hot = _render(client, chart, edits, file=file)
    target = [
        [(1199, 1309), (1199, 1172), (2233, 1044), (3268, 1172)],
        [(1478, 1564), (1478, 1349), (2513, 1544), (3548, 1201)],
    ]
    check = (target, ["#458219", "#712645"], [1.5, 0.5], 14)
    assert check_view(hot, *check)[:3] == ["第3周", "001", "Week6"]
    saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    file, panel = open_project(read_origin_copy(result))
    reopened = panel["chart"]
    assert reopened["model"]["dataset"]["columns"] == columns
    series = {s["id"]: s for s in reopened["model"]["series"]}
    assert series["plot3"]["bar_anchor"] == {
        "series": "plot1",
        "color": "edge",
        "marker_edge": "top1",
    }
    assert "color" not in series["plot4"]["bar_anchor"]
    assert series["top1"]["style"]["linewidth"] == 3.5
    assert series["top2"]["style_sources"]["linewidth"] == "top1"
    assert series["top2"]["style"]["color"].lower() == "#514d99"
    assert check_view(_render(client, reopened, panel["overrides"], file=file), *check)[:3] == [
        "第3周",
        "001",
        "Week6",
    ]


def test_origin_error_caps_inside_markers_and_zero_magnitudes(project):
    from tavotto.engine import originchart, originworksheet, originwrite

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/ColumnLine.opju").read_bytes()
    _, _, records, _ = originchart.select_page(source, None)
    change = originworksheet._rewrite_column(source, records["Book1_C"], {0: 0.4, 1: 0, 2: 2})
    raw = originwrite._assemble(source, dict([change]))
    opened = client.post("/api/assets/import?name=short-errors.opju", data=raw)
    assert opened.status_code == 201, opened.get_json()
    asset = opened.get_json()
    panel = asset["imported_chart"]
    view = _render(client, panel["chart"], panel["overrides"], file=asset["id"])
    root = ET.fromstring(view["svg"])
    interval = next(e["gid"] for e in view["manifest"]["elements"] if e["role"] == "errorbar")
    stems = root.findall(f".//*[@id='{interval}.members_3']/{{*}}path")
    assert len(stems) == 6
    for side in (1, 2):
        caps = root.findall(f".//*[@id='{interval}.members_{side}']//{{*}}use")
        assert len(caps) == 3
        assert all(abs(float(mark.get("x")) - 2192 * 0.12) > 0.5 for mark in caps)
    # In the controlled native page the two visible ends sit INSIDE the square.
    # Viewer draws from the marker edge back to each cap. A zero error draws neither.
    ranges = sorted(
        (
            [float(y) for _, y in re.findall(r"[ML] ([\d.-]+) ([\d.-]+)", p.get("d"))]
            for p in stems[:2]
        )
    )
    for (edge, tip), (native_edge, native_tip) in zip(
        ranges, [(1269, 1297), (1349, 1320)], strict=True
    ):
        assert edge == pytest.approx(native_edge * 0.12, abs=0.061)
        assert tip == pytest.approx(native_tip * 0.12, abs=0.061)


def test_horizontal_ranges_keep_native_categories_strokes_and_worksheet_edits(project):

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/BarStick.opju"
    original = fixture.read_bytes()

    upload = partial(import_origin_page, client, "BarStick.opju")

    def verify(view, xs, limits, category):
        root = ET.fromstring(view["svg"])
        boxes = root.find(".//*[@id='axes_0.fill_0']").findall("{*}path")
        assert len(boxes) == 5
        # Origin keeps drawing major marks above the last category, without text.
        tick_groups = [el for el in root.iter() if re.fullmatch(r"ytick_\d+", el.get("id", ""))]
        assert len(tick_groups) == int(limits[1])
        assert [node.text for node in root.findall(".//*[@id='axes_0.yticklabels_1']/{*}text")] == [
            category
        ]
        # Native EMF records are in 600 dpi page units. These bounds are the
        # actual layer rectangle in the reference, before and after changing Y.
        left, top, right, bottom = [v * 0.12 for v in (1406, 394, 5917, 4261)]
        for i, key in enumerate(("A", "B", "C", "D", "E"), 1):
            path = root.find(f".//*[@id='axes_0.lines_{i - 1}']/{{*}}path")
            strokes = path.get("d").strip().split("M")[1:]
            assert len(strokes) == 87
            for stroke, x in zip(strokes, xs["Book1_" + key], strict=True):
                assert stroke.count("L") == 1
                x1, y1, x2, y2 = map(float, NUMBER.findall(stroke))
                x_pt = left + (x - 2.7) * (right - left) / 1.6
                bottom_pt = bottom - (i - 0.2 - limits[0]) * (bottom - top) / (
                    limits[1] - limits[0]
                )
                top_pt = bottom - (i + 0.2 - limits[0]) * (bottom - top) / (limits[1] - limits[0])
                assert [x1, y1, x2, y2] == pytest.approx([x_pt, bottom_pt, x_pt, top_pt], abs=1e-5)

    asset, page = upload(original)
    chart = page["chart"]
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    verify(_render(client, chart, page["overrides"], file=asset), cols, [0.5, 5.5], "Midwest")
    cols["Book1_A"][26] = 3.025  # The original native bin contains zero observations.
    table = worksheet_tsv(cols, pad=True)
    response = post_origin_binding(client, asset, chart, dataset_text=table)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    patch = page["overrides"] + [
        {"gid": "axes_0.yticklabels_1", "prop": "text", "value": "Central Region"},
        {"gid": "axes_0.lines_2", "prop": "color", "value": "#833199"},
        {"gid": "axes_0.fill_0", "prop": "facecolor", "value": "#f17e30"},
        {"gid": "axes_0.lines_3", "prop": "linewidth", "value": 2.0},
        {"gid": "axes_0", "prop": "ylim", "value": [0.5, 7.5]},
    ]
    hot = _render(client, chart, patch, file=asset)
    verify(hot, cols, [0.5, 7.5], "Central Region")
    response = post_origin_copy(client, asset, page, chart=chart, patches=patch, render=hot)
    assert response.status_code == 201, response.get_json()
    stamp = response.get_json()
    saved = read_origin_copy(stamp)
    asset, reopened = upload(saved)
    cold = _render(client, reopened["chart"], reopened["overrides"], file=asset)
    verify(cold, reopened["chart"]["model"]["dataset"]["columns"], [0.5, 7.5], "Central Region")
    assert reopened["chart"]["model"]["dataset"]["columns"] == cols
    _, _, records = opju.read_graphs(saved)
    assert opju.worksheet_labels(saved, records["Book1_B"].labels)[1] == "Central Region"
    assert fixture.read_bytes() == original


def test_origin_signed_columns_follow_worksheet_and_native_colour_classes(project):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/PosNegBar.opju"
    original = fixture.read_bytes()

    upload = partial(import_origin_page, client, "PosNegBar.opju", statuses=(200, 201))

    def check(render, heights, colours, title, tick_size, *, edited=False):
        root = ET.fromstring(render["svg"])
        # Native Viewer strokes use the opposite axis scale. The bottom
        # tick arms stay at the frame even when its own stroke is suppressed.
        assert len(root.findall(".//*[@id='axes_0.spine_bottom']/{*}path")) == (2 if edited else 0)
        paths = root.findall(".//*[@id='axes_0.spine_top']/{*}path")
        assert len(paths) == 2
        zero_y = 68.64 + 424.32 * (3 / 5 if edited else 0.5)
        assert list(map(float, NUMBER.findall(paths[1].get("d")))) == pytest.approx(
            [108, zero_y, 972, zero_y]
        )
        assert paths[0].get("style") == paths[1].get("style")
        for dim, width in (("x", 2.4), ("y", 2)):
            marks = [
                group
                for group in root.iter()
                if re.fullmatch(dim + r"tick_\d+", group.get("id", ""))
            ]
            uses = [mark for group in marks for mark in group.findall(".//{*}use")]
            assert uses
            assert all(
                f"stroke-width: {width if edited else 1.5}" in mark.get("style") for mark in uses
            )
        fills = []
        for i, height in enumerate(heights):
            path = root.find(f".//*[@id='axes_0.barseries_0.bar_{i}']/{{*}}path")
            if height == 0:
                assert path is None
            else:
                expected = colours["positive" if height > 0 else "negative"]
                assert f"fill: {expected.lower()}" in path.get("style")
                fills.append(expected)
        assert set(fills) == set(colours.values())
        assert root.find(".//*[@id='fig.texts_0']/{*}text").text == title
        ylabels = [el for el in root.iter() if ".yticklabels_" in el.get("id", "")]
        by_x = {}
        for group in ylabels:
            el = group.find("{*}text")
            if el is not None:
                assert f"font-size: {tick_size}px" in el.get("style")
                if edited:
                    assert "font-style: italic" in el.get("style")
                by_x.setdefault(el.get("x"), []).append(el.text)
        assert len(by_x) == 2
        labels = ["-2", "-1", "0", "1", "2"] + (["3"] if edited else [])
        assert list(by_x.values()) == [labels] * 2

    asset, page = upload(original)
    chart, patches = page["chart"], page["overrides"]
    model = chart["model"]
    assert model["axes"][0]["zero_lines"] == ["x"]
    assert model["axes"][0]["mirrored_tick_labels"] == ["y"]
    colours = model["series"][0]["signed_fill"]
    assert {k: v.lower() for k, v in colours.items()} == {
        "positive": "#cb181d",
        "negative": "#2171b5",
    }
    cols = copy.deepcopy(model["dataset"]["columns"])
    assert len(cols["Book1_B"]) == 32
    check(_render(client, chart, patches, file=asset), cols["Book1_B"], colours, "B", 18)
    cols["Book1_B"][0:3] = [1.65, -0.75, 0]
    table = worksheet_tsv(cols)
    response = post_origin_binding(client, asset, chart, dataset_text=table)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    colours = {"positive": "#df8728", "negative": "#744498"}
    patches = patches + [
        dict(gid="axes_0.barseries_0.bar_0", prop="facecolor", value=colours["positive"]),
        dict(gid="axes_0.barseries_0.bar_1", prop="facecolor", value=colours["negative"]),
        dict(gid="axes_0.yticks", prop="fontsize", value=21),
        dict(gid="axes_0.yticks", prop="style", value="italic"),
        dict(gid="axes_0.xticks", prop="width", value=2.4),
        dict(gid="axes_0.yticks", prop="width", value=2),
        dict(gid="axes_0.yticks", prop="minor_length", value=2),
        dict(gid="axes_0", prop="spine_bottom", value=True),
        dict(gid="axes_0", prop="spine_top_color", value="#547671"),
        dict(gid="axes_0", prop="ylim", value=[-2, 3]),
        dict(gid="axes_0", prop="xlim", value=[-5, 35]),
        dict(gid="fig.texts_0", prop="text", value="Signed response"),
    ]
    hot = _render(client, chart, patches, file=asset)
    check(hot, cols["Book1_B"], colours, "Signed response", 21, edited=True)
    response = post_origin_copy(client, asset, page, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    copy_info = response.get_json()
    saved = read_origin_copy(copy_info)
    asset, reopened = upload(saved)
    assert reopened["chart"]["model"]["dataset"]["columns"] == cols
    assert reopened["chart"]["model"]["axes"][0]["xlim"] == [-5, 35]
    assert reopened["chart"]["model"]["axes"][0]["tick_marks"]["y_minor"]["length"] == 2
    check(
        _render(client, reopened["chart"], reopened["overrides"], file=asset),
        cols["Book1_B"],
        colours,
        "Signed response",
        21,
        edited=True,
    )
    assert fixture.read_bytes() == original


def test_horizontal_bars_keep_the_worksheet_and_one_gradient_for_bars_and_legend(project):
    from tavotto.engine import chartrecipe

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gradbars.opju").read_bytes()
    gid = "axes_0.barseries_0"

    open_page = partial(import_origin_page, client, "bars.opju")

    def measure(file, chart, patches, native_swatch, drawn=None):
        result = _render(client, chart, patches, file=file)
        root = ET.fromstring(result["svg"])
        model = chart["model"]
        series = model["series"][0]
        assert series["orientation"] == "horizontal"
        assert model["axes"][0]["y_category_column"] == series["y"]
        cols = model["dataset"]["columns"]
        labels = [el.text for el in root.findall(".//{*}text")]
        assert all(label in labels for label in [*cols[series["y"]], "India"])
        expected = chartrecipe.chart_fingerprints(model, {"series:plot1": {"primary_gid": gid}})
        assert {e["part"]: e["digest"] for e in expected} == _element(result, gid)[
            "data_fingerprint"
        ]["parts"]
        tables = []
        lengths = cols[series["x"]]
        span = max(0, *lengths) - min(0, *lengths)
        for i, value in enumerate([*lengths, span]):
            name = f"{gid}.bar_{i}" if i < len(lengths) else "tv-gradient-swatch-main-0"
            path = root.find(f".//*[@id='{name}']/{{*}}path")
            if i == len(lengths):
                corners = list(map(float, NUMBER.findall(path.get("d"))))
                box = [min(corners[::2]), min(corners[1::2]), max(corners[::2]), max(corners[1::2])]
                # Centre lines in the EMF exported by the official Viewer, in 600-dpi page units.
                left, top, right, bottom = native_swatch
                assert box[::2] == pytest.approx([left * 0.12, right * 0.12], abs=0.45)
                if drawn:  # Origin 2027's own Arial export of the page.
                    assert on_reference_page(root, *box[1::2]) == pytest.approx(drawn, abs=1.5)
                else:
                    assert box[1::2] == pytest.approx(
                        [v * 0.12 for v in as_drawn_sample(top, bottom)], abs=0.45
                    )
            gradient_id = re.search(r"fill: url\(#([^)]+)\)", path.get("style"))[1]
            g = root.find(f".//*[@id='{gradient_id}']")
            dx = float(g.get("x2")) - float(g.get("x1"))
            dy = float(g.get("y2")) - float(g.get("y1"))
            # Origin's own preview of this page runs the ramp along the value axis only.
            assert dy == 0
            assert dx == pytest.approx(span / abs(value))
            tables.append(g.get("{http://www.w3.org/1999/xlink}href")[1:])
        assert len(set(tables)) == 1
        stops = root.find(f".//*[@id='{tables[0]}']")
        return result, [el.get("stop-color").lower() for el in stops]

    file, panel = open_page(raw)
    chart = panel["chart"]
    _, original = measure(file, chart, panel["overrides"], (4786, 230, 5192, 430), drawn=(60, 104))
    assert len(original) == 256 and original[0] == "#fde724" and original[-1] == "#440154"
    cols = copy.deepcopy(chart["model"]["dataset"]["columns"])
    cols["Book1_A"][0] = "FY 2001"
    cols["Book1_B"][-1] = 750
    table = worksheet_tsv(cols)
    bind = post_origin_binding(client, file, chart, dataset_text=table)
    assert bind.status_code == 200, bind.get_json()
    chart = bind.get_json()
    patches = [
        *panel["overrides"],
        dict(gid="axes_0.legend", prop="fontsize", value=32),
        dict(gid=gid, prop="linewidth", value=2),
        dict(gid=gid, prop="bar_thickness", value=0.5),
        dict(gid=gid, prop="facecolor", value="#ff0088"),
    ]
    enlarged = (4796, 240, 5384, 531)
    hot, colors = measure(file, chart, patches, enlarged)
    assert colors == ["#ff0088", *original[1:]]
    save = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert save.status_code == 201, save.get_json()
    saved = save.get_json()
    reopened, cold = open_page(read_origin_copy(saved))
    model = cold["chart"]["model"]
    assert model["dataset"]["columns"] == cols
    assert model["series"][0]["style"]["bar_width"] == 0.5
    assert model["series"][0]["style"]["linewidth"] == 2
    assert measure(reopened, cold["chart"], cold["overrides"], enlarged)[1] == colors


def test_floating_levels_follow_both_columns_and_keep_end_labels_on_reopen(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/EnergyDiagram.opju").read_bytes()
    bar = "axes_0.barseries_0"
    line = "axes_0.lines_0"

    open_page = partial(import_origin_page, client, "levels.opju")

    def geometry(file, chart, patches, native, baselines, names):
        hot = _render(client, chart, patches, file=file)
        root = ET.fromstring(hot["svg"])
        dimensions = list(map(float, root.get("viewBox").split()))[2:]
        assert dimensions == pytest.approx([6048 * 0.12, 4387 * 0.12])
        xlabel = root.find(".//*[@id='axes_0.xlabel']/{*}text")
        assert xlabel.text == "Reaction Coordinate"
        assert float(xlabel.get("y")) == pytest.approx(4088 * 0.12, abs=0.6)
        anchors = []
        for row, ((left, right, start, end), baseline, name) in enumerate(
            zip(native, baselines, names, strict=True)
        ):
            outline = root.find(f".//*[@id='{bar}.bar_{row}']/{{*}}path")
            coords = list(map(float, NUMBER.findall(outline.get("d"))))
            assert [
                min(coords[::2]),
                max(coords[::2]),
                min(coords[1::2]),
                max(coords[1::2]),
            ] == pytest.approx(
                [q * 0.12 for q in (left, right, min(start, end), max(start, end))], abs=0.2
            )
            text = root.find(f".//*[@id='fig.texts_{row}']/{{*}}text")
            assert "Times New Roman" in text.get("style")
            assert text.text == name
            assert float(text.get("x")) == pytest.approx((left + right) * 0.06, abs=0.2)
            assert float(text.get("y")) == pytest.approx(baseline * 0.12, abs=0.2)
            anchors.append((left, right, end))
        path = root.find(f".//*[@id='{line}']/{{*}}path")
        pen = path.get("style")
        if chart["model"]["series"][1]["style"]["linestyle"] == "--" and not any(
            p["gid"] == line and p["prop"] == "linestyle" for p in patches
        ):
            assert "stroke-dasharray: 4.5,6" in pen and "stroke-linecap: round" in pen
        else:
            assert "stroke-dasharray" not in pen and "stroke: #007755" in pen
        points = list(map(float, NUMBER.findall(path.get("d"))))
        expected = [
            q * 0.12
            for (_, right, y0), (left, _, y1) in zip(anchors, anchors[1:])
            for q in (right, y0, left, y1)
        ]
        assert points == pytest.approx(expected, abs=0.2)
        assert root.find(".//*[@id='xtick_1']") is not None
        assert not any("xticklabels" in el["gid"] for el in hot["manifest"]["elements"])
        return hot

    file, panel = open_page(raw)
    chart = panel["chart"]
    # Centre lines, ends, and caption baselines from Windows Origin Viewer's
    # original and edited EMFs, in 600-dpi page units. Lower and upper are
    # worksheet roles. They can coincide or cross.
    original = [
        (999, 1771, 1921, 1921),
        (1964, 2736, 2387, 2387),
        (2929, 3701, 3318, 3318),
        (3894, 4666, 1223, 1223),
        (4859, 5631, 1689, 1689),
    ]
    edited = [
        (1096, 1675, 1921, 1921),
        (2061, 2640, 2759, 1642),
        (3267, 3846, 3318, 3318),
        (3990, 4569, 1223, 1223),
        (4955, 5534, 1689, 1689),
    ]
    model = chart["model"]
    columns = copy.deepcopy(model["dataset"]["columns"])
    xs, starts, ends, captions = (f"Book1_{letter}@2" for letter in "ABCD")
    series, connector = model["series"]
    assert (series["x"], series["baseline_column"], series["y"]) == (xs, starts, ends)
    assert connector["bar_anchor"] == dict(series=series["id"], gaps=True)
    assert [caption["data_anchor"] for caption in model["texts"]] == [
        dict(axes="axis", row=i, x_column=xs, y_column=ends, text_column=captions) for i in range(5)
    ]
    geometry(
        file, chart, panel["overrides"], original, [1831, 2297, 3228, 1133, 1599], columns[captions]
    )
    columns[xs][2], columns[starts][1], columns[ends][1], columns[captions][1] = (
        3.25,
        -18,
        6,
        "Intermediate",
    )
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches = [
        *panel["overrides"],
        dict(gid=bar, prop="linewidth", value=3),
        dict(gid=bar, prop="bar_width", value=0.6),
        dict(gid=bar, prop="facecolor", value="#f0d891"),
        dict(gid=bar, prop="edgecolor", value="#993366"),
        dict(gid=line, prop="color", value="#007755"),
        dict(gid=line, prop="linewidth", value=2),
        dict(gid=line, prop="linestyle", value="-"),
    ]
    ys = [1831, 1552, 3228, 1133, 1599]
    hot = geometry(file, chart, patches, edited, ys, columns[captions])
    saved = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    again, reopened = open_page(read_origin_copy(receipt))
    assert reopened["chart"]["model"]["dataset"]["columns"] == columns
    assert reopened["chart"]["model"]["series"][1]["style"] == dict(
        color="#007755", linewidth=2, linestyle="-"
    )
    geometry(again, reopened["chart"], reopened["overrides"], edited, ys, columns[captions])


def test_double_y_stacks_keep_native_ordinates_legends_and_worksheet_links(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/2Ys_StackedCol.opju").read_bytes()

    upload = partial(import_origin_page, client, "two-scales.opju")

    def geometry(rendered, boxes, right_ticks, right_ink, minor_count):
        root = ET.fromstring(rendered["svg"])
        assert list(map(float, root.get("viewBox").split()[2:])) == pytest.approx([738.96, 456.36])
        for (axis, container), box in zip(((0, 0), (1, 0), (0, 1), (1, 1)), boxes, strict=True):
            gid = f"axes_{axis}.barseries_{container}"
            bars = root.findall(f".//*[@id='{gid}']/{{*}}g")
            assert len(bars) == 10
            path = root.find(f".//*[@id='{gid}.bar_0']/{{*}}path")
            coords = list(map(float, NUMBER.findall(path.get("d"))))
            assert [
                min(coords[::2]),
                max(coords[::2]),
                min(coords[1::2]),
                max(coords[1::2]),
            ] == pytest.approx([value * 0.12 for value in box], abs=0.12)
            if (axis, container) == (1, 0):
                assert "fill: " + right_ink in path.get("style")
        right = root.find(".//*[@id='axes_1']")
        assert [t.text for t in right.iter(NS + "text")] == [*right_ticks, "y2"]
        title = root.find(".//*[@id='axes_1.ylabel']/{*}text")
        assert title.get("transform").startswith("rotate(-270 ")
        assert float(title.get("x")) == pytest.approx(625.56, abs=0.75)
        marks = [g for g in right.iter() if g.get("id", "").startswith("ytick_")]
        assert len(marks) == len(right_ticks) + minor_count
        assert _values(_element(rendered, "axes_0.legend"))["frameon"] is False
        assert [t.text for t in root.find(".//*[@id='axes_0.legend']").iter(NS + "text")] == [
            "y1",
            "y2",
        ]

    file, panel = upload(raw)
    chart = panel["chart"]
    model = chart["model"]
    left, right = model["axes"]
    assert right["right_y_of"] == left["id"]
    assert left["ylim"] == [0, 32500] and right["ylim"] == [0, 2.2]
    assert [(s["y"], s["axes"]) for s in model["series"]] == [
        ("Book1_B", "axis"),
        ("Book1_C", "right"),
        ("Book1_D", "axis"),
        ("Book1_E", "right"),
    ]
    # Rectangles from the original and edited OPJU, each independently opened
    # in Origin Viewer's Windows build. Its EMF uses 600 units per inch.
    original = [
        (1162, 1312, 2805, 3175),
        (1312, 1462, 2533, 3175),
        (1162, 1312, 2418, 2805),
        (1312, 1462, 1825, 2533),
    ]
    edited = [
        (1200, 1312, 2805, 3175),
        (1312, 1425, 2310, 3010),
        (1200, 1312, 2418, 2805),
        (1312, 1425, 1865, 2310),
    ]
    geometry(
        _render(client, chart, panel["overrides"], file=file),
        original,
        [f"{i / 5:.1f}" for i in range(12)],
        "#93b7db",
        11,
    )
    # A range-only edit crosses the native 20-interval threshold. The left
    # ordinate and the saved increment remain independent of the effective ticks.
    wider = _render(
        client,
        chart,
        [*panel["overrides"], dict(gid="axes_1", prop="ylim", value=[0, 4.4])],
        file=file,
    )
    geometry(
        wider,
        [original[0], (1312, 1462, 2854, 3175), original[2], (1312, 1462, 2500, 2854)],
        [f"{i / 2:.1f}" for i in range(9)],
        "#93b7db",
        9,
    )
    # The saved major interval remains 0.2. The nine visible major ticks are
    # 0.5 apart, so the single intervening mark is 0.25 from either neighbour.
    right_values = _values(_element(wider, "axes_1.yticks"))
    assert right_values["major_step"] == 0.2
    assert right_values["minor_step"] == 0.25

    columns = copy.deepcopy(model["dataset"]["columns"])
    columns["Book1_C"][0] = 0.85
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches = [
        *panel["overrides"],
        dict(gid="axes_1", prop="ylim", value=[-0.2, 3.3]),
        dict(gid="axes_1.yticks", prop="major_step", value=0.5),
        dict(gid="axes_1.barseries_0", prop="facecolor", value="#619a76"),
        dict(gid="axes_0.barseries_0", prop="bar_width", value=0.3),
    ]
    hot = _render(client, chart, patches, file=file)
    tick_text = [f"{i / 2:.1f}" for i in range(7)]
    geometry(hot, edited, tick_text, "#619a76", 7)
    saved = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    again, cold = upload(read_origin_copy(receipt))
    assert cold["chart"]["model"]["axes"][1]["ylim"] == [-0.2, 3.3]
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    geometry(
        _render(client, cold["chart"], cold["overrides"], file=again),
        edited,
        tick_text,
        "#619a76",
        7,
    )

    legend_edits = dict(
        frameon=True, facecolor="#11bb00", edgecolor="#ff0033", frame_linewidth=2, fontsize=24
    )
    patches = [
        *cold["overrides"],
        *(dict(gid="axes_0.legend", prop=k, value=v) for k, v in legend_edits.items()),
    ]
    hot = _render(client, cold["chart"], patches, file=again)
    legend = ET.fromstring(hot["svg"]).find(".//*[@id='axes_0.legend']")
    swatches = legend.findall(".//{*}path")[1:]
    native_boxes = [(5370, 5722, 390, 564), (5370, 5722, 635, 809)]
    for swatch, box in zip(swatches, native_boxes, strict=True):
        coords = list(map(float, NUMBER.findall(swatch.get("d"))))
        native = (*box[:2], *as_drawn_sample(*box[2:]))
        assert [
            min(coords[::2]),
            max(coords[::2]),
            min(coords[1::2]),
            max(coords[1::2]),
        ] == pytest.approx([value * 0.12 for value in native], abs=0.75)
    painted = post_origin_copy(
        client, again, cold, chart=cold["chart"], patches=patches, render=hot
    )
    assert painted.status_code == 201, painted.get_json()
    receipt = painted.get_json()
    _, reopened = upload(read_origin_copy(receipt))
    values = {p["prop"]: p["value"] for p in reopened["overrides"] if p["gid"] == "axes_0.legend"}
    assert values["facecolor"].lower() == "#11bb00"
    assert values["edgecolor"].lower() == "#ff0033"
    assert values["frame_linewidth"] == 2
    assert values["fontsize"] == 24


def test_sparse_native_stack_keeps_cell_addresses_and_legend_on_both_pages(project):
    from tavotto.engine import chartrecipe

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/StackedColMultiP.opju").read_bytes()

    def upload(content, page):
        response = client.post(f"/api/assets/import?name=stack.opju&page={page}", data=content)
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        return result["id"], result["imported_chart"]

    def check(rendered, model, rows, axes_index):
        root = ET.fromstring(rendered["svg"])
        roles = {}
        for index, item in enumerate(model["series"]):
            axis, group = divmod(index, 3)
            gid = f"axes_{axis}.barseries_{group}"
            roles["series:" + item["id"]] = {"primary_gid": gid}
            heights = model["dataset"]["columns"][item["y"]]
            for i, h in enumerate(heights):
                assert (root.find(f".//*[@id='{gid}.bar_{i}']/{NS}path") is not None) == (h != "")
        for expected in chartrecipe.chart_fingerprints(model, roles):
            assert (
                _element(rendered, expected["gid"])["data_fingerprint"]["parts"]["bars"]
                == expected["digest"]
            )
        legend = root.find(f".//*[@id='axes_{axes_index}.legend']")
        keys = [
            p
            for p in legend.iter(NS + "path")
            if re.search(r"fill: #[a-f0-9]{6}", p.get("style", ""))
        ]
        assert len(keys) == 3
        assert [t.text for t in legend.iter(NS + "text")] == rows

    asset, panel = upload(raw, "Graph2")
    chart = panel["chart"]
    assert [t["text"] for t in chart["model"]["texts"]] == ["G1", "G2"]
    assert chart["model"]["dataset"]["columns"]["Book1_D@2"][1] == ""
    check(
        _render(client, chart, panel["overrides"], file=asset), chart["model"], ["3", "2", "1"], 0
    )
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book1_D@2"][1] = 0.2
    columns["Book1_B@2"][0] = ""
    # A trailing missing height is still a physical row in this worksheet.
    columns["Book1_G@2"][-1] = ""
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches = [
        *panel["overrides"],
        dict(gid="axes_1", prop="ylim", value=[0, 3.6]),
        dict(gid="fig.texts_0", prop="pos_frac", value=[0.33, 0.14]),
    ]
    hot = _render(client, chart, patches, file=asset)
    check(hot, chart["model"], ["3", "2", "1"], 1)
    response = post_origin_copy(client, asset, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    info = response.get_json()
    copied = read_origin_copy(info)
    assert copied != raw
    for page in ("Graph1", "Graph2"):
        file, reopened = upload(copied, page)
        current = reopened["chart"]
        for key, values in current["model"]["dataset"]["columns"].items():
            assert values == columns[key]
        rendered = _render(client, current, reopened["overrides"], file=file)
        if page == "Graph1":
            check(rendered, current["model"], ["1", "2", "3"], 0)
        else:
            check(rendered, current["model"], ["3", "2", "1"], 0)
            # 这一页开着坐标轴跨层同步，改一层两层一起走。
            for gid in ("axes_0", "axes_1"):
                assert _values(_element(rendered, gid))["ylim"] == [0, 3.6]
            assert _element(rendered, "fig.texts_0")["anchor"] == pytest.approx([0.33, 0.14])


@pytest.mark.parametrize("clip", [False, True])
def test_stacked_fill_follows_both_worksheet_traces_and_saved_native_group_styles(project, clip):
    import numpy as np

    source = (Path(__file__).parent / "fixtures/origin/originlab/OffsetStackArea.opju").read_bytes()
    if clip:
        graph, *_ = originchart.select_page(source, None)
        start = graph[2][0]
        frame, stop = opju.record_frame(source, start)
        layer = bytearray(source[start:stop])
        flags = opju.sparse(layer, 0, 139)
        originwrite._replace_sparse(layer, 138, bytes([flags[138] | 1]), allow_resize=True)
        source = originwrite._assemble(
            source, {(frame, stop): b"\x80" + opju.encode_varint(len(layer)) + layer}
        )
    client, _ = project

    upload = partial(import_origin_page, client, "spectra.opju")

    def levels(raw):
        (_, _, (start,), stop), *_ = originchart.select_page(raw, None)
        return [
            struct.unpack_from("<d", r, 458)[0] for r, *_ in opju.plot_headers(raw, start, stop)
        ]

    asset, page = upload(source)
    chart = page["chart"]
    model = chart["model"]
    assert model["axes"][0]["y_stack"] == {"group_starts": list(range(10)), "gap_fraction": 0}
    traces = [s for s in model["series"] if s["kind"] == "line"]
    bands = [s for s in model["series"] if s["kind"] == "band"]
    assert len(traces) == len(model["texts"]) == 10
    assert [(s["x"], s["y"], s["y2"]) for s in bands] == [
        (a["x"], a["y"], b["y"]) for a, b in zip(traces[:-1], traces[1:], strict=True)
    ]
    assert [s["boundary_series"] for s in bands] == [
        [a["id"], b["id"]] for a, b in zip(traces[:-1], traces[1:], strict=True)
    ]
    rows = copy.deepcopy(model["dataset"]["columns"])
    assert len(rows) == 11 and all(len(v) == 2252 for v in rows.values())
    rows["Book3_C"][15] = 180.0
    table = worksheet_tsv(rows)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.fill_3", prop="alpha", value=0.5),
        dict(gid="axes_0.fill_3", prop="facecolor", value="#31BFA4"),
        dict(gid="axes_0.lines_3", prop="color", value="#7C2751"),
        dict(gid="axes_0.lines_3", prop="linewidth", value=3),
        dict(gid="axes_0.texts_6", prop="text", value="1.4% treated"),
    ]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    output = saved.get_json()
    raw = read_origin_copy(output)
    assert levels(raw) == pytest.approx([0, *(offset + 80 for offset in levels(source)[1:])])
    fresh, cold = upload(raw)
    assert cold["chart"]["model"]["dataset"]["columns"] == rows
    replay = _render(client, cold["chart"], cold["overrides"], file=fresh)
    assert hot["svg"] == replay["svg"]
    svg = ET.fromstring(replay["svg"])
    for i in range(10):
        pen = _values(_element(replay, f"axes_0.lines_{i}"))
        caption = _values(_element(replay, f"axes_0.texts_{i}"))
        assert pen["linewidth"] == 3 and caption["color"].lower() == pen["color"].lower()
        if i < 9:
            fill = _values(_element(replay, f"axes_0.fill_{i}"))
            assert fill["alpha"] == 0.5
            painted = svg.find(f".//*[@id='axes_0.fill_{i}']/{NS}path")
            assert "fill-opacity: 0.501961" in painted.attrib["style"]
    # Origin Viewer draws the peak in the margin only with layer clipping off.
    assert model["axes"][0]["line_frame"] == {"above_axes": True, "clip_to_frame": clip}
    for gid in ("axes_0.fill_8", "axes_0.lines_9"):
        path = svg.find(f".//*[@id='{gid}']/{NS}path")
        assert ("clip-path" in path.attrib) == clip
        y_coords = list(map(float, NUMBER.findall(path.attrib["d"])))[1::2]
        assert min(y_coords) < model["axes"][0]["rect"][1] - 3
    canvas = _preview_on_white(client, fresh, cold["chart"], cold["overrides"], width=1500)
    w, h = canvas.size
    region = np.asarray(canvas.crop((w // 5, 0, w // 3, h // 4)))
    red = (region[:, :, 0] > 211) & (region[:, :, 1] < 139) & (region[:, :, 2] < 90)
    assert red.any()
    peak_top_pt = np.nonzero(red)[0].min() * 576 / h
    assert peak_top_pt == pytest.approx(40.8 if clip else 7.17, abs=1)
    # Independent Origin Viewer Copy Page coordinates at the edited X, in 1/600 inch.
    # The SVG walks its first boundary forwards and its second boundary backwards.
    for index, (bottom, top) in [(0, (3140, 3138)), (3, (2454, 2113)), (8, (749, 408))]:
        path = svg.find(f".//*[@id='axes_0.fill_{index}']/{NS}path")
        coords = list(map(float, NUMBER.findall(path.attrib["d"])))
        points = list(zip(coords[::2], coords[1::2], strict=True))
        assert points[1 + 15] == pytest.approx((824 * 0.12, bottom * 0.12), abs=0.061)
        assert points[-1 - 15] == pytest.approx((824 * 0.12, top * 0.12), abs=0.061)
    assert _values(_element(replay, "axes_0.texts_6"))["text"] == "1.4% treated"
    assert _values(_element(replay, "axes_0.lines_3"))["color"].upper() == "#7C2751"
    assert _values(_element(replay, "axes_0.fill_3"))["facecolor"].upper() == "#31BFA4"


def test_grouped_pyramid_reopens_both_panels_with_native_rows_and_label_sources(project):
    import json

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    original = (fixtures / "gpyramid.opju").read_bytes()
    reference = json.loads((fixtures / "gpyramid-viewer.json").read_text())

    def upload(data, name):
        response = client.post(f"/api/assets/import?name={name}.opju", data=data)
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        panel = result["imported_chart"]
        assert panel["omissions"] == []
        return result["id"], panel

    def inspect(render, expected, layers=(0, 1)):
        root = ET.fromstring(render["svg"])
        assert list(map(float, root.get("viewBox").split())) == [0, 0, 531, 561.72]

        def node(gid, tag):
            return root.find(f".//*[@id='{gid}']/{{*}}{tag}")

        for i, box in enumerate(expected["bars"]):
            layer, row = divmod(i, 16)
            if layer not in layers:
                continue
            path = node(f"axes_{layer}.barseries_0.bar_{row}", "path")
            coords = list(map(float, NUMBER.findall(path.get("d"))))
            measured = [min(coords[::2]), min(coords[1::2]), max(coords[::2]), max(coords[1::2])]
            assert measured == pytest.approx([v * 0.12 for v in box], abs=0.13)
            native_ink = expected["labels"][32 * layer + row][4]
            assert "fill: #" + native_ink in path.get("style")
        # 类目标签的位置随两层的横向范围走，只有两层都量过的参考图能比。
        for i, (word, x, y, advance, ink, weight) in enumerate(expected["labels"]):
            if len(layers) < 2:
                break
            text = node(f"fig.texts_{i}", "text")
            assert text.text == word
            style = text.get("style")
            assert "#" + ink in style
            assert ("font-weight: 700" in style or "font-weight: bold" in style) == (weight == 700)
            fraction = 1 if i < 16 else 0.5 if i < 32 else 0
            assert float(text.get("x")) == pytest.approx((x + fraction * advance) * 0.12, abs=0.32)
            assert float(text.get("y")) == pytest.approx(y * 0.12, abs=0.28)
        for layer, (word, x, y, advance) in enumerate(expected["titles"]):
            text = node(f"axes_{layer}.xlabel", "text")
            assert text.text == word
            assert float(text.get("x")) == pytest.approx((x + advance / 2) * 0.12, abs=0.13)
            assert float(text.get("y")) == pytest.approx(y * 0.12, abs=0.25)
        grids = []
        for path in root.iter(NS + "path"):
            if "stroke: #c0c0c0" in path.get("style", ""):
                x, y, x2, y2 = map(float, NUMBER.findall(path.get("d")))
                if y == y2 and x != x2 and 70.92 < y < 501.48:
                    grids.append(y)
        assert sorted(grids) == pytest.approx(
            sorted(v * 0.12 for v in expected["grid_y"] * 2), abs=0.13
        )

    file, panel = upload(original, "pyramid")
    chart = panel["chart"]
    model = chart["model"]
    a, b, c, d = [f"Book1_{key}@2" for key in "ABCD"]
    assert [(s["x"], s["y"], s["grouped_intervals"]["group_column"]) for s in model["series"]] == [
        (c, a, b),
        (d, a, b),
    ]
    inspect(_render(client, chart, panel["overrides"], file=file), reference["original"])
    columns = copy.deepcopy(model["dataset"]["columns"])
    columns[a][0], columns[b][2], columns[c][0], columns[d][0] = "Q7", "G1", 35.5, 44.4
    rows = [
        "\t".join(columns),
        *("\t".join(map(str, row)) for row in zip(*columns.values(), strict=True)),
    ]
    response = post_origin_binding(client, file, chart, dataset_text="\n".join(rows))
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    patches = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_0.bar_0", prop="facecolor", value="#4286ac"),
        dict(gid="axes_1", prop="xlim", value=[0, 120]),
    ]
    hot = _render(client, chart, patches, file=file)
    # 两层在 Origin 里横向联动：另一侧跟着换范围。参考图只量了改过的那一层。
    assert (
        _values(_element(hot, "axes_0"))["xlim"] == _values(_element(hot, "axes_1"))["xlim"][::-1]
    )
    inspect(hot, reference["edited"], layers=(1,))
    response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    file, panel = upload(read_origin_copy(receipt), "cold")
    assert panel["chart"]["model"]["dataset"]["columns"] == columns
    cold = _render(client, panel["chart"], panel["overrides"], file=file)
    inspect(cold, reference["edited"], layers=(1,))


def test_grouped_pyramid_reverse_and_hide_independent_native_label_groups(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gpyramid.opju").read_bytes()
    for cold in (False, True):
        response = client.post(f"/api/assets/import?name=pyramid{int(cold)}.opju", data=raw)
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        file, panel = result["id"], result["imported_chart"]
        chart = panel["chart"]
        patches = list(panel["overrides"])
        if not cold:
            patches.extend(
                [
                    dict(gid="axes_0", prop="invert_y", value=False),
                    dict(gid="fig.texts_0", prop="visible", value=False),
                    dict(gid="fig.texts_33", prop="visible", value=False),
                ]
            )
        render = _render(client, chart, patches, file=file)
        root = ET.fromstring(render["svg"])

        def text(gid):
            return root.find(f".//*[@id='{gid}']/{{*}}text")

        for i in range(48):
            assert (text(f"fig.texts_{i}") is not None) == (16 <= i < 32)
        # 纵向是直链：翻转一层，另一层跟着翻。
        assert not any(_values(_element(render, g))["invert_y"] for g in ("axes_0", "axes_1"))
        assert float(text("fig.texts_16").get("y")) == pytest.approx(4088 * 0.12, abs=0.28)
        assert float(text("axes_0.xlabel").get("y")) == pytest.approx(4467 * 0.12, abs=0.3)
        # 另一层跟着翻正后，它的轴标题与第一层落在同一侧。
        assert float(text("axes_1.xlabel").get("y")) == pytest.approx(4467 * 0.12, abs=0.3)
        if not cold:
            response = post_origin_copy(
                client, file, panel, chart=chart, patches=patches, render=render
            )
            assert response.status_code == 201, response.get_json()
            receipt = response.get_json()
            raw = read_origin_copy(receipt)


@pytest.mark.parametrize("custom_precision", [False, True])
def test_pyramid_labels_keep_worksheet_precision_and_orientation_at_zero(project, custom_precision):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/gpyramid.opju").read_bytes()
    left, right = "Book1_C@2", "Book1_D@2"
    if custom_precision:
        _, _, records, _ = originchart.select_page(raw, None)
        changes = {}
        for key, precision in [(left, 5), (right, 131)]:
            start = records[key].labels.header_start
            frame, end = opju.record_frame(raw, start)
            packet = bytearray(raw[start:end])
            originwrite._replace_sparse(packet, 31, bytes([precision]), allow_resize=True)
            changes[frame, end] = b"\x80" + opju.encode_varint(len(packet)) + packet
        raw = originwrite._assemble(raw, changes)

    r = client.post("/api/assets/import?name=precision.opju", data=raw)
    assert r.status_code == 201, r.get_json()
    asset = r.get_json()
    file, panel = asset["id"], asset["imported_chart"]
    chart = panel["chart"]
    data = copy.deepcopy(chart["model"]["dataset"]["columns"])
    cells = [0, 0.01, -0.01, 0.00000123456, 1.234567891, -1.023456789, 10000001.31, -0.0]
    data[left][:9] = [-35.5, *cells]
    data[right][:9] = [-44.4, *cells]
    rows = [
        "\t".join(data),
        *("\t".join(map(str, row)) for row in zip(*data.values(), strict=True)),
    ]
    r = post_origin_binding(client, file, chart, dataset_text="\n".join(rows))
    assert r.status_code == 200, r.get_json()
    chart = r.get_json()
    assert chart["model"]["dataset"]["columns"] == data
    patches = [
        *panel["overrides"],
        *(dict(gid=f"axes_{i}", prop="xlim", value=[-60, 110]) for i in (0, 1)),
    ]
    root = ET.fromstring(_render(client, chart, patches, file=file)["svg"])
    # Same worksheet values and precision flags opened independently in Windows Origin Viewer.
    expected = (
        (
            ["-35.50", "0.00", "0.01", "-0.01", "0.00", "1.23", "-1.02", "10000001.31", "0.00"],
            ["-44.4", "0.00", "0.0100", "-0.0100", "1.23E-6", "1.23", "-1.02", "1.00E+7", "0.00"],
        )
        if custom_precision
        else (
            ["-35.5", "0", "0.01", "-0.01", "1.23456E-6", "1.23457", "-1.02346", "1E7", "0"],
            ["-44.4", "0", "0.01", "-0.01", "1.23456E-6", "1.23457", "-1.02346", "1E7", "0"],
        )
    )
    for i, words in enumerate(expected):
        for row, word in enumerate(words):
            text = root.find(f".//*[@id='fig.texts_{32 * i + row}']/{{*}}text")
            assert text.text == word
            if row in (1, 2, 3, 4, 8):
                assert ("text-anchor: end" if i == 0 else "text-anchor: start") in text.get("style")
                assert float(text.get("x")) == pytest.approx(194.55 if i == 0 else 335.4, abs=0.25)


@pytest.mark.parametrize("direction", [1, 3])
def test_a_bar_gradient_in_an_unverified_direction_opens_flat_with_a_notice(direction):
    from tavotto.engine import originchart, originwrite

    raw = (Path(__file__).parent / "fixtures/origin/originlab/gradbars.opju").read_bytes()
    fields = {}
    engine = dict(tavotto="t", numpy="n", matplotlib="m")
    pages = originchart.ProjectPages(raw)
    originchart.import_view(raw, pages.select("Graph1"), engine, fields=fields, layout={})
    ((start, end),) = {f[0] for (_, prop), f in fields.items() if prop == "bar_thickness"}
    record = bytearray(raw[start:end])
    originwrite._replace_sparse(record, 200, bytes([direction]), allow_resize=True)
    edited = originwrite._assemble(raw, {(start, end): record})
    pages = originchart.ProjectPages(edited)
    _, chart, _, omissions = originchart.import_view(edited, pages.select("Graph1"), engine)
    bars = [series for series in chart["model"]["series"] if series["kind"] == "bar"]
    assert bars and not any(series.get("bar_gradient") for series in bars)
    assert "drawing_overlay" in omissions


def test_the_flat_bar_direction_rule_leaves_3d_gradient_bars_open():
    from tavotto.engine import originchart

    raw = (Path(__file__).parent / "fixtures/origin/originlab/3Dgradbars.opju").read_bytes()
    pages = originchart.ProjectPages(raw)
    engine = dict(tavotto="t", numpy="n", matplotlib="m")
    originchart.import_view(raw, pages.select("Graph3"), engine)


def test_column_keys_of_a_frameless_legend_keep_the_standard_sample(project):
    """边框只决定画不画框，柱的图例色块仍是 2.21 字号长的标准样本。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/tips.opju").read_bytes()
    response = client.post("/api/assets/import?name=keys.opju&page=Graph7", data=raw)
    assert response.status_code == 201, response.get_json()
    panel = response.get_json()["imported_chart"]
    legend = {p["prop"]: p["value"] for p in panel["overrides"] if p["gid"] == "axes_0.legend"}
    assert legend["handlelength"] == 2.21
    assert legend["labelspacing"] == 0.145
    assert legend["borderpad"] == 0
    assert legend["frameon"] is False
    assert "handle_height" in panel["chart"]["binding"]["legend"][0]


def test_a_moved_borderless_column_legend_is_written_where_it_is_shown(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/tips.opju").read_bytes()
    source = client.post("/api/assets/import?name=tips.opju&page=Graph7", data=raw).get_json()
    panel = source["imported_chart"]
    shown = _render(client, panel["chart"], panel["overrides"], file=source["id"])
    x, y, _, height = _element(shown, "axes_0.legend")["bbox"]
    move = dict(gid="axes_0.legend", prop="loc_frac", value=[x - 0.05, y + height + 0.05])
    patches = [p for p in panel["overrides"] if (p["gid"], p["prop"]) != (move["gid"], "loc_frac")]
    patches.append(move)
    hot = _render(client, panel["chart"], patches, file=source["id"])
    saved = post_origin_copy(
        client, source["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    assert not saved.get_json().get("not_saved"), saved.get_json()["not_saved"]
    output = read_origin_copy(saved.get_json())
    reopened = client.post("/api/assets/import?name=copy.opju&page=Graph7", data=output).get_json()
    cold = reopened["imported_chart"]
    after = _render(client, cold["chart"], cold["overrides"], file=reopened["id"])
    assert _element(after, "axes_0.legend")["bbox"] == pytest.approx(
        _element(hot, "axes_0.legend")["bbox"], abs=2e-3
    )
