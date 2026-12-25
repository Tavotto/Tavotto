"""Origin HTTP tests for calendar selections, arrows and task schedules."""

from __future__ import annotations

import copy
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
from tavotto.engine import opju, originchart, originwrite
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _png,
    _preview_on_white,
    _render,
    _restore_primary_preview,
    _values,
    project as _native_project,
)

project = _native_project


def test_origin_calendar_months_reflow_across_new_year_and_reopen(project):

    raw = (Path(__file__).parent / "fixtures/origin/originlab/TimeSeriesExplorer.opju").read_bytes()
    (_, _, (overview, detail), _), *_ = originchart.select_page(raw, None)
    start, end = opju.record_frame(raw, detail)
    record = bytearray(raw[detail:end])
    # Isolate the actual detail layer, retaining its calendar configuration and worksheet.
    for pos, value in ((103, bytes(1)), (171, bytes(2))):
        originwrite._replace_sparse(record, pos, value, allow_resize=True, prefix_size=3)
    raw = originwrite._assemble(
        raw,
        {
            (opju.record_frame(raw, overview)[0], start): b"",
            (start, end): b"\x80" + opju.encode_varint(len(record)) + record,
        },
    )
    client, _ = project

    upload = partial(import_origin_page, client, "Calendar.opju")

    def dates(render):
        return [
            _values(el)["text"]
            for el in render["manifest"]["elements"]
            if el["gid"].startswith("axes_0.xticklabels_")
        ]

    file, panel = upload(raw)
    chart = panel["chart"]
    assert "calendar_ticks" not in panel["omissions"]
    base = _render(client, chart, panel["overrides"], file=file)
    assert dates(base) == ["Aug\n2015", "Sep", "Oct"]
    patches = [
        *panel["overrides"],
        dict(gid="axes_0", prop="xlim", value=[2457340.25, 2457455.25]),
    ]
    hot = _render(client, chart, patches, file=file)
    assert dates(hot) == ["Dec\n2015", "Jan\n2016", "Feb", "Mar"]
    saved = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    copy = saved.get_json()
    cold_file, cold = upload(read_origin_copy(copy))
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_file)
    assert dates(replay) == dates(hot)
    assert (
        _png(client, cold["chart"], cold["overrides"], file=cold_file, expected_size=None)[0]["png"]
        == _png(client, chart, patches, file=file, expected_size=None)[0]["png"]
    )


def test_origin_time_series_selector_drives_and_saves_detail(project):

    raw = (Path(__file__).parent / "fixtures/origin/originlab/TimeSeriesExplorer.opju").read_bytes()
    client, _ = project

    upload = partial(import_origin_page, client, "Linked.opju")

    def event(data):
        fields = {}
        originchart.import_page(data, chart["model"]["engine"], fields=fields)
        (_, end), _, _ = fields["axes:layer1_axis", "x_span_0_pos_frac"]
        size, start = opju.varint(data, end + 5)
        return data[start : start + size]

    file, page = upload(raw)
    chart = page["chart"]
    base = page["overrides"]
    gid = "axes_0.patches_0"
    assert "native_range_controls" in page["omissions"]
    assert len(chart["model"]["dataset"]["columns"]["Book1_A"]) == 506
    assert len(chart["model"]["range_views"]) == 1
    assert b"OriginRangeSliderAfterMove" in event(raw)
    # Real horizontal mouse gestures supply both coordinates to the generic
    # rectangle editor, including a rounded height or an incidental Y movement.
    edits = [
        *base,
        dict(gid=gid, prop="pos_frac", value=[0.36, 0.88]),
        dict(gid=gid, prop="size_frac", value=[0.18, 0.1311]),
    ]
    hot = _render(client, chart, edits, file=file)
    expected = [2457306.574074074, 2457452.574074074]
    assert _values(_element(hot, "axes_1"))["xlim"] == pytest.approx(expected, abs=1e-8, rel=0)
    assert _values(_element(hot, "fig.texts_6"))["text"] == "10/11/2015 - 03/05/2016"
    assert _values(_element(hot, "fig.texts_0"))["text"].startswith("Range: Custom")
    assert _element(hot, gid)["shape_bounds"] == pytest.approx(
        [0.36, 4380 / 5700, 0.18, 747 / 5700]
    )
    result = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    copy = result.get_json()
    native = read_origin_copy(copy)
    fresh, cold = upload(native)
    assert event(native) == event(raw)
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert cold["chart"]["model"]["range_views"] == chart["model"]["range_views"]
    assert cold["chart"]["model"]["axes"][1]["xlim"] == pytest.approx(expected, abs=1e-8, rel=0)
    assert (
        _png(client, chart, edits, file=file, expected_size=None)[0]["png"]
        == _png(client, cold["chart"], cold["overrides"], file=fresh, expected_size=None)[0]["png"]
    )
    # A direct user edit of the detail or caption wins over the selector's default.
    override = [
        *edits,
        dict(gid="axes_1", prop="xlim", value=[2457340, 2457420]),
        dict(gid="fig.texts_6", prop="text", value="Winter window"),
    ]
    independent = _render(client, chart, override, file=file)
    assert _values(_element(independent, "axes_1"))["xlim"] == [2457340, 2457420]
    assert _values(_element(independent, "fig.texts_6"))["text"] == "Winter window"


