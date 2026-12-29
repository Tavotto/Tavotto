"""Origin HTTP tests for histograms, boxes, violins and rainclouds."""

from __future__ import annotations

import base64
import copy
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
    worksheet_tsv,
)
from support.originbins import manual_bins
from tavotto.engine import chartmodel, opju, originchart, originsave, originworksheet, originwrite
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _png_on_white,
    _render,
    _restore_primary_preview,
    _values,
    project as _native_project,
)

project = _native_project


@pytest.mark.parametrize("custom_template", [False, True], ids=["builtin", "custom-template"])
def test_penguin_box_plot_edits_reopen_from_a_native_copy(project, custom_template):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "penguins_box.opju").read_bytes()
    if custom_template:
        # Change only the graph header's template label, preserving its native
        # settings, plot records, and any other occurrence in the project.
        from tavotto.engine import opju

        [start] = [at for _, at, name in opju._windows(raw) if name == "Graph9"]
        at = raw.index(b"BOX+DATA+", start, opju.record_end(raw, start))
        raw = raw[:at] + b"LABOWNBOX" + raw[at + 9 :]

    def upload(data):
        response = client.post("/api/assets/import?name=box.opju", data=data)
        assert response.status_code == 201, response.get_json()
        return response.get_json()

    asset = upload(raw)
    panel = asset["imported_chart"]
    chart = panel["chart"]
    patches = panel["overrides"] + [
        {"gid": gid, "prop": prop, "value": value}
        for gid, prop, value in (
            ("axes_0.fill_0", "facecolor", "#297E85"),
            ("axes_0.lines_6", "color", "#774DD0"),
            ("axes_0.lines_10", "markersize", 7.5),
            ("axes_0.lines_12", "markerfacecolor", "#32D083"),
            ("axes_0.lines_13", "markersize", 12),
            ("axes_0.lines_14", "linewidth", 1.5),
            ("axes_0.ylabel", "text", "Mass per penguin (g)"),
            ("axes_0.xticklabels_1", "text", "Chinstrap*"),
        )
    ]
    hot = _render(client, chart, patches, file=asset["id"])
    # A geometrically correct marker disappeared when the SVG composer put it
    # under its box fill. Check the actual preview in all three category slots.

    raster = client.post(
        "/api/engine/preview_png",
        json={
            "id": asset["id"],
            "chart": chart,
            "patches": patches,
            "w": 1400,
            "with_manifest": True,
        },
    )
    assert raster.status_code == 200, raster.get_json()
    rgb = _png_on_white(base64.b64decode(raster.get_json()["png"]))
    for group in range(3):
        slot = rgb.crop((rgb.width * group // 3, 0, rgb.width * (group + 1) // 3, rgb.height))
        assert any(
            all(abs(c - target) <= 20 for c, target in zip(color, (50, 208, 131), strict=True))
            for _, color in slot.getcolors(slot.width * slot.height)
        )
    response = post_origin_copy(
        client, asset["id"], panel, chart=chart, patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    copied = read_origin_copy(saved)
    if custom_template:
        assert b"LABOWNBOX" in copied
    # The two native formatting runs still wrap only the editable text.
    assert rb"\f:Arial(\b(Mass per penguin (g)))" in copied
    reopened = upload(copied)["imported_chart"]
    model = reopened["chart"]["model"]
    assert chart["model"]["dataset"] == model["dataset"]
    styles = {s["id"]: s["style"] for s in model["series"]}
    assert styles["plot1"]["facecolor"] == "#297E85"
    assert styles["plot2_observations"]["color"] == "#774DD0"
    assert styles["plot3_observations"]["markersize"] == 7.5
    assert model["axes"][0]["ylabel"] == "Mass per penguin (g)"
    means = model["axes"][0]["mean_markers"]
    assert (means["markersize"], means["markeredgewidth"], means["markerfacecolor"]) == (
        12,
        1.5,
        "#32D083",
    )
    assert [s["column"] for s in means["samples"]] == ["Book2_A", "Book2_B", "Book2_C"]
    assert {"gid": "axes_0.xticklabels_1", "prop": "text", "value": "Chinstrap*"} in reopened[
        "overrides"
    ]


def test_origin_variable_histogram_worksheet_drives_width_fill_and_ticks(project):
    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/VarHist.opju").read_bytes()

    open_project = partial(import_origin_page, client, "VarHist.opju")

    def marks(view):
        root = ET.fromstring(view["svg"])
        result = []
        for i in range(9):
            path = root.find(f".//*[@id='axes_0.barseries_0.bar_{i}']/{{*}}path")
            vertices = [
                (float(x), float(y))
                for x, y in re.findall(r"[ML] ([\d.-]+) ([\d.-]+)", path.get("d"))
            ]
            xs, ys = zip(*vertices, strict=True)
            style = dict(field.strip().split(": ", 1) for field in path.get("style").split(";"))
            result.append(
                (
                    min(xs),
                    max(xs),
                    min(ys),
                    max(ys),
                    style["fill"],
                    round(float(style["opacity"]) * 255),
                )
            )
        ticks = [t.text for t in root.findall(".//{*}text")]
        return result, ticks

    file, panel = open_project(original)
    chart, edits = panel["chart"], panel["overrides"]
    model = chart["model"]
    (series,) = model["series"]
    assert (series["width_column"], series["fill_scale"]["column"]) == ("Book1_F@2", series["y"])
    assert model["axes"][0]["tick_columns"] == {"x": {"column": "Book1_C@2", "include_min": True}}
    assert sum(model["dataset"]["columns"][series["y"]]) == 500
    before, ticks = marks(_render(client, chart, edits, file=file))
    # Filled paths from Origin Viewer 10.4's copy of the original graph page.
    edges = [1152, 2092, 2405, 2719, 3032, 3659, 3972, 4286, 4912, 5539]
    tops = [4002, 4020, 3772, 3224, 1173, 2428, 2588, 3118, 3807]
    colors = "15572c 15572c 49762b b5b82a ff0025 eeb228 edbd28 c6bd29 3a6d2b".split()
    for i, bar in enumerate(before):
        assert bar[:4] == pytest.approx(
            [v * 0.12 for v in (edges[i], edges[i + 1], tops[i], 4108)], abs=0.061
        )
        assert bar[4:] == ("#" + colors[i], 229)
    assert sorted(ticks) == sorted(
        "34 40 42 44 46 50 52 54 58 62 0 50 100 150 200 Data Count".split()
    )

    columns = copy.deepcopy(model["dataset"]["columns"])
    for key, value in [(series["width_column"], 3), (series["y"], 70), ("Book1_C@2", 39)]:
        columns[key][0] = value
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [*edits, dict(gid="axes_0.xlabel", prop="text", value="Measurements")]
    hot = _render(client, chart, edits, file=file)
    bars, ticks = marks(hot)
    assert bars[0][:4] == pytest.approx([v * 0.12 for v in (1387, 1857, 2870, 4108)], abs=0.061)
    assert bars[0][4:] == ("#e9c529", 229) and bars[1:] == before[1:]
    assert "39" in ticks and "40" not in ticks and "Measurements" in ticks
    for styles in [
        [],
        [
            dict(gid="axes_0.barseries_0", prop="facecolor", value="#2288bb"),
            dict(gid="axes_0.barseries_0", prop="alpha", value=0.5),
        ],
    ]:
        changed = [*edits, *styles]
        hot = _render(client, chart, changed, file=file)
        response = post_origin_copy(client, file, panel, chart=chart, patches=changed, render=hot)
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        cold_file, cold = open_project(read_origin_copy(saved))
        reopened = cold["chart"]["model"]
        assert reopened["dataset"]["columns"] == columns
        assert ("fill_scale" in reopened["series"][0]) == (not styles)
        restored = marks(_render(client, cold["chart"], cold["overrides"], file=cold_file))
        assert restored == marks(hot)
        if styles:
            assert all(bar[4:] == ("#2288bb", 128) for bar in restored[0])


def test_origin_range_histogram_tracks_worksheet_categories_through_native_copy(project):
    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/RngLabelsHisto.opju"

    open_page = partial(import_origin_page, client, "ranges.opju")

    def marks(view):
        root = ET.fromstring(view["svg"])
        bars = {}
        for i in range(19):
            path = root.find(f".//*[@id='axes_0.barseries_0.bar_{i}']/{{*}}path")
            if path is None:
                continue
            vertices = re.findall(r"[ML] ([\d.-]+) ([\d.-]+)", path.get("d"))
            xs, ys = zip(*[(float(x), float(y)) for x, y in vertices], strict=True)
            style = dict(field.strip().split(": ", 1) for field in path.get("style").split(";"))
            bars[i] = ([min(xs), min(ys), max(xs), max(ys)], style["fill"], style["stroke"])
        return bars, [node.text for node in root.findall(".//{*}text")]

    file, panel = open_page(source.read_bytes())
    chart, baseline = panel["chart"], panel["overrides"]
    model = chart["model"]
    (series,) = model["series"]
    category = model["axes"][0]["category_column"]
    assert category == series["x"]
    columns = copy.deepcopy(model["dataset"]["columns"])
    xs, ys = columns[category], columns[series["y"]]
    assert len(xs) == len(ys) == 19 and sum(ys) == 500
    bars, texts = marks(_render(client, chart, baseline, file=file))
    assert texts == xs + ["0", "20", "40", "60", "80", "Frequency"]
    # Origins of the native polygons in the Viewer's original page, in 1/600 inches.
    lefts = [
        924,
        1386,
        1617,
        1848,
        2079,
        2310,
        2541,
        2772,
        3003,
        3234,
        3465,
        3696,
        3926,
        4157,
        4388,
        4619,
    ]
    tops = [
        2634,
        2554,
        2554,
        2500,
        2152,
        1429,
        839,
        625,
        1080,
        545,
        920,
        1643,
        2286,
        2340,
        2500,
        2581,
    ]
    assert list(bars) == [i for i, count in enumerate(ys) if count != 0]
    for (box, fill, stroke), x, y in zip(bars.values(), lefts, tops, strict=True):
        assert box[:2] == pytest.approx([x * 0.12, y * 0.12], abs=0.061)
        assert fill == stroke == "#0073c2"

    xs[:5] = ["001", "NaN", "Long-" + "m" * 62, "粒径≤22", "粒径≤22"]
    ys[4] = 15
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    assert chart["model"]["dataset"]["columns"] == columns
    edits = [
        *baseline,
        dict(gid="axes_0.barseries_0", prop="bar_width", value=0.72),
        dict(gid="axes_0.barseries_0", prop="facecolor", value="#555a99"),
    ]
    for edge in (None, "#f42635"):
        if edge:
            edits.append(dict(gid="axes_0.barseries_0", prop="edgecolor", value=edge))
        hot = _render(client, chart, edits, file=file)
        edited_bars, texts = marks(hot)
        assert texts == list(dict.fromkeys(xs)) + ["0", "20", "40", "60", "80", "Frequency"]
        # Overlapping bars remain two editable rows with their individual counts.
        for i, box in [(3, (1372, 2554, 1538, 2661)), (4, (1372, 2259, 1538, 2661))]:
            assert edited_bars[i][0] == pytest.approx([v * 0.12 for v in box], abs=0.061)
            assert edited_bars[i][1:] == ("#555a99", edge or "#555a99")
        response = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        copy_file, cold = open_page(read_origin_copy(saved))
        assert cold["chart"]["model"]["dataset"]["columns"] == columns
        assert marks(_render(client, cold["chart"], cold["overrides"], file=copy_file)) == marks(
            hot
        )


def test_previous_origin_box_document_keeps_its_stored_summary_when_saving(project, monkeypatch):
    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/penguins_box.opju").read_bytes()
    with monkeypatch.context() as patch:
        read = originsave.origin_render
        patch.setattr(
            originsave,
            "origin_render",
            lambda *a, **kw: read(*a, **kw, native_box_summaries=False),
        )
        imported = client.post("/api/assets/import?name=Box.opju", data=original).get_json()
    panel = imported["imported_chart"]
    chart = panel["chart"]
    assert not any("box_summary" in sr for sr in chart["model"]["series"])
    edits = panel["overrides"] + [dict(gid="axes_0.fill_0", prop="facecolor", value="#89283A")]
    hot = _render(client, chart, edits, file=imported["id"])
    result = post_origin_copy(client, imported["id"], panel, chart=chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    reopened = client.post(
        "/api/assets/import?name=EditedBox.opju",
        data=read_origin_copy(saved),
    ).get_json()
    cold = reopened["imported_chart"]["chart"]["model"]
    assert cold["dataset"] == chart["model"]["dataset"]
    assert any("box_summary" in sr for sr in cold["series"])
    assert cold["series"][0]["style"]["facecolor"] == "#89283A"


@pytest.mark.parametrize("archived", [False, True], ids=["current", "archived"])
def test_i_shape_native_copy_keeps_box_pens_independent_of_observation_inks(
    project, monkeypatch, archived
):

    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/IShape.opju").read_bytes()

    upload = partial(import_origin_page, client, "IShape.opju")

    import_page = originchart.import_selected_page

    def older_import(*args, **kwargs):
        result = import_page(*args, **kwargs)
        model = result[1]["model"]
        cells = model["dataset"]["columns"]
        for sr in model["series"]:
            if summary := sr.get("stored_box_summary"):
                n = len(cells[sr["y"]])
                key = sr["x"].removesuffix("1") + str(n)
                cells[key] = cells[sr["x"]] * n
                summary["positions"].append(key)
                sr["x"] = key
        model["data_digest"] = chartmodel.digest_of(model["dataset"])
        return result

    with monkeypatch.context() as fixture:
        if archived:
            fixture.setattr(originchart, "import_selected_page", older_import)
        source, page = upload(original)
    chart = page["chart"]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book1_A"][0] = 89
    columns["Book1_A"].extend([54, 54])
    table = worksheet_tsv(columns, pad=True)
    response = post_origin_binding(client, source, chart, dataset_text=table)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    # 89 lies above Q3 + 1.5 IQR (88.5). This graph explicitly uses the sample maximum.
    for name in ("plot1_whiskers", "plot1_extrema", "plot1_percentiles"):
        columns[name] = [33, 89]
    columns["plot1_mean"] = [5204 / 95]
    assert chart["model"]["dataset"]["columns"] == columns
    edits = page["overrides"] + [
        dict(gid="axes_0.lines_0", prop="color", value="#06BBBB"),
        dict(gid="axes_0.lines_6", prop="markerfacecolor", value="#0834FC"),
        dict(gid="axes_0.lines_6", prop="markeredgecolor", value="#BC0291"),
        dict(gid="axes_0.lines_0", prop="linewidth", value=4),
        dict(gid="axes_0.lines_9", prop="linewidth", value=3),
        # The spine has its own pen: it starts hidden (zero width) and can be turned on.
        dict(gid="axes_0.lines_1", prop="linewidth", value=1.5),
    ]
    hot = _render(client, chart, edits, file=source)
    res = post_origin_copy(client, source, page, chart=chart, patches=edits, render=hot)
    assert res.status_code == 201, res.get_json()
    copy_info = res.get_json()
    file, cold = upload(read_origin_copy(copy_info))
    replay = _render(client, cold["chart"], cold["overrides"], file=file)
    current = cold["chart"]["model"]
    if archived:
        for sr in chart["model"]["series"]:
            if "stored_box_summary" in sr:
                del columns[sr["x"]]
    assert current["dataset"]["columns"] == columns
    observation = next(s for s in current["series"] if s["id"] == "plot1_observations")
    assert chartmodel.series_coordinates(observation, columns) == ([1] * 95, columns["Book1_A"])
    styles = {s["id"]: s["style"] for s in cold["chart"]["model"]["series"]}
    assert styles["plot1"] == dict(color="#06BBBB", linewidth=4)
    assert styles["plot1_caps"]["linewidth"] == 3
    assert styles["plot1_stem"]["linewidth"] == 1.5
    assert styles["plot2"]["color"] == "#F14040"
    assert styles["plot1_observations"]["markerfacecolor"] == "#0834FC"
    assert styles["plot1_observations"]["markeredgecolor"] == "#BC0291"
    for i in range(5):
        for j, width in ((0, 4), (1, 1.5), (2, 3)):
            gid = f"axes_0.lines_{7 * i + j}"
            assert (
                _values(_element(replay, gid))["linewidth"]
                == _values(_element(hot, gid))["linewidth"]
                == width
            )


def test_notched_box_shared_edits_survive_a_native_copy(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Notch.opju").read_bytes()

    upload = partial(import_origin_page, client, "Notch.opju")

    asset, page = upload(raw)
    chart = page["chart"]
    rows = {
        k: v.copy()
        for k, v in chart["model"]["dataset"]["columns"].items()
        if k.startswith("Book1_")
    }
    rows["Book1_A"][0] = 4.25
    table = worksheet_tsv(rows)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    updated = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.fill_1", prop="facecolor", value="#19AC65"),
        dict(gid="axes_0.lines_6", prop="color", value="#A80C50"),
        dict(gid="axes_0.fill_2", prop="alpha", value=0.5),
        dict(gid="axes_0.lines_4", prop="linewidth", value=4.0),
    ]
    hot = _render(client, updated, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=updated, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    file = response.get_json()
    new_asset, cold = upload(read_origin_copy(file))
    assert updated["model"]["dataset"] == cold["chart"]["model"]["dataset"]
    state = _render(client, cold["chart"], cold["overrides"], file=new_asset)
    assert hot["svg"] == state["svg"]
    for i in range(3):
        box = _values(_element(state, f"axes_0.fill_{i}"))
        assert box["edgecolor"].upper() == "#A80C50"
        assert box["alpha"] == 0.5  # The property inspector displays two decimal places.
        assert _values(_element(state, f"axes_0.lines_{6 * i + 4}"))["linewidth"] == 4
    assert _values(_element(state, "axes_0.fill_1"))["facecolor"].upper() == "#19AC65"
    model = cold["chart"]["model"]
    assert model["series"][0]["style"]["alpha"] == pytest.approx(128 / 255)
    outliers = next(
        s for s in model["series"] if s["y"] == "Book1_A" and s["notched_box"]["part"] == "outliers"
    )
    assert 4.25 in chartmodel.series_coordinates(outliers, model["dataset"]["columns"])[1]


def test_connected_box_data_ink_and_pen_settings_survive_native_reopen(project):
    import statistics

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/MeanConnBox.opju").read_bytes()

    upload = partial(import_origin_page, client, "MeanConnBox.opju")

    asset, page = upload(raw)
    chart = page["chart"]
    tick_weight = {
        p["gid"]: p["value"]
        for p in page["overrides"]
        if p["prop"] == "weight" and p["gid"].endswith("ticks")
    }
    assert tick_weight == {"axes_0.xticks": "bold", "axes_0.yticks": "bold"}
    rows = {
        k: v.copy()
        for k, v in chart["model"]["dataset"]["columns"].items()
        if k.startswith("Book1_")
    }
    rows["Book1_B"][0] = 240
    table = worksheet_tsv(rows)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    updated = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.xticks", prop="weight", value="normal"),
        dict(gid="axes_0.xticks", prop="style", value="italic"),
        dict(gid="axes_0.yticks", prop="style", value="italic"),
        dict(gid="axes_0.fill_2", prop="edgecolor", value="#1F7A4C"),
        dict(gid="axes_0.fill_3", prop="facecolor", value="#AC5AA6"),
        dict(gid="axes_0.lines_0", prop="linewidth", value=1.5),
        dict(gid="axes_0.lines_2", prop="linewidth", value=2),
        dict(gid="axes_0.lines_30", prop="markersize", value=12),
        dict(gid="axes_0.lines_30", prop="markerfacecolor", value="#A12E6A"),
        dict(gid="axes_0.lines_30", prop="linewidth", value=3),
        dict(gid="axes_0.lines_30", prop="color", value="#69438A"),
        dict(gid="axes_0.lines_30", prop="linestyle", value="--"),
    ]
    hot = _render(client, updated, edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=updated, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    receipt = result.get_json()
    _, reopened = upload(read_origin_copy(receipt))
    faces = {
        (p["gid"], p["prop"]): p["value"]
        for p in reopened["overrides"]
        if p["gid"].endswith("ticks") and p["prop"] in ("weight", "style")
    }
    assert faces == {
        ("axes_0.xticks", "style"): "italic",
        ("axes_0.yticks", "style"): "italic",
        ("axes_0.yticks", "weight"): "bold",
    }
    model = reopened["chart"]["model"]
    series = {s["id"]: s for s in model["series"]}
    data = model["dataset"]["columns"]
    assert data == updated["model"]["dataset"]["columns"]
    assert chartmodel.series_coordinates(series["means"], data)[1] == pytest.approx(
        [statistics.mean(r) for r in rows.values()]
    )
    assert chartmodel.series_coordinates(series["plot2_outliers"], data)[1] == [240]
    assert (
        series["plot1_lower"]["style"]["linewidth"],
        series["plot1_low_cap"]["style"]["linewidth"],
    ) == (1.5, 2)
    assert series["means"]["style"] == dict(
        color="#69438A",
        linewidth=3,
        linestyle="--",
        marker="o",
        markersize=12,
        markeredgewidth=0,
        markerfacecolor="#A12E6A",
    )
    assert series["plot3"]["style"]["edgecolor"] == "#1F7A4C"
    assert series["plot4"]["style"]["facecolor"] == "#AC5AA6"
    assert [series[f"plot{i}"]["style"]["face_tint"] for i in (1, 2, 3, 5, 6)] == [65] * 5


def test_component_box_native_copy_replays_worksheet_and_linked_symbol_edits(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxStyle.opju").read_bytes()

    def upload(name, blob):
        return import_origin_page(client, f"{name}.opju", blob)

    asset, page = upload("Box", raw)
    chart = page["chart"]
    samples = {
        k: v.copy()
        for k, v in chart["model"]["dataset"]["columns"].items()
        if k.startswith("Book1_")
    }
    samples["Book1_A"][:2] = [2, 30]
    rows = [
        "\t".join(samples),
        *("\t".join(map(str, row)) for row in zip(*samples.values(), strict=True)),
    ]
    response = post_origin_binding(client, asset, chart, dataset_text="\n".join(rows))
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_14", prop="marker", value="s"),
        dict(gid="axes_0.lines_23", prop="markersize", value=13.5),
        dict(gid="axes_0.lines_13", prop="markersize", value=7),
        dict(gid="axes_0.fill_0", prop="edgecolor", value="#913468"),
        dict(gid="axes_0.lines_4", prop="linewidth", value=3.5),
        dict(gid="axes_0.legend.texts_2", prop="text", value="Median"),
    ]
    hot = _render(client, chart, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    fresh, reopened = upload("Reopened", saved)
    cold = reopened["chart"]
    series = {s["id"]: s for s in cold["model"]["series"]}
    data = cold["model"]["dataset"]["columns"]
    assert data == chart["model"]["dataset"]["columns"]
    assert [
        chartmodel.series_coordinates(series["plot1_" + part], data)[1]
        for part in ("inner_outliers", "extreme_outliers")
    ] == [[30], [2]]
    assert series["plot1_inner_outliers"]["style"]["marker"] == "s"
    assert series["plot1_inner_outliers"]["style"]["markersize"] == 13.5
    assert series["plot1_mean"]["style"]["markersize"] == 7
    assert series["plot1_median"]["style"]["linewidth"] == 3.5
    assert series["plot1"]["style"]["edgecolor"] == "#913468"
    assert cold["binding"]["legend"][0]["entries"][2] == dict(
        index=2, series="plot1_median", label="Median"
    )

    def pixels(ident, document, patches):
        result = client.post(
            "/api/engine/preview_png", json=dict(id=ident, chart=document, patches=patches, w=1600)
        )
        assert result.status_code == 200, result.get_json()
        return result.data

    assert pixels(asset, chart, edits) == pixels(fresh, cold, reopened["overrides"])


def test_horizontal_quartiles_keep_native_positions_and_shared_pens_after_worksheet_edits(project):
    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab/HorBox.opju"
    raw = fixture.read_bytes()

    upload = partial(import_origin_page, client, "HorBox.opju")

    def verify(view, edited):
        root = ET.fromstring(view["svg"])
        fill = "#43b49a" if edited else "#b177de"
        ink = "#662614" if edited else "#515151"
        # Windows Origin Viewer Copy Page, at 600 dpi. Each row describes the
        # two quartiles, whisker ends, median and mean of the opened OPJU.
        native = [
            (2141, 2504, 2076, 3002, 2291, 2352),
            (2578, 3072, 2280, 3398, 2720, 2816)
            if edited
            else (2577, 3064, 2280, 3398, 2718, 2792),
            (2261, 2897, 1922, 3851, 2533, 2624)
            if edited
            else (2085, 2722, 1747, 3676, 2358, 2448),
            (3129, 3958, 2867, 4921, 3374, 3543),
            (2523, 2919, 2347, 3491, 2701, 2738),
        ]
        outlier_counts = [0, int(edited), 9, 2, 4]
        for i, (q1, q3, low, high, median, mean) in enumerate(native):
            body = root.find(f".//*[@id='axes_0.fill_{i}']")
            assert f"fill: {fill}" in body.find(".//{*}use").get("style")
            assert f"stroke: {ink}" in body.find(".//{*}path").get("style")
            y = (3753, 3046, 2339, 1632, 925)[i]
            top, bottom = ((3668, 3837), (2961, 3131), (2254, 2424), (1547, 1717), (841, 1010))[i]
            lines = [root.find(f".//*[@id='axes_0.lines_{6 * i + j}']") for j in range(6)]
            for line, points in zip(
                lines[:3],
                ((q1, y, low, y), (q3, y, high, y), (median, top, median, bottom)),
                strict=True,
            ):
                path = line.find("{*}path")
                actual = list(map(float, NUMBER.findall(path.get("d"))))
                expected = [v * 0.12 for v in points]
                if points[0] == points[2]:
                    expected = [*expected[2:], *expected[:2]]
                assert actual == pytest.approx(expected, abs=0.13)
                assert f"stroke: {ink}" in path.get("style")
            symbol = lines[3].find(".//{*}use")
            assert (float(symbol.get("x")), float(symbol.get("y"))) == pytest.approx(
                (mean * 0.12, y * 0.12), abs=0.13
            )
            assert ("#33aacc" if edited else "#ffffff") in symbol.get("style")
            marks = [mark for line in lines[4:] for mark in line.findall(".//{*}use")]
            assert len(marks) == outlier_counts[i]
            if edited and i == 1:
                assert not lines[4].findall(".//{*}use")
                assert float(marks[0].get("x")) == pytest.approx(5429 * 0.12, abs=0.13)

    asset, panel = upload(raw)
    chart, overrides = panel["chart"], panel["overrides"]
    verify(_render(client, chart, overrides, file=asset), False)
    columns = chart["model"]["dataset"]["columns"]
    sheet = {k: v.copy() for k, v in columns.items() if k.startswith("Book1_")}
    assert [len(v) for v in sheet.values()] == [264, 124, 415, 283, 408]
    sheet["Book1_B"][1] = 9.75
    sheet["Book1_C"] = [v + 0.4 for v in sheet["Book1_C"]]
    tsv = worksheet_tsv(sheet, pad=True)
    bind = post_origin_binding(client, asset, chart, dataset_text=tsv)
    assert bind.status_code == 200, bind.get_json()
    changed = bind.get_json()
    edits = [
        *overrides,
        *[
            dict(gid="axes_0." + gid, prop=prop, value=value)
            for gid, prop, value in (
                ("fill_2", "facecolor", "#43B49A"),
                ("lines_1", "color", "#662614"),
                ("lines_1", "linewidth", 2.5),
                ("lines_9", "markerfacecolor", "#33AACC"),
                ("lines_15", "markersize", 8),
                ("lines_9", "marker", "s"),
                ("lines_16", "marker", "v"),
                ("lines_16", "markersize", 7),
            )
        ],
    ]
    hot = _render(client, changed, edits, file=asset)
    verify(hot, True)
    copy_request = post_origin_copy(client, asset, panel, chart=changed, patches=edits, render=hot)
    assert copy_request.status_code == 201, copy_request.get_json()
    result = copy_request.get_json()
    saved = read_origin_copy(result)
    second, cold = upload(saved)
    assert cold["chart"]["model"]["dataset"] == changed["model"]["dataset"]
    verify(_render(client, cold["chart"], cold["overrides"], file=second), True)


def test_marginal_histogram_edits_rebuild_the_box_bins_and_statistical_guides(project):
    from tavotto.engine import chartmodel, documentassets

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxHist.opju").read_bytes()

    upload = partial(import_origin_page, client, "BoxHist.opju")

    asset, page = upload(raw)
    chart = page["chart"]
    model = chart["model"]
    source = model["dataset"]["columns"]["Book1_A"]
    assert len(source) == 261
    values = source + [1660] * 15 + [5450.125]
    bound = post_origin_binding(
        client, asset, chart, dataset_text="Book1_A\n" + "\n".join(map(str, values))
    )
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_2", prop="color", value="#8822CC"),
        dict(gid="axes_0.fill_0", prop="facecolor", value="#C1DCC2"),
        dict(gid="axes_0.lines_4", prop="color", value="#008080"),
        dict(gid="axes_0.lines_5", prop="linewidth", value=2),
    ]
    hot = _render(client, chart, edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    exported = result.get_json()
    copy_bytes = read_origin_copy(exported)
    cold_asset, cold = upload(copy_bytes)
    cold_model = cold["chart"]["model"]
    columns = cold_model["dataset"]["columns"]
    assert columns["Book1_A"] == values
    plots = {s["id"]: s for s in cold_model["series"]}
    xs, heights = chartmodel.series_coordinates(plots["histogram"], columns)
    assert xs == list(range(1550, 5500, 100))
    counts = [sum(mid - 50 <= v < mid + 50 for v in values) for mid in xs]
    assert heights == pytest.approx([n / max(counts) * 0.38 for n in counts])
    assert plots["plot1"]["style"]["facecolor"] == "#C1DCC2"
    assert plots["histogram"]["style_sources"]["facecolor"] == "plot1"
    assert plots["plot1_median"]["style"]["color"] == "#8822CC"
    assert plots["reference_4"]["style"]["color"] == "#008080"
    assert plots["reference_5"]["style"]["linewidth"] == 2
    labels = {
        t["data_anchor"]["percentile"]: t
        for t in cold_model["texts"]
        if t.get("data_anchor", {}).get("axis_fraction")
    }
    assert set(labels) == {0, 25, 50, 75, 100}
    assert chartmodel.series_coordinates(plots["reference_6"], columns)[0] == [5450.125, 5450.125]
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_asset)
    assert labels[100]["data_anchor"]["decimal_places"] == 2
    for state in (hot, replay):
        assert _values(_element(state, "fig.texts_1"))["text"] == "5450.13"
        # Origin 2027 rounds the box's own labels to two places as well.
        assert _values(_element(state, "fig.texts_11"))["text"] == "5450.13"
        assert _values(_element(state, "axes_0.barseries_0"))["facecolor"].lower() == "#c1dcc2"
    # A second save through the other owner removes the brush from both objects.
    clear = [*cold["overrides"], dict(gid="axes_0.barseries_0", prop="facecolor", value="none")]
    second_view = _render(client, cold["chart"], clear, file=cold_asset)
    for gid in ("axes_0.fill_0", "axes_0.barseries_0"):
        assert _values(_element(second_view, gid))["facecolor"] == "none"
    cleared = post_origin_copy(
        client, cold_asset, cold, chart=cold["chart"], patches=clear, render=second_view
    )
    assert cleared.status_code == 201, cleared.get_json()
    second = cleared.get_json()
    _, again = upload(read_origin_copy(second))
    assert again["chart"]["model"]["series"][0]["style"]["facecolor"] == "none"
    assert again["chart"]["model"]["dataset"]["columns"] == columns
    # Saving a copy keeps the uploaded OPJU available for an independent edit.
    archive = documentassets.source_directory(root / "tavottofile", create=False)
    assert (archive / (page["origin_source"]["sha256"] + ".opju")).read_bytes() == raw


def test_distribution_areas_follow_observations_and_reopen_with_native_styles(project):
    import json

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    reference = json.loads((fixtures / "distribution-area-viewer.json").read_text())

    upload = partial(import_origin_page, client, "Distributions.opju")

    def compare(page, mode):
        chart = page["chart"]
        model = chart["model"]
        series = model["series"]
        columns = model["dataset"]["columns"]
        assert model["axes"][0]["rect"] == pytest.approx([114, 150.12, 579.84, 297.6])
        assert model["axes"][0]["ylabel"] == "Density" and model["axes"][0]["xlabel"] == "% (?X)"
        entries = chart["binding"]["legend"][0]["entries"]
        assert [e["series"] for e in entries] == ["plot1", "plot2", "plot3"]
        assert [e["label"] for e in entries] == [
            "Americas",
            "Europe" if mode == "original" else "Europe edited",
            "Asia",
        ]
        assert dict(gid="axes_0.legend", prop="ncol", value=3) in page["overrides"]
        assert len(series) == 6
        for i, ref in enumerate(reference[mode]["curves"]):
            area, outline = series[2 * i : 2 * i + 2]
            assert (area["kind"], outline["kind"]) == ("band", "line")
            assert area["x"] == area["y"] == outline["x"] == outline["y"]
            assert area["histogram_normal"] == outline["histogram_normal"]
            assert len(columns[area["x"]]) == 500
            x, y = chartmodel.series_coordinates(area, columns, model["axes"][0])
            # Native Copy Page uses 600 units/inch, clipped to the plot frame.
            points = np.asarray(ref["points"])
            where = (points[:, 0] - 950) * (46 / 4832) + 16
            native_height = (3731 - points[:, 1]) * 0.12
            observed = np.interp(where, x, y) * (297.6 / 0.11)
            assert np.max(np.abs(observed - native_height)) < 0.24
            b, g, r, a = bytes.fromhex(ref["brush_bgra"])
            assert area["style"]["facecolor"].upper() == f"#{r:02X}{g:02X}{b:02X}"
            assert series[0]["style"]["alpha"] == pytest.approx(a / 255)
        (pen,) = reference[mode]["pens"]
        b, g, r, _ = bytes.fromhex(pen[0])
        assert series[1]["style"]["color"].upper() == f"#{r:02X}{g:02X}{b:02X}"
        assert abs(series[1]["style"]["linewidth"] - pen[1] * 0.12) <= 0.06
        return columns

    raw = (fixtures / "DistributionArea.opju").read_bytes()
    asset, page = upload(raw)
    cols = compare(page, "original")
    chart = page["chart"]
    values = {**cols, "Book125_A": [v + 3 for v in cols["Book125_A"]]}
    text = "\n".join(
        [",".join(values), *[",".join(map(str, row)) for row in zip(*values.values(), strict=True)]]
    )
    response = post_origin_binding(client, asset, chart, dataset_text=text)
    assert response.status_code == 200, response.get_json()
    chart = response.get_json()
    edits = [
        *page["overrides"],
        *[
            dict(gid=gid, prop=prop, value=value)
            for gid, prop, value in (
                ("axes_0.fill_1", "facecolor", "#7234B6"),
                ("axes_0.fill_1", "alpha", 0.6),
                ("axes_0.lines_1", "linewidth", 2.0),
                ("axes_0.lines_1", "color", "#332211"),
                ("axes_0.legend.texts_1", "text", "Europe edited"),
            )
        ],
    ]
    hot = _render(client, chart, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    cold_id, cold = upload(read_origin_copy(result))
    assert compare(cold, "edited") == values
    reopened = _render(client, cold["chart"], cold["overrides"], file=cold_id)
    assert reopened["svg"] == hot["svg"]


def test_distribution_rejects_a_stale_native_histogram():

    raw = (Path(__file__).parent / "fixtures/origin/originlab/DistributionArea.opju").read_bytes()
    _, _, records = opju.read_graphs(raw)
    source = records["Book125_A"]
    first = opju._column(raw, source, 500)[0]
    span, packet = originworksheet._rewrite_column(raw, source, {0: first + 3})
    stale = originwrite._assemble(raw, {span: packet})
    with pytest.raises(opju.OriginFormatError, match="differs from worksheet"):
        originchart.import_page(stale, dict(tavotto="test", matplotlib="test", numpy="test"))


def test_split_violin_page_preserves_native_contours_and_source_observations(project):
    import json

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    raw = (fixtures / "ViolinSplitConf.opju").read_bytes()
    reference = json.loads((fixtures / "split-violin-viewer.json").read_text())

    upload = partial(import_origin_page, client, "Split.opju")

    def check(rendered, changed):
        svg = ET.fromstring(rendered["svg"])
        for i, original in enumerate(reference["original"]):
            axis, month = divmod(i, 3)
            expected = reference["edited_oct_ca"] if changed and i == 0 else original
            body = svg.find(f".//*[@id='axes_{axis}.fill_{month}']")
            path = body.find(".//" + NS + "path").get("d")
            # The native EMF+ contour and the GDI centreline use one pen.
            assert path.split()[-1] == "z"
            arc = np.array(NUMBER.findall(path), dtype=float).reshape(-1, 2)
            brush = body.find(".//" + NS + "use")
            arc += [float(brush.get(k)) for k in ("x", "y")]
            assert ("#147951" if changed and axis == 0 else original["fill"]) in brush.get("style")
            assert arc[[0, -1]] == pytest.approx(np.array(expected["tips"]) * 0.12, abs=0.20)
            observed = np.array(expected["contour"]) * 0.12
            branch = arc[-2:0:-1]
            assert np.interp(observed[:, 1], branch[:, 1], branch[:, 0]) == pytest.approx(
                observed[:, 0], abs=0.20
            )
            line = svg.find(f".//*[@id='axes_{axis}.lines_{2 * month}']/{NS}path")
            ends = np.array(NUMBER.findall(line.get("d")), dtype=float).reshape(2, 2)
            assert ends == pytest.approx(np.array(expected["line"]) * 0.12, abs=0.07)
            assert f"stroke-width: {3 if changed and axis == 0 else 1.5}" in line.get("style")
            point = svg.find(f".//*[@id='axes_{axis}.lines_{2 * month + 1}']//{NS}use")
            glyph = svg.find(
                ".//*[@id='" + point.get("{http://www.w3.org/1999/xlink}href")[1:] + "']"
            )
            # First vertex of the circle glyph is at its Y radius. Viewer
            # measured 78 or 154 device units for nominal sizes 8 and 16.
            diameter = 2 * abs(float(glyph.get("d").split()[2]))
            assert diameter == pytest.approx(
                (154 if changed and axis == 0 else 78) * 0.12, abs=0.13
            )
            assert ("#006699" if changed and axis == 1 else "#404040") in point.get("style")
            assert [float(point.get(k)) for k in ("x", "y")] == pytest.approx(
                np.array(expected["mean"]) * 0.12, abs=0.07
            )

    asset, page = upload(raw)
    chart = page["chart"]
    model = chart["model"]
    assert len(model["axes"]) == 2 and len(model["series"]) == 18
    measures = {k: v.copy() for k, v in model["dataset"]["columns"].items() if k.endswith("@2")}
    assert sum(map(len, measures.values())) == 81
    check(_render(client, chart, page["overrides"], file=asset), False)
    measures["Book1_A@2"][0] = 78
    bound = post_origin_binding(
        client, asset, chart, dataset_text=worksheet_tsv(measures, pad=True)
    )
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.fill_0", prop="facecolor", value="#147951"),
        dict(gid="axes_0.lines_2", prop="linewidth", value=3),
        dict(gid="axes_0.lines_3", prop="markersize", value=16),
        dict(gid="axes_1.lines_5", prop="color", value="#006699"),
    ]
    hot = _render(client, chart, edits, file=asset)
    check(hot, True)
    reply = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    receipt = reply.get_json()
    saved = read_origin_copy(receipt)
    for contents, first in ((raw, 54.5), (saved, 78)):
        records = opju.read_graphs(contents)[2]
        # Both the plotted result and the independent input to Origin's unstack
        # operation must carry the edit if the owner later recalculates it.
        for key in ("Book1_A", "Book1_A@2"):
            assert opju._column(contents, records[key], opju.MAX_JSON_NODES)[0] == first
    fresh, reopened = upload(saved)
    assert reopened["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    cold = _render(client, reopened["chart"], reopened["overrides"], file=fresh)
    check(cold, True)


def test_raincloud_edits_and_reopens_every_worksheet_dot_and_distribution(project):
    import gzip
    import json

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    original = manual_bins("raincloud")
    oracle = json.loads(gzip.decompress((fixtures / "raincloud-viewer.json.gz").read_bytes()))

    upload = partial(import_origin_page, client, "Cloud.opju")

    def compare(rendered, groups):
        svg = ET.fromstring(rendered["svg"])
        assert sorted(t.text for t in svg.iter(NS + "text")) == sorted(
            ["2", "4", "6", "8", "10", *"ABCDE"]
        )

        def positions(uses):
            return np.array([[float(u.get("x")), float(u.get("y"))] for u in uses])

        def coords(path):
            return np.array(NUMBER.findall(path.get("d")), dtype=float).reshape(-1, 2)

        for i, ref in enumerate(groups):
            body = svg.find(f".//*[@id='axes_0.fill_{i}']")
            fill = body.find(".//" + NS + "use")
            assert ref["fill"] in fill.get("style")
            contour = coords(body.find(".//" + NS + "path")) + positions([fill])
            assert contour[[0, -1]] == pytest.approx(np.array(ref["tips"]) * 0.12, abs=0.11)
            branch = contour[1:-1]
            native = np.array(ref["contour"]) * 0.12
            assert np.interp(native[:, 0], branch[:, 0], branch[:, 1]) == pytest.approx(
                native[:, 1], abs=0.16
            )
            interval = svg.find(f".//*[@id='axes_0.lines_{3 * i}']/{NS}path")
            assert coords(interval) == pytest.approx(np.array(ref["interval"]) * 0.12, abs=0.065)
            mean = svg.findall(f".//*[@id='axes_0.lines_{3 * i + 1}']//{NS}use")
            assert positions(mean)[0] == pytest.approx(np.array(ref["mean"]) * 0.12, abs=0.065)
            dots = svg.findall(f".//*[@id='axes_0.lines_{3 * i + 2}']//{NS}use")
            assert positions(dots) == pytest.approx(np.array(ref["dots"]) * 0.12, abs=0.065)
            assert all(ref["ink"] in dot.get("style") for dot in dots)
            glyph = svg.find(
                ".//*[@id='" + dots[0].get("{http://www.w3.org/1999/xlink}href")[1:] + "']"
            )
            assert abs(coords(glyph)[0, 1]) * 2 == pytest.approx(
                ref["dot_diameter"] * 0.12, abs=0.13
            )

    asset, page = upload(original)
    chart = page["chart"]
    assert len(chart["model"]["series"]) == 20
    columns = {
        k: v.copy()
        for k, v in chart["model"]["dataset"]["columns"].items()
        if not k.endswith("_seat")
    }
    assert list(map(len, columns.values())) == [264, 124, 415, 283, 408]
    compare(_render(client, chart, page["overrides"], file=asset), oracle["original"])
    columns["Book2_A"][0] = 5.25
    tsv = worksheet_tsv(columns, pad=True)
    bound = post_origin_binding(client, asset, chart, dataset_text=tsv)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.fill_0", prop="facecolor", value="#147951"),
        dict(gid="axes_0.lines_5", prop="color", value="#814297"),
        dict(gid="axes_0.lines_2", prop="markersize", value=4),
        dict(gid="axes_0.lines_6", prop="linewidth", value=2.4),
    ]
    hot = _render(client, chart, edits, file=asset)
    compare(hot, oracle["edited"])
    reply = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    saved = read_origin_copy(result)
    new_asset, reopened = upload(saved)
    assert reopened["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    compare(
        _render(client, reopened["chart"], reopened["overrides"], file=new_asset), oracle["edited"]
    )

    # Re-edit the reopened copy. The five mean symbols inherit the leader's
    # native shape even when the edit is made on the second series.
    again = [*reopened["overrides"], dict(gid="axes_0.lines_4", prop="marker", value="D")]
    shaped = _render(client, reopened["chart"], again, file=new_asset)
    response = post_origin_copy(
        client, new_asset, reopened, chart=reopened["chart"], patches=again, render=shaped
    )
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    again_asset, again_page = upload(read_origin_copy(receipt))
    output = _render(client, again_page["chart"], again_page["overrides"], file=again_asset)
    svg = ET.fromstring(output["svg"])
    for i in range(5):
        mark = svg.find(f".//*[@id='axes_0.lines_{3 * i + 1}']//{NS}use")
        glyph = svg.find(".//*[@id='" + mark.get("{http://www.w3.org/1999/xlink}href")[1:] + "']")
        vertices = np.array(NUMBER.findall(glyph.get("d")), float).reshape(-1, 2)
        # Windows Viewer measured a diamond 60 device units wide and high.
        assert np.ptp(vertices, axis=0) == pytest.approx([7.2, 7.2], abs=0.13)


@pytest.mark.parametrize(
    ("marker", "code", "strokes", "diameter"), [("+", 6, 2, 18), ("x", 7, 2, 20), ("*", 8, 4, 20)]
)
def test_raincloud_edit_retains_native_marker_arms_and_dormant_axis_pens(
    project, marker, code, strokes, diameter
):
    import numpy as np

    client, _ = project
    source = manual_bins("raincloud")
    reply = client.post("/api/assets/import?name=Rain.opju", data=source)
    assert reply.status_code == 201, reply.get_json()
    asset = reply.get_json()
    page = asset["imported_chart"]
    edits = [*page["overrides"], dict(gid="axes_0.lines_5", prop="marker", value=marker)]
    hot = _render(client, page["chart"], edits, file=asset["id"])
    saved = post_origin_copy(
        client, asset["id"], page, chart=page["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    actual = read_origin_copy(result)
    (_, _, (start,), end), *_ = originchart.select_page(source, None)
    header, frame, _ = next(opju.plot_headers(source, start, end))
    changes = {}
    # Viewer needed only this group leader's shape byte. The mirrored axes
    # retain their dormant tick pens even when the visible dots change.
    originwrite.replace_header_fields(
        source, changes, opju.record_frame(source, frame), [(23, header[23:24], bytes([code]))]
    )
    assert _restore_primary_preview(actual, source) == originwrite._assemble(source, changes)
    svg = ET.fromstring(hot["svg"])
    for i, count in enumerate([264, 124, 415, 283, 408]):
        uses = svg.findall(f".//*[@id='axes_0.lines_{3 * i + 2}']//{NS}use")
        assert len(uses) == count
        glyph = svg.find(
            ".//*[@id='" + uses[0].get("{http://www.w3.org/1999/xlink}href")[1:] + "']"
        )
        path = glyph.get("d")
        assert path.count("M") == strokes
        vertices = np.array(NUMBER.findall(path), float).reshape(-1, 2)
        # Origin Viewer Copy Page gives the native endpoints at 600 dpi.
        assert np.ptp(vertices, axis=0) == pytest.approx(np.repeat(diameter * 0.12, 2), abs=0.12)


def test_raincloud_grid_dash_lengths_follow_native_page_units_and_edits(project):
    client, _ = project
    source = manual_bins("raincloud")

    load = partial(import_origin_page, client, "Rain.opju")

    def grid_runs(rendered):
        # Pick one complete native gridline on each axis. The same path
        # carries its effective pen and the starting phase on the page.
        paths = {}
        for path in ET.fromstring(rendered["svg"]).iter(NS + "path"):
            match = re.search(r"stroke-dasharray: ([^;]+)", path.get("style", ""))
            if not match:
                continue
            x, y, end_x, end_y = map(float, NUMBER.findall(path.get("d")))
            if x == end_x and abs(x - 1144 * 0.12) < 0.06:
                key, start, end = "vertical", y, end_y
            elif y == end_y and abs(y - 735 * 0.12) < 0.06:
                key, start, end = "horizontal", x, end_x
            else:
                continue
            paths[key] = (start, end, *map(float, match[1].split(",")))
        return paths

    asset, page = load(source)
    chart = page["chart"]
    native = grid_runs(_render(client, chart, page["overrides"], file=asset))
    # Independent Viewer Copy Page records, at the source page's 600 dpi.
    assert native.keys() == {"vertical"}
    assert native["vertical"] == pytest.approx([v * 0.12 for v in (285, 2758, 72, 65)])
    edits = [
        *page["overrides"],
        dict(gid="axes_0", prop="grid_linestyle", value="-."),
        dict(gid="axes_0", prop="grid_linewidth", value=3),
        dict(gid="axes_0", prop="grid_y", value=True),
    ]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    new_asset, reopened = load(read_origin_copy(receipt))
    cold = _render(client, reopened["chart"], reopened["overrides"], file=new_asset)
    actual = grid_runs(cold)
    assert actual == grid_runs(hot)
    assert actual.keys() == {"vertical", "horizontal"}
    for name, (start, end) in {"vertical": (285, 2758), "horizontal": (803, 4559)}.items():
        assert actual[name] == pytest.approx([v * 0.12 for v in (start, end, 163, 62, 44, 63)])


def test_raincloud_preserves_observations_when_saved_bin_counts_are_stale():
    import gzip
    import json

    import numpy as np

    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    original = manual_bins("raincloud")
    oracle = json.loads(gzip.decompress((fixtures / "raincloud-viewer.json.gz").read_bytes()))
    record = opju.read_graphs(original)[2]["Book2_A"]
    # Move one cell into a previously empty bin, without updating its saved
    # analysis. Origin Viewer paints 263 of the 264 source rows in this state.
    raw = originwrite._assemble(
        original, dict([originworksheet._rewrite_column(original, record, {0: 5.25})])
    )
    _, chart, _, _ = originchart.import_page(raw, dict(tavotto="t", matplotlib="m", numpy="n"))
    model = chart["model"]
    columns = model["dataset"]["columns"]
    dots = next(s for s in model["series"] if s["id"] == "plot1_dots")
    assert columns["Book2_A"][0] == 5.25 and len(columns["Book2_A"]) == 264

    def positions():
        xs, ys = chartmodel.series_coordinates(dots, columns)
        return np.column_stack(
            [803 + np.asarray(xs) * 3756 / 11, 285 + np.asarray(ys) * 2473 / 5.5]
        )

    assert positions() == pytest.approx(np.array(oracle["stale_first"]["dots"]), abs=0.501)
    columns["Book2_A"][0] = 0.75
    assert positions() == pytest.approx(np.array(oracle["extended_first"]["dots"]), abs=0.501)


def test_notched_box_mean_symbol_edits_survive_a_native_copy(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/Notch.opju").read_bytes()
    upload = partial(import_origin_page, client, "Notch.opju")
    asset, page = upload(raw)
    chart = page["chart"]
    scene = _render(client, chart, page["overrides"], file=asset)
    gid = "axes_0.lines_18"  # the first mean, after the six marks of each box
    assert _values(_element(scene, gid))["markerfacecolor"].upper() == "#FFFFFF"
    mean = next(
        x for x in chart["model"]["series"] if x.get("notched_box", {}).get("part") == "mean"
    )
    assert (mean["style"]["markeredgecolor"], mean["style"]["markeredgewidth"]) == ("#000000", 0.48)
    edits = [
        *page["overrides"],
        dict(gid=gid, prop="markersize", value=9),
        dict(gid=gid, prop="markerfacecolor", value="#C81E3A"),
    ]
    hot = _render(client, chart, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    new_asset, cold = upload(read_origin_copy(response.get_json()))
    state = _render(client, cold["chart"], cold["overrides"], file=new_asset)
    assert hot["svg"] == state["svg"]
    values = _values(_element(state, gid))
    assert values["markersize"] == 9
    assert values["markerfacecolor"].upper() == "#C81E3A"


def test_density_profiles_are_filled_with_their_group_colors_and_written_back(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/DistBoxData.opju").read_bytes()
    asset, panel = import_origin_page(client, "Dist.opju", raw)

    def fills(page):
        # Origin 2027 draws all four densities solid, in the colors of their groups.
        return [
            (s["style"]["facecolor"], s["style"]["edgecolor"])
            for s in page["chart"]["model"]["series"]
            if s.get("region", {}).get("shape") == "half_violin"
        ]

    drawn = fills(panel)
    assert [face for face, _ in drawn] == ["#5698C4", "#0A827C", "#AB827C", "#FA482E"]
    assert all(face == edge for face, edge in drawn)
    edits = [
        *panel["overrides"],
        dict(gid="axes_1.fill_1", prop="facecolor", value="#00AA00"),
        dict(gid="axes_1.fill_2", prop="edgecolor", value="#FF00FF"),
    ]
    chart = copy.deepcopy(panel["chart"])
    for _ in range(2):
        hot = _render(client, chart, edits, file=asset)
        reply = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
        if reply.status_code != 409:
            break
        for axis in chart["model"]["axes"]:
            axis.update(reply.get_json()["params"]["axes"].get(axis["id"], {}))
    assert reply.status_code == 201, reply.get_json()
    _, cold = import_origin_page(client, "Edited.opju", read_origin_copy(reply.get_json()))
    saved = fills(cold)
    assert saved[1] == ("#00AA00", "#0A827C") and saved[2] == ("#AB827C", "#FF00FF")


def test_sectioned_3d_frame_keeps_the_wall_border_through_a_copy(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/glStackedLineSymb.opju").read_bytes()
    upload = partial(import_origin_page, client, "glStackedLineSymb.opju")
    asset, page = upload(raw)
    chart = page["chart"]
    assert chart["model"]["axes"][0]["depth_projection"]["camera"]["side_wall"] is True
    scene = _render(client, chart, page["overrides"], file=asset)
    # Three sections, the floor and the wall are each outlined once.
    assert scene["svg"].count("stroke: #666666") == 5
    (gid,) = [e["gid"] for e in scene["manifest"]["elements"] if e["gid"] == "axes_0.lines_1"]
    edits = [*page["overrides"], dict(gid=gid, prop="linewidth", value=3)]
    hot = _render(client, chart, edits, file=asset)
    response = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    new_asset, cold = upload(read_origin_copy(response.get_json()))
    state = _render(client, cold["chart"], cold["overrides"], file=new_asset)
    assert hot["svg"] == state["svg"]


def test_sectioned_3d_frame_leaves_out_an_unverified_plane_border_and_says_so(monkeypatch):
    raw = (Path(__file__).parent / "fixtures/origin/originlab/glStackedLineSymb.opju").read_bytes()
    read = opju.lz4_object

    def hidden(*args, **kwargs):
        record = read(*args, **kwargs)
        if record[:4] == bytes.fromhex("52111111"):
            record = bytearray(record)
            record[444 + 74] = 1
            record = bytes(record)
        return record

    monkeypatch.setattr(opju, "lz4_object", hidden)
    pages = originchart.ProjectPages(raw)
    _, chart, _, omissions = originchart.import_view(
        raw, pages.select("Graph1"), dict(tavotto="t", matplotlib="m", numpy="n")
    )
    camera = chart["model"]["axes"][0]["depth_projection"]["camera"]
    assert "side_wall" not in camera and "drawing_overlay" in omissions
