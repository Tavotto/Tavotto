"""Origin HTTP tests for waterfalls, spectra, projected curves and their camera views."""

from __future__ import annotations

import copy
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import opju, originchart
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def test_xps_group_reopens_with_its_vector_gradients_and_sampled_markers(project):
    import csv
    import gzip

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XPSArea.opju").read_bytes()
    response = client.post("/api/assets/import?name=XPS.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    panel = asset["imported_chart"]
    edits = panel["overrides"] + [
        dict(gid="axes_0.fill_0", prop="facecolor", value="#DC1155"),
        dict(gid="axes_0.lines_1", prop="color", value="#089D76"),
        dict(gid="axes_0.lines_9", prop="markerfacecolor", value="#77BBCC"),
    ]
    hot = _render(client, panel["chart"], edits, file=asset["id"])
    root = ET.fromstring(hot["svg"])
    gradients = root.findall(".//{*}linearGradient")
    assert len(gradients) == 8 and all(len(g) == 17 for g in gradients)
    assert gradients[0][0].get("stop-color") == "#dc1155"
    # Each component outline and the upper edge of its fill refer to the same
    # 799 worksheet rows, even where an SVG renderer could simplify the line.
    rows = len(panel["chart"]["model"]["dataset"]["columns"]["Book1_A"])
    assert rows == 799
    for i in range(8):
        line = root.find(f".//*[@id='axes_0.lines_{i}']/{NS}path")
        band = root.find(f".//*[@id='axes_0.fill_{i}']/{NS}path")
        line_xy = NUMBER.findall(line.attrib["d"])
        band_xy = NUMBER.findall(band.attrib["d"])
        assert len(line_xy) == 2 * rows
        assert line_xy == band_xy[2 : 2 + 2 * rows]

    symbols = root.find(".//*[@id='axes_0.lines_9']")
    assert len(symbols.findall(".//{*}use")) == 267
    assert "Intensity (a.u.)" in "".join(root.itertext())
    saved = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    info = saved.get_json()
    reopened = client.post(
        "/api/assets/import?name=edited.opju",
        data=read_origin_copy(info),
    )
    assert reopened.status_code == 201, reopened.get_json()
    asset = reopened.get_json()
    restored = asset["imported_chart"]
    cold = restored["chart"]["model"]
    assert cold["dataset"] == panel["chart"]["model"]["dataset"]
    replay = ET.fromstring(
        _render(client, restored["chart"], restored["overrides"], file=asset["id"])["svg"]
    )
    fixture = Path(__file__).parent / "fixtures/origin/originlab/xps-outline-viewer.csv.gz"
    with gzip.open(fixture, "rt", encoding="ascii", newline="") as stream:
        reference = csv.DictReader(stream)
        for i in range(8):
            trace = replay.find(f".//*[@id='axes_0.lines_{i}']/{NS}path")
            values = iter(map(float, NUMBER.findall(trace.attrib["d"])))
            for row, (x, y) in enumerate(zip(values, values, strict=True), 1):
                point = next(reference)
                assert (int(point["peak"]), int(point["row"])) == (i + 1, row)
                assert x == pytest.approx(int(point["x_600th_in"]) * 0.12, abs=0.06001)
                assert y == pytest.approx(int(point["y_600th_in"]) * 0.12, abs=0.06001)
        assert next(reference, None) is None
    plots = {s["id"]: s for s in cold["series"]}
    assert plots["band1"]["style"]["facecolor"] == "#DC1155"
    assert plots["plot2"]["style"]["color"] == "#089D76"
    assert plots["plot10"]["style"]["markerfacecolor"] == "#77BBCC"


def test_origin_inherited_tick_and_legend_fonts_can_be_set_independently(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    asset = client.post("/api/assets/import?name=XXXY.opju", data=raw).get_json()
    panel = asset["imported_chart"]
    rows = panel["chart"]["binding"]["legend"][0]["entries"]
    legend_ids = [f"axes_0.legend.texts_{row['index']}" for row in rows]
    assert len(rows) == 3

    # The imported fonts include both the inherited X label and ticks.
    # Exercise a real change in each direction while keeping the X title untouched.
    def families(panel):
        return {p["gid"]: p["value"] for p in panel["overrides"] if p["prop"] == "fontfamily"}

    expected = dict.fromkeys([*legend_ids, "axes_0.xlabel", "axes_0.xticks"], "Arial")
    assert families(panel) == expected
    for tick, legend in (("Arial", "Times New Roman"), ("Times New Roman", "Arial")):
        targets = {"axes_0.xticks": tick, **dict.fromkeys(legend_ids, legend)}
        edits = panel["overrides"] + [
            dict(gid=gid, prop="fontfamily", value=face) for gid, face in targets.items()
        ]
        hot = _render(client, panel["chart"], edits, file=asset["id"])
        response = post_origin_copy(
            client, asset["id"], panel, chart=panel["chart"], patches=edits, render=hot
        )
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        saved = read_origin_copy(result)
        asset = client.post("/api/assets/import?name=copy.opju", data=saved).get_json()
        cold = asset["imported_chart"]
        assert families(cold) == expected | targets
        assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
        assert cold["chart"]["binding"]["legend"][0]["entries"] == rows
        assert (
            _render(client, cold["chart"], cold["overrides"], file=asset["id"])["svg"] == hot["svg"]
        )
        panel = cold


@pytest.mark.parametrize(
    ("window", "levels"),
    [
        (None, [0, 0, 2217.01, 2217.01, 3954.36, 3954.36]),
        ([950, 1090], [0, 0, 585.715, 585.715, 1038.93, 1038.93]),
    ],
)
def test_grouped_spectrum_peak_edit_moves_whole_groups_and_saves_native_baselines(
    project, window, levels
):

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/gStackedLines.opju").read_bytes()

    upload = partial(import_origin_page, client, "spectra.opju")

    asset, page = upload(source)
    chart = page["chart"]
    spec = {"gap_fraction": 0.5, "group_starts": [0, 2, 4]}
    assert chart["model"]["axes"][0]["y_stack"] == spec
    rows = copy.deepcopy(chart["model"]["dataset"]["columns"])
    assert rows["Book1_B"][270] == 1120.37
    rows["Book1_B"][270] = 1470.37
    table = worksheet_tsv(rows)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    current = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_2", prop="linewidth", value=2.5),
        dict(gid="axes_0.lines_2", prop="color", value="#17824B"),
    ]
    if window:
        # Exclude the edited peak without removing it from the worksheet.
        edits.append(dict(gid="axes_0", prop="xlim", value=window))
    hot = _render(client, current, edits, file=asset)
    reply = post_origin_copy(client, asset, page, chart=current, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    raw = read_origin_copy(result)
    (_, _, (start,), end), *_ = originchart.select_page(raw, None)
    assert [
        struct.unpack_from("<d", r, 458)[0] for r, *_ in opju.plot_headers(raw, start, end)
    ] == pytest.approx(levels)
    fresh, cold = upload(raw)
    assert cold["chart"]["model"]["axes"][0]["y_stack"] == spec
    assert cold["chart"]["model"]["dataset"]["columns"] == rows
    replay = _render(client, cold["chart"], cold["overrides"], file=fresh)
    assert hot["svg"] == replay["svg"]
    for i in range(6):
        color = "#17824B" if i % 2 == 0 else "#1A6FDF"
        trace = _values(_element(replay, f"axes_0.lines_{i}"))
        assert trace["linewidth"] == 2.5
        assert trace["color"].upper() == color
        assert _values(_element(replay, f"axes_0.texts_{i}"))["color"].upper() == color


def test_xrd_native_copy_preserves_the_label_formula_and_updates_only_its_worksheet_owner(project):
    from tavotto.engine import opju, originchart, originplotlabel

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/xrdpdf.opju").read_bytes()
    reply = client.post("/api/assets/import?name=xrd.opju", data=source)
    assert reply.status_code == 201, reply.get_json()
    asset = reply.get_json()
    page = asset["imported_chart"]
    edits = [
        *page["overrides"],
        dict(gid="axes_1", prop="xlim", value=[6, 82]),
        dict(gid="axes_0", prop="xlim", value=[8, 84]),
        dict(gid="axes_1.texts_0", prop="text", value="C reference"),
    ]
    hot = _render(client, page["chart"], edits, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], page, chart=page["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    updated = read_origin_copy(result)

    def native_fields(raw):
        (_, _, anchors, stop), _, records, _ = originchart.select_page(raw, None)
        formulas = [
            originplotlabel.end_expression(raw, end, stop).text
            for _, _, end in opju.plot_headers(raw, anchors[1], stop)
        ]
        labels = {
            key: opju.worksheet_labels(raw, r.labels) for key, r in records.items() if r.labels
        }
        ranges = [struct.unpack_from("<dd", opju.sparse(raw, at, 31), 15) for at in anchors]
        return formulas, labels, ranges

    formulas, labels, _ = native_fields(source)
    rewritten, new_labels, ranges = native_fields(updated)
    assert rewritten == formulas == ["%(?)"] * 3
    labels["Book1_B@2"] = (*labels["Book1_B@2"][:3], "C reference")
    assert new_labels == labels
    assert ranges == [(8, 84), (8, 84)]


def test_xrd_left_title_drag_and_font_size_reopen_on_the_native_offset_grid(project):
    client, project_dir = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/xrdpdf.opju").read_bytes()

    upload = partial(import_origin_page, client, "xrd-title.opju")

    def title_xy(render):
        element = ET.fromstring(render["svg"]).find(f".//*[@id='{gid}']/{NS}text")
        return [float(element.attrib[key]) for key in ("x", "y")]

    gid = "axes_0.ylabel"
    asset_id, page = upload(source)
    first = _render(client, page["chart"], page["overrides"], file=asset_id)
    # Baseline midpoint in page points measured from Origin Viewer's graph EMF.
    assert title_xy(first) == pytest.approx([84.60, 268.26], abs=1.1)
    assert page["chart"]["model"]["axes"][0]["left_ylabel_layout"]["offset_pt"] == pytest.approx(
        [-12.96, 89.784]
    )
    edits = [
        *page["overrides"],
        dict(gid=gid, prop="fontsize", value=33),
        dict(gid=gid, prop="pos_frac", value=[0.145, 0.37]),
    ]

    def save():
        hot = _render(client, page["chart"], edits, file=asset_id)
        response = post_origin_copy(
            client, asset_id, page, chart=page["chart"], patches=edits, render=hot
        )
        return response, hot

    reply, _ = save()
    assert reply.status_code == 409 and reply.get_json()["code"] == "origin_copy_title_position"
    assert not list(project_dir.rglob("*-edited.opju"))
    (proposal,) = reply.get_json()["params"]["patches"]
    assert (proposal["gid"], proposal["prop"]) == (gid, "pos_frac")
    edits.append(proposal)
    reply, hot = save()
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    fresh, reopened = upload(read_origin_copy(result))
    assert reopened["chart"]["model"]["dataset"] == page["chart"]["model"]["dataset"]
    assert reopened["chart"]["model"]["axes"][0]["left_ylabel_layout"][
        "offset_pt"
    ] == pytest.approx([9.072, 37.410])
    cold = _render(client, reopened["chart"], reopened["overrides"], file=fresh)
    assert title_xy(cold) == pytest.approx(title_xy(hot), abs=1e-6)
    assert title_xy(cold) == pytest.approx([104.52, 216.00], abs=1.1)
    assert _values(_element(cold, gid))["fontsize"] == 33