def test_native_arrow_plot_binds_both_worksheet_endpoints_and_retains_independent_ink(project):
    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/arrow.opju").read_bytes()

    def upload(name, raw):
        return import_origin_page(client, f"{name}.opju", raw)

    def save(file, panel, chart, patches):
        rendered = _render(client, chart, patches, file=file)
        res = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=rendered)
        assert res.status_code == 201, res.get_json()
        receipt = res.get_json()
        return read_origin_copy(receipt)

    def check(svg, expected, shaft, dot, labels):
        root = ET.fromstring(svg)
        group = root.find(".//*[@id='axes_0.lines_0']")
        lines, heads = group.findall(NS + "path")
        points = [list(map(float, NUMBER.findall(p))) for p in lines.get("d").split("M")[1:]]
        triangles = [list(map(float, NUMBER.findall(p))) for p in heads.get("d").split("M")[1:]]
        symbols = group.findall(".//" + NS + "use")
        assert len(symbols) == len(points) == len(triangles) == 15
        assert shaft in lines.get("style") and shaft in heads.get("style")
        assert all(dot in item.get("style") for item in symbols)
        for row, triangle, marker in zip(points, triangles, symbols, strict=True):
            x, y, tip, end_y = row
            assert end_y == y and triangle[:2] == [tip, y]
            assert [float(marker.get("x")), float(marker.get("y"))] == [x, y]
            assert triangle[2] == triangle[4]
            assert triangle[2] - tip == pytest.approx(
                10.285714 if tip < x else -10.285714, abs=0.001
            )
            assert abs(triangle[3] - triangle[5]) == pytest.approx(7.2, abs=0.001)
        tick_labels = [
            el.find(NS + "text").text
            for el in root.iter()
            if el.get("id", "").startswith("axes_0.yticklabels_")
        ]
        assert tick_labels == labels
        # Measured from Origin Viewer's native 600-dpi vector page.
        for pair, device in zip(points[:2], expected, strict=True):
            assert pair == pytest.approx([v * 0.12 for v in device], abs=0.061)

    file, page = upload("arrows", original)
    chart = page["chart"]
    (series,) = chart["model"]["series"]
    assert (series["x"], series["y"], series["event_span"]["end_column"]) == (
        "Book1_B",
        "Book1_A",
        "Book1_C",
    )
    assert chart["model"]["axes"][0]["row_tick_labels"] == {"y": "Book1_A"}
    data = chart["model"]["dataset"]["columns"]
    assert len(data) == 3 and len(data["Book1_A"]) == 15
    before = _render(client, chart, page["overrides"], file=file)
    check(
        before["svg"],
        [[4374, 4038, 4998, 4038], [4239, 3795, 4689, 3795]],
        "#1a6fdf",
        "#1a6fdf",
        data["Book1_A"],
    )
    assert save(file, page, chart, page["overrides"]) == original
    data = {k: list(v) for k, v in data.items()}
    data["Book1_C"][0] = data["Book1_B"][0] - 10000
    data["Book1_C"][1] = data["Book1_B"][1]
    data["Book1_A"][0] = data["Book1_A"][1]
    text = worksheet_tsv(data)
    res = post_origin_binding(client, file, chart, dataset_text=text)
    assert res.status_code == 200, res.get_json()
    chart = res.get_json()
    edits = [
        *page["overrides"],
        dict(gid="axes_0.lines_0", prop="color", value="#853567"),
        dict(gid="axes_0.lines_0", prop="markerfacecolor", value="#246677"),
        dict(gid="axes_0.lines_0", prop="linewidth", value=3),
    ]
    edited = save(file, page, chart, edits)
    newfile, cold = upload("edited", edited)
    assert cold["chart"]["model"]["dataset"]["columns"] == data
    reopened = _render(client, cold["chart"], cold["overrides"], file=newfile)
    check(
        reopened["svg"],
        [[4374, 4038, 3700, 4038], [4239, 3795, 4239, 3795]],
        "#853567",
        "#246677",
        data["Book1_A"],
    )
    assert _values(_element(reopened))["linewidth"] == 3

    # When the X direction reverses, the native Y axis and its row labels move
    # to the right. A second save must resolve the physical edge on that copy.
    flipped = save(
        newfile,
        cold,
        cold["chart"],
        [*cold["overrides"], dict(gid="axes_0", prop="invert_x", value=True)],
    )
    revfile, rev = upload("reversed", flipped)
    right = _render(client, rev["chart"], rev["overrides"], file=revfile)
    row = ET.fromstring(right["svg"]).find(".//*[@id='axes_0.yticklabels_1']/" + NS + "text")
    assert "text-anchor: start" in row.get("style")
    assert float(row.get("x")) == pytest.approx(5653 * 0.12, abs=0.061)
    restored = save(
        revfile,
        rev,
        rev["chart"],
        [
            *rev["overrides"],
            dict(gid="axes_0", prop="invert_x", value=False),
            dict(gid="axes_0", prop="spine_left_color", value="#365799"),
        ],
    )
    endfile, end = upload("restored", restored)
    last = _render(client, end["chart"], end["overrides"], file=endfile)
    check(
        last["svg"],
        [[4374, 4038, 3700, 4038], [4239, 3795, 4239, 3795]],
        "#853567",
        "#246677",
        data["Book1_A"],
    )
    axis = next(el for el in last["manifest"]["elements"] if el["gid"] == "axes_0")
    assert _values(axis)["spine_left_color"] == "#365799"


