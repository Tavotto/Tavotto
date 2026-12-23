"""Origin HTTP tests for ternary, contour and vector plots."""

from __future__ import annotations

import copy
import math
import re
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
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


def test_wind_vectors_replay_worksheet_edits_against_origin_viewer(project):
    import hashlib
    import struct

    from tavotto.engine import chartrecipe

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/WindVectorStick.opju").read_bytes()

    open_page = partial(import_origin_page, client, "wind.opju")

    gid = "axes_0.fill_0"

    def check_render(result, chart, digest, width):
        root = ET.fromstring(result["svg"])
        paths = root.find(f".//*[@id='{gid}']").findall(NS + "path")
        assert len(paths) == 1152
        # Independently hashed from Origin Viewer 10.4 Copy Page EMF+ records.
        # Per worksheet row: tail, tip, the two sorted head corners, RGB.
        page = bytearray()
        for path in paths:
            coords = list(map(float, NUMBER.findall(path.attrib["d"])))
            pts = list(zip(coords[::2], coords[1::2], strict=True))
            assert len(pts) == 7
            assert math.dist(pts[0], pts[3]) == pytest.approx(width, abs=2e-6)
            tail = [(a + b) / 2 for a, b in zip(pts[0], pts[3], strict=True)]
            points = [tail, pts[4], *sorted(pts[5:])]
            grid = [v / 0.12 for point in points for v in point]
            assert all(abs(v - round(v)) < 1e-5 for v in grid)
            ink = re.search(r"fill: #([0-9a-f]{6})", path.attrib["style"])[1]
            page.extend(struct.pack("<8h", *(round(v) for v in grid)) + bytes.fromhex(ink))
        assert hashlib.sha256(page).hexdigest() == digest
        texts = [text.text.replace("−", "-") for text in root.iter(NS + "text")]
        assert texts == [
            *(f"12/{day}/2019 00:00" for day in range(15, 20)),
            "-30",
            "-20",
            "-10",
            "0",
            "10",
            "20",
            "0.03",
            "3.66",
            "ws (mm/s)",
        ]
        expected = chartrecipe.chart_fingerprints(
            chart["model"], {"series:plot1": {"primary_gid": gid}}
        )
        assert {p["part"]: p["digest"] for p in expected} == _element(result, gid)[
            "data_fingerprint"
        ]["parts"]

    asset, source = open_page(raw)
    chart = source["chart"]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    series = chart["model"]["series"][0]
    scale = series["stroke_scale"]
    vectors = scale["vectors"]
    assert (
        series["x"],
        series["y"],
        vectors["direction"],
        vectors["magnitude"],
        scale["column"],
    ) == ("Book4_A@2", "Book4_B@2", "Book4_C@2", "Book4_D@2", "Book4_D@2")
    before = _render(client, chart, source["overrides"], file=asset)
    check_render(
        before, chart, "dfec10c844a50daa72a57cbad14d0a4f6cc29c644b72990156489b9782cd0427", 0.5
    )
    columns[vectors["direction"]][9] = 90
    columns[vectors["magnitude"]][9] = 2.5
    table = [
        "\t".join(columns),
        *["\t".join(map(str, row)) for row in zip(*columns.values(), strict=True)],
    ]
    reply = post_origin_binding(client, asset, chart, dataset_text="\n".join(table))
    assert reply.status_code == 200, reply.get_json()
    edited = reply.get_json()
    overrides = source["overrides"] + [dict(gid=gid, prop="linewidth", value=1.5)]
    hot = _render(client, edited, overrides, file=asset)
    edited_digest = "b98d96e14065de5177d8fe97c761bb24b6e6909a03a36d79db12b4f64f4cfe49"
    check_render(hot, edited, edited_digest, 1.5)
    response = post_origin_copy(client, asset, source, chart=edited, patches=overrides, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    cold_asset, cold = open_page(saved)
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    check_render(
        _render(client, cold["chart"], cold["overrides"], file=cold_asset),
        cold["chart"],
        edited_digest,
        1.5,
    )
    # The plotted worksheet is a copy. Its source observations remain intact.
    old_records = opju.read_graphs(raw)[2]
    new_records = opju.read_graphs(saved)[2]
    for key in ("Book4_A", "Book4_B", "Book4_C"):
        old, new = old_records[key], new_records[key]
        assert raw[old.start : old.end] == saved[new.start : new.end]


def test_xyz_contour_restores_changed_worksheet_palette_and_axes(project):
    from tavotto.engine import chartrecipe

    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/TriContourNoLine.opju"

    open_page = partial(import_origin_page, client, "surface.opju")

    file, panel = open_page(source.read_bytes())
    chart = panel["chart"]
    model = chart["model"]
    surface = model["series"][0]
    spec = surface["contour_scale"]
    assert (surface["kind"], surface["x"], surface["y"], spec["column"]) == (
        "contour",
        "Book1_A",
        "Book1_B",
        "Book1_C",
    )
    assert len(spec["levels"]) == 89 and len(spec["colors"]) == 88
    assert [model["axes"][0][k] for k in ("xlabel", "ylabel")] == ["A", "B"]
    assert spec["colorbar_title"] == "C" and spec["colorbar_extend"] == "both"
    columns = copy.deepcopy(model["dataset"]["columns"])
    assert all(len(values) == 10201 for values in columns.values())
    for key, value in zip(("Book1_A", "Book1_B", "Book1_C"), (5.447, 5.257, 158), strict=True):
        columns[key][4996] = value
    bound = post_origin_binding(
        client,
        file,
        chart,
        dataset_text="\n".join(
            "\t".join(map(str, row))
            for row in (columns.keys(), *zip(*columns.values(), strict=True))
        ),
    )
    assert bound.status_code == 200, bound.get_json()
    edited = bound.get_json()
    gid = "axes_0.fill_0"
    patches = [
        *panel["overrides"],
        dict(gid="axes_1.colorbar", prop="cmap", value="viridis"),
        dict(gid="axes_0", prop="spine_top_color", value="#5c286b"),
    ]
    hot = _render(client, edited, patches, file=file)
    fingerprint = chartrecipe.chart_fingerprints(
        edited["model"], {"series:plot1": {"primary_gid": gid}}
    )[0]
    assert fingerprint["part"] == "xyz"
    assert _element(hot, gid)["data_fingerprint"]["parts"]["xyz"] == fingerprint["digest"]
    receipt = post_origin_copy(client, file, panel, chart=edited, patches=patches, render=hot)
    assert receipt.status_code == 201, receipt.get_json()
    saved = receipt.get_json()
    other, reopened = open_page(read_origin_copy(saved))
    cold = reopened["chart"]["model"]
    assert cold["dataset"]["columns"] == columns and cold["axes"] == model["axes"]
    assert cold["series"][0]["contour_scale"]["palette"] == "viridis"
    redraw = _render(client, reopened["chart"], reopened["overrides"], file=other)
    for view in (hot, redraw):
        axes = _values(_element(view, "axes_0"))
        assert axes["spine_top_color"] == axes["spine_bottom_color"] == "#5c286b"
        assert _element(view, gid)["data_fingerprint"]["parts"]["xyz"] == fingerprint["digest"]

    assert hot["svg"] == redraw["svg"]


@pytest.mark.parametrize("archived", [False, True])
def test_contour_scale_title_native_save(project, monkeypatch, archived):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TriContourNoLine.opju").read_bytes()

    upload = partial(import_origin_page, client, "surface.opju", statuses=(200, 201))

    with monkeypatch.context() as old:
        if archived:
            reader = originchart.import_selected_page

            def old_reader(*args, **kwargs):
                result = reader(*args, **kwargs)
                del result[1]["model"]["series"][0]["contour_scale"]["colorbar_style"]["title"]
                return result

            old.setattr(originchart, "import_selected_page", old_reader)
        file, panel = upload(raw)
    chart = panel["chart"]
    spec = chart["model"]["series"][0]["contour_scale"]
    gid = "axes_1.title"

    def save(edits):
        patches = [*panel["overrides"], *[dict(gid=gid, prop=k, value=v) for k, v in edits.items()]]
        hot = _render(client, chart, patches, file=file)
        response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
        return hot, response

    if archived:
        _, response = save({})
        assert response.status_code == 409, response.get_json()
        upgrade = response.get_json()
        assert upgrade["code"] == "origin_copy_axis_layout"
        spec.update(upgrade["params"]["scales"]["plot1"])
    assert spec["colorbar_title"] == "C"
    assert spec["colorbar_style"]["title"]["fontsize"] == 22

    # Copy Page uses 600 dpi, including its font-height and baseline rounding.
    def baseline(view):
        return float(ET.fromstring(view["svg"]).find(f".//*[@id='{gid}']//{{*}}text").get("y"))

    original = _render(client, chart, panel["overrides"], file=file)
    assert baseline(original) == pytest.approx(434 * 0.12, abs=0.12)
    _, refused = save({"fontsize": 13.125})
    assert refused.status_code == 409
    hot, response = save({"text": "Measured height (mm)", "fontsize": 30, "color": "#804020"})
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    file, panel = upload(saved)
    chart = panel["chart"]
    spec = chart["model"]["series"][0]["contour_scale"]
    assert spec["colorbar_title"] == "Measured height (mm)"
    assert spec["colorbar_style"]["title"]["color"].lower() == "#804020"
    cold = _render(client, chart, panel["overrides"], file=file)
    assert baseline(cold) == pytest.approx(420 * 0.12, abs=0.12)
    assert hot["svg"] == cold["svg"]
    _, again = save({"fontsize": 12})
    assert again.status_code == 201, again.get_json()
    out = again.get_json()
    file, panel = upload(read_origin_copy(out))
    assert baseline(
        _render(client, panel["chart"], panel["overrides"], file=file)
    ) == pytest.approx(452 * 0.12, abs=0.12)