def test_arrow_row_labels_follow_the_tick_arm_across_directions_and_fonts(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/arrow.opju").read_bytes()
    imported = client.post("/api/assets/import?name=labels.opju", data=raw)
    assert imported.status_code == 201, imported.get_json()
    asset = imported.get_json()
    panel = asset["imported_chart"]
    # The Viewer EMF stores the start and all character advances of each text run.
    # Their sum gives the right-aligned anchor, independently of local font choice.
    for direction, length, fontsize, visible, native_end in (
        ("out", 8, 18, True, 1035),
        ("out", 8, 30, True, 1035),
        ("out", 3, 18, True, 1108),
        ("out", 12, 18, True, 977),
        ("in", 8, 30, True, 1077),
        ("in", 12, 18, True, 1039),
        ("inout", 8, 18, True, 1094),
        ("out", 12, 18, False, 1039),
    ):
        patches = [
            *panel["overrides"],
            dict(gid="axes_0.yticks", prop="direction", value=direction),
            dict(gid="axes_0.yticks", prop="length", value=length),
            dict(gid="axes_0.yticks", prop="fontsize", value=fontsize),
            dict(gid="axes_0", prop="ticks_left", value=visible),
        ]
        page = _render(client, panel["chart"], patches, file=asset["id"])
        labels = [
            node
            for group in ET.fromstring(page["svg"]).iter()
            if group.get("id", "").startswith("axes_0.yticklabels_")
            for node in group.findall(NS + "text")
        ]
        assert len(labels) == 15
        assert all(
            float(node.get("x")) == pytest.approx(native_end * 0.12, abs=0.061) for node in labels
        )


@pytest.mark.parametrize("clip", [True, False])
def test_native_arrow_file_retains_clipping_at_a_cut_endpoint(project, clip):

    source = (Path(__file__).parent / "fixtures/origin/originlab/arrow.opju").read_bytes()
    if not clip:
        graph, *_ = originchart.select_page(source, None)
        begin = graph[2][0]
        frame, end = opju.record_frame(source, begin)
        layer = bytearray(source[begin:end])
        flags = opju.sparse(layer, 0, 139)
        originwrite._replace_sparse(layer, 138, bytes([flags[138] & ~1]), allow_resize=True)
        originwrite._replace_sparse(layer, 104, bytes([flags[104] & ~8]), allow_resize=True)
        source = originwrite._assemble(
            source, {(frame, end): b"\x80" + opju.encode_varint(len(layer)) + layer}
        )
    client, _ = project
    opened = client.post("/api/assets/import?name=clipping.opju", data=source)
    assert opened.status_code == 201, opened.get_json()
    asset = opened.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    assert chart["model"]["axes"][0]["line_frame"] == {
        "clip_to_frame": clip,
        "above_axes": not clip,
    }
    edited = [*panel["overrides"], dict(gid="axes_0", prop="xlim", value=[30000, 46000])]
    rgb = _preview_on_white(client, asset["id"], chart, edited, width=1600)
    # Viewer drew the shaft on either side of this boundary only with clipping off.
    assert rgb.getpixel((1350, 1005)) == (26, 111, 223)
    assert rgb.getpixel((1430, 1005)) == ((255, 255, 255) if clip else (26, 111, 223))


def test_date_midpoints_follow_the_edited_interval_and_undo():
    from matplotlib.figure import Figure

    from tavotto.engine import chartcalendar, tickmodel

    ax = Figure().subplots()
    ax.set_xlim(0, 42)
    policy = dict(unix_day=0, interval="days", label="mdy", step_days=21, midpoint=True)
    chartcalendar.install(ax.xaxis, policy)
    cfg = tickmodel.tick_cfg(ax, "x")
    for step, expected in ((14, [7, 21, 35]), (None, [10.5, 31.5])):
        cfg.update(major_mode="step" if step else None, major_step=step)
        tickmodel.apply_tick_model(ax, "x")
        assert list(ax.xaxis.get_minorticklocs()) == expected


def test_grouped_schedule_binds_each_task_and_reopens_with_native_geometry(project):
    client, _ = project
    source = Path(__file__).parent / "fixtures/origin/originlab/Gantt.opju"
    bars = "axes_0.barseries_0"

    upload = partial(import_origin_page, client, "schedule.opju")

    def save(file, panel, chart, patches, hot):
        response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        return upload(read_origin_copy(result))

    def inspect(hot, boxes, groups, dates, task, color, baseline):
        root = ET.fromstring(hot["svg"])
        assert list(map(float, root.get("viewBox").split())) == pytest.approx([0, 0, 460.8, 345.6])

        def labels(prefix):
            return [
                text.text
                for el in root.iter()
                if el.get("id", "").startswith(prefix)
                for text in el.findall("{*}text")
            ]

        assert labels("axes_0.yticklabels_") == groups
        assert labels("axes_0.xticklabels_") == dates
        for i in range(len(dates)):
            label = root.find(f".//*[@id='axes_0.xticklabels_{i}']/{{*}}text")
            assert float(label.get("y")) == pytest.approx(baseline * 0.12, abs=0.16)

        assert labels("fig.texts_") == [task, *(f"item{i}" for i in range(2, 9))]
        for i, box in enumerate(boxes):
            path = root.find(f".//*[@id='{bars}.bar_{i}']/{{*}}path")
            if i in (0, 1):
                assert "fill: " + color in path.get("style")
            coords = list(map(float, NUMBER.findall(path.get("d"))))
            assert [
                min(coords[::2]),
                min(coords[1::2]),
                max(coords[::2]),
                max(coords[1::2]),
            ] == pytest.approx([v * 0.12 for v in box], abs=0.065)

    # Vertex coordinates from the source page and Tavotto's edited copy independently
    # reopened in Origin Viewer 10.4. The page's native units are 1/600 inch.
    original = [
        (722, 479, 1078, 669),
        (1206, 717, 2224, 907),
        (1511, 1008, 1868, 1198),
        (1613, 1246, 2046, 1436),
        (1078, 1536, 2199, 1726),
        (2199, 1774, 3243, 1964),
        (722, 2065, 2199, 2255),
        (722, 2303, 3472, 2493),
    ]
    edited = [
        (642, 515, 1069, 634),
        (1096, 753, 2164, 872),
        (1416, 1043, 1923, 1162),
        (1523, 1281, 1977, 1400),
        (962, 1559, 2137, 1678),
        (2137, 1823, 3232, 1942),
        (589, 2100, 2137, 2219),
        (589, 2338, 3472, 2457),
    ]
    file, panel = upload(source.read_bytes())
    chart = panel["chart"]
    model = chart["model"]
    (series,) = model["series"]
    group, name, start, end = [f"Book1_{letter}" for letter in "ABCD"]
    assert (series["x"], series["baseline_column"], series["y"]) == (end, start, group)
    assert model["axes"][0]["y_category_column"] == group
    assert [note["bar_value"] for note in model["texts"]] == [
        {"series": series["id"], "row": i, "end_label_column": name} for i in range(8)
    ]
    initial = _render(client, chart, panel["overrides"], file=file)
    # The project follows the system date format; it is drawn as year/month/day,
    # and the saved copy keeps that format, which the reopened pages below show.
    inspect(
        initial,
        original,
        ["group1", "group 2", "group 3", "group 4"],
        ["2017/1/2", "2017/1/23", "2017/2/13", "2017/3/6", "2017/3/27", "2017/4/17"],
        "item1",
        "#ef0000",
        377,
    )
    # The same baseline in Windows Viewer with a different date order.
    serif = _render(
        client,
        chart,
        [
            *panel["overrides"],
            dict(gid="axes_0.xticks", prop="fontfamily", value="Times New Roman"),
            dict(gid="axes_0.xticks", prop="fontsize", value=20),
        ],
        file=file,
    )
    date = ET.fromstring(serif["svg"]).find(".//*[@id='axes_0.xticklabels_0']/{*}text")
    assert float(date.get("y")) == pytest.approx(363 * 0.12, abs=0.16)
    columns = copy.deepcopy(model["dataset"]["columns"])
    columns[group][4] = columns[group][0]
    columns[group] = ["First team" if s == "group1" else s for s in columns[group]]
    columns[name][0] = "Edited item"
    columns[start][0] += 2
    columns[end][0] += 4
    columns[end][2] += 5
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    patches = [
        *panel["overrides"],
        dict(gid="axes_0", prop="xlim", value=[2457759, 2457862]),
        dict(gid="axes_0.xticks", prop="length", value=16),
        dict(gid=bars, prop="bar_thickness", value=0.45),
        dict(gid=bars, prop="edgecolor", value="#176BB1"),
        dict(gid=bars + ".bar_4", prop="facecolor", value="#813569"),
    ]
    hot = _render(client, chart, patches, file=file)
    changed = (
        edited,
        ["First team", "group 2", "First team", "group 3", "group 4"],
        ["2017/1/9", "2017/1/30", "2017/2/20", "2017/3/13", "2017/4/3"],
        "Edited item",
        "#813569",
        254,
    )
    inspect(hot, *changed)
    file, panel = save(file, panel, chart, patches, hot)
    chart = panel["chart"]
    assert chart["model"]["dataset"]["columns"] == columns
    inspect(_render(client, chart, panel["overrides"], file=file), *changed)
    patches = [
        *panel["overrides"],
        dict(gid="axes_0", prop="invert_y", value=False),
        dict(gid="axes_0.xticks", prop="major_step", value=14),
        dict(gid="axes_0", prop="spine_bottom_color", value="#5b1279"),
    ]
    reversed_page = _render(client, chart, patches, file=file)
    root = ET.fromstring(reversed_page["svg"])
    assert "stroke: #5b1279" in root.find(".//*[@id='axes_0.spine_bottom']/{*}path").get("style")
    first = root.find(".//*[@id='axes_0.xticklabels_0']/{*}text")
    assert first.text == "2017/1/9"
    assert float(first.get("y")) == pytest.approx(2759 * 0.12, abs=0.16)
    assert root.find(".//*[@id='axes_0.xticklabels_1']/{*}text").text == "2017/1/23"
    cold_id, cold = save(file, panel, chart, patches, reversed_page)
    assert cold["chart"]["model"]["axes"][0]["invert_y"] is False
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_id)
    assert replay["svg"] == reversed_page["svg"]
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    assert cold["chart"]["model"]["axes"][0]["calendar_ticks"]["x"]["step_days"] == 14


def test_origin_schedule_hidden_task_names_reopen_and_can_be_restored(project):
    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/Gantt.opju").read_bytes()

    def open_page(raw, name):
        return import_origin_page(client, f"{name}.opju", raw)

    def check(svg, show):
        root = ET.fromstring(svg)
        labels = [el.text for el in root.findall(".//{*}text")]
        assert [f"item{i}" in labels for i in range(1, 9)] == [show] * 8
        assert "2017/1/2" in labels and "group1" in labels
        assert root.find(".//*[@id='axes_0.barseries_0.bar_0']/{*}path") is not None

    file, panel = open_page(original, "schedule")
    data = panel["chart"]["model"]["dataset"]
    for row, show in [(0, False), (6, True)]:
        chart = panel["chart"]
        patches = [*panel["overrides"], dict(gid=f"fig.texts_{row}", prop="visible", value=show)]
        hot = _render(client, chart, patches, file=file)
        check(hot["svg"], show)
        response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        result = read_origin_copy(saved)
        if show:
            assert _restore_primary_preview(result, original) == original
        file, panel = open_page(result, "shown" if show else "hidden")
        model = panel["chart"]["model"]
        assert model["dataset"] == data
        assert model["series"][0]["grouped_intervals"]["labels_visible"] is show
        check(_render(client, panel["chart"], panel["overrides"], file=file)["svg"], show)


@pytest.mark.parametrize(("clip", "above"), [(False, True), (True, True), (False, False)])
def test_schedule_respects_native_layer_clipping_after_range_edit(project, clip, above):

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/Gantt.opju").read_bytes()
    graph, *_ = originchart.select_page(source, None)
    begin = graph[2][0]
    frame, end = opju.record_frame(source, begin)
    layer = bytearray(source[begin:end])
    flags = opju.sparse(layer, 0, 139)
    assert flags[138] & 1 == flags[104] & 8 == 0
    if clip:
        originwrite._replace_sparse(layer, 138, bytes([flags[138] | 1]), allow_resize=True)
    if not above:
        originwrite._replace_sparse(layer, 104, bytes([flags[104] | 8]), allow_resize=True)
    if clip or not above:
        source = originwrite._assemble(
            source, {(frame, end): b"\x80" + opju.encode_varint(len(layer)) + layer}
        )

    def upload(raw, name):
        return import_origin_page(client, f"{name}.opju", raw)

    def ink(file, panel, patches):
        field = _preview_on_white(client, file, panel["chart"], patches, width=1600)
        # Inside the task, immediately outside and inside the plot's left boundary.
        # Viewer draws the first position only when Clip Data to Frame is off.
        assert field.getpixel((284, 239)) == ((255, 255, 255) if clip else (239, 0, 0))
        assert field.getpixel((313, 239)) == (239, 0, 0)
        if not clip:
            assert field.getpixel((300, 239)) == ((239, 0, 0) if above else (128, 128, 128))

    file, panel = upload(source, "schedule")
    patches = [*panel["overrides"], dict(gid="axes_0", prop="xlim", value=[2457759, 2457862])]
    display = panel["chart"]["model"]["axes"][0]["bar_frame"]
    assert display["clip_to_frame"] is clip
    assert display["above_axes"] is above
    ink(file, panel, patches)
    hot = _render(client, panel["chart"], patches, file=file)
    response = post_origin_copy(
        client, file, panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    file, cold = upload(read_origin_copy(receipt), "edited")
    ink(file, cold, cold["overrides"])


def test_archived_schedule_previews_native_frame_before_saving(project, monkeypatch):
    _check_archived_row_chart_layout(project, monkeypatch, schedule=True)


def test_archived_arrows_preview_native_row_label_spacing_before_saving(project, monkeypatch):
    _check_archived_row_chart_layout(project, monkeypatch, schedule=False)


def _check_archived_row_chart_layout(project, monkeypatch, *, schedule):

    client, root = project
    fixture = "Gantt" if schedule else "arrow"
    source = (Path(__file__).parent / f"fixtures/origin/originlab/{fixture}.opju").read_bytes()
    field = "bar_frame" if schedule else "tick_label_pad"
    reader = originchart.import_selected_page

    def previous_reader(*args, **kwargs):
        result = reader(*args, **kwargs)
        result[1]["model"]["axes"][0].pop(field)
        result[1]["model"].pop("tick_label_arms")
        if schedule:
            result[1]["model"]["axes"][0].pop("date_tick_unit_pt")
            result[1]["model"]["series"][0]["grouped_intervals"].pop("labels_visible")
        return result

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", previous_reader)
        uploaded = client.post("/api/assets/import?name=archived.opju", data=source)
    assert uploaded.status_code == 201
    asset = uploaded.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    original_asset = (root / asset["id"]).read_bytes()
    limits = [2457759, 2457862] if schedule else [0, 61000]
    patches = [*panel["overrides"], dict(gid="axes_0", prop="xlim", value=limits)]

    def save():
        hot = _render(client, chart, patches, file=asset["id"])
        return post_origin_copy(
            client, asset["id"], panel, chart=chart, patches=patches, render=hot
        )

    response = save()
    assert response.status_code == 409, response.get_json()
    error = response.get_json()
    assert error["code"] == "origin_copy_axis_layout", error
    axis = chart["model"]["axes"][0]
    changes = error["params"]["axes"][axis["id"]]
    expected = (
        {"bar_frame": {"clip_to_frame": False, "above_axes": True}, "date_tick_unit_pt": 0.12}
        if schedule
        else {"tick_label_pad": {dim: {"outward": 1.75, "inward": 1.125} for dim in ("x", "y")}}
    )
    assert changes == expected
    assert (root / asset["id"]).read_bytes() == original_asset
    axis.update(changes)
    saved = save()
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    raw = read_origin_copy(receipt)
    cold = client.post("/api/assets/import?name=reopened.opju", data=raw).get_json()[
        "imported_chart"
    ]
    for key, value in expected.items():
        assert cold["chart"]["model"]["axes"][0][key] == value
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert (root / asset["id"]).read_bytes() == original_asset
