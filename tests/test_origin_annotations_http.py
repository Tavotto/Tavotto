"""Origin HTTP tests for worksheet captions, legends, page notes and tables."""

from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    assert_saved_or_listed,
    import_origin_page,
    noted_origin_copy,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    untouched_origin_copy,
    worksheet_tsv,
)
from tavotto import app as m
from tavotto.engine import (
    chartmodel,
    chartprofile,
    opju,
    originchart,
    originsave,
    origintext,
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


def test_iris_worksheet_captions_survive_data_edits_and_older_project_saves(project, monkeypatch):

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    original_render = originsave.origin_render

    def previous_reader(*args, **kwargs):
        parsed = original_render(*args, **{**kwargs, "native_curve_gaps": False})
        parsed[1]["model"].pop("column_metadata")
        return parsed

    with monkeypatch.context() as mp:
        mp.setattr(originsave, "origin_render", previous_reader)
        result = client.post("/api/assets/import?name=old-iris.opju", data=raw)
        assert result.status_code == 201
    asset = result.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    original_asset = (root / asset["id"]).read_bytes()
    assert "column_metadata" not in chart["model"]
    # This project stores SciPy's fitted values and bounds as ordinary
    # worksheet columns. A scatter edit must not rerun a fit or replace them.
    for name, row, value in (("Book2_B", 0, 2.75), ("Book2_I", 48, 2.5)):
        columns = {k: list(v) for k, v in chart["model"]["dataset"]["columns"].items()}
        columns[name][row] = value
        table = worksheet_tsv(columns, pad=True)
        bound = post_origin_binding(client, asset["id"], chart, dataset_text=table)
        assert bound.status_code == 200, bound.get_json()
        updated = bound.get_json()
        hot = _render(client, updated, panel["overrides"], file=asset["id"])
        saved = post_origin_copy(
            client, asset["id"], panel, chart=updated, patches=panel["overrides"], render=hot
        )
        assert saved.status_code == 201, saved.get_json()
        target = saved.get_json()
        candidate = read_origin_copy(target)
        cold = client.post("/api/assets/import?name=reopened.opju", data=candidate)
        assert cold.status_code == 201, cold.get_json()
        asset = cold.get_json()
        panel = asset["imported_chart"]
        chart = panel["chart"]
        assert chart["model"]["dataset"]["columns"] == columns
        assert chart["model"]["column_metadata"]["Book2_H"] == {"label": "Pooled linear fit"}
        assert chart["model"]["column_metadata"]["Book2_I"] == {"label": "fit_lower"}
        assert chart["model"]["column_metadata"]["Book2_J"] == {"label": "fit_upper"}
        assert _render(client, chart, panel["overrides"], file=asset["id"])["svg"] == hot["svg"]
    # Removing or swapping a caption on a current panel must not make it
    # eligible for the older-project compatibility path.
    exports = set(m.project_export_dir().glob("*.opju"))
    for captions in (None, {"Book2_I": {"label": "fit_upper"}}):
        changed = copy.deepcopy(chart)
        if captions is None:
            del changed["model"]["column_metadata"]
        else:
            changed["model"]["column_metadata"].update(captions)
        hot = _render(client, changed, panel["overrides"], file=asset["id"])
        rejected = post_origin_copy(
            client, asset["id"], panel, chart=changed, patches=panel["overrides"], render=hot
        )
        noted_origin_copy(rejected, ("Book2_I", "label", "mismatch"))
        assert set(m.project_export_dir().glob("*.opju")) == exports
    assert (root / "old-iris.svg").read_bytes() == original_asset


@pytest.mark.parametrize("old_layout", [False, True])
def test_iris_legend_resizes_drags_and_reopens_with_the_same_entries(
    project, monkeypatch, old_layout
):
    from dataclasses import replace

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()

    upload = partial(import_origin_page, client, "iris.opju")

    def cached_rectangle(*args, **kwargs):
        source, chart, edits, omissions = importer(*args, **kwargs)
        layout = kwargs["layout"]
        layout["legend"] = replace(layout["legend"], font_scaled=False)
        chart["binding"]["legend"][0].pop("label_metrics")
        old = []
        for e in edits:
            if e["gid"] == "axes_0.legend":
                if e["prop"] == "handlelength":
                    continue
                if e["prop"] in ("labelspacing", "handletextpad"):
                    e = {**e, "value": 0}
            old.append(e)
        return source, chart, old, omissions

    with monkeypatch.context() as mp:
        if old_layout:
            importer = originchart.import_selected_page
            mp.setattr(originchart, "import_selected_page", cached_rectangle)
        file, panel = upload(raw)
    dataset = panel["chart"]["model"]["dataset"]
    original = [p for p in root.rglob("*.opju") if p.read_bytes() == raw]
    assert original
    for i, fontsize in enumerate([12, 32]):
        chart = panel["chart"]
        patches = [*panel["overrides"], dict(gid="axes_0.legend", prop="fontsize", value=fontsize)]
        if i == 0:
            patches += [dict(gid="axes_0.legend", prop="loc_frac", value=[0.55, 0.68])]
        else:
            patches += [dict(gid="axes_0.legend.texts_0", prop="text", value="Setosa group")]

        def save():
            hot = _render(client, chart, patches, file=file)
            return post_origin_copy(
                client, file, panel, chart=chart, patches=patches, render=hot
            ), hot

        if not old_layout and i == 0:
            patches += [dict(gid="axes_0.legend", prop="fontsize", value=12.4)]
            review, _ = save()
            assert (
                review.status_code == 409 and review.get_json()["code"] == "origin_copy_legend_size"
            )
            suggestion = review.get_json()["params"]["patches"]
            assert suggestion == [dict(gid="axes_0.legend", prop="fontsize", value=12)]
            assert not list(root.rglob("*-edited.opju"))
            patches += suggestion
        saved, hot = save()
        if old_layout and i == 0:
            assert (
                saved.status_code == 409 and saved.get_json()["code"] == "origin_copy_legend_layout"
            )
            updates = saved.get_json()["params"]["patches"]
            assert {e["prop"] for e in updates} == {"handlelength", "handletextpad", "labelspacing"}
            assert not list(root.rglob("*-edited.opju"))
            patches += updates
            assert saved.get_json()["params"]["typographic_legends"] == ["main"]
            chart["binding"]["legend"][0]["label_metrics"] = "typographic"
            saved, hot = save()
        assert saved.status_code == 201, saved.get_json()
        dest = saved.get_json()
        file, panel = upload(read_origin_copy(dest))
        assert panel["chart"]["model"]["dataset"] == dataset
        assert dict(gid="axes_0.legend", prop="fontsize", value=fontsize) in panel["overrides"]
        cold = _render(client, panel["chart"], panel["overrides"], file=file)
        assert hot["svg"] == cold["svg"]
        assert all(p.read_bytes() == raw for p in original)


@pytest.mark.parametrize("moved", [False, True], ids=["inherited-anchor", "dragged-anchor"])
def test_iris_legacy_legend_metrics_preserve_worksheet_and_anchor(
    project, monkeypatch, moved, tmp_path
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    reader = originchart.import_selected_page

    def before_line_boxes(*args, **kwargs):
        result = reader(*args, **kwargs)
        result[1]["binding"]["legend"][0].pop("label_metrics")
        return result

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_selected_page", before_line_boxes)
        response = client.post("/api/assets/import?name=iris.opju", data=raw)
        assert response.status_code == 201
    asset = response.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    edits = list(panel["overrides"])
    edits.append(dict(gid="axes_0.legend.texts_3", prop="text", value="Measured fit"))
    if moved:
        edits.append(dict(gid="axes_0.legend", prop="loc_frac", value=[0.55, 0.68]))

    def save():
        view = _render(client, chart, edits, file=asset["id"])
        return post_origin_copy(
            client, asset["id"], panel, chart=chart, patches=edits, render=view
        ), view

    result, hot = save()
    # A renderer already using the same font metrics can write the existing layout directly.
    if result.status_code == 409:
        message = result.get_json()
        assert message["code"] == "origin_copy_legend_layout", message
        assert message["params"]["typographic_legends"] == ["main"]
        changes = message["params"]["patches"]
        assert all(e["gid"] == "axes_0.legend" and e["prop"] == "loc_frac" for e in changes)
        if moved:
            assert not changes
        assert not list(m.project_export_dir().glob("*.opju"))
        chart["binding"]["legend"][0]["label_metrics"] = "typographic"
        edits += changes
        result, hot = save()
    assert result.status_code == 201, result.get_json()
    copy = result.get_json()
    blob = read_origin_copy(copy)
    upload = client.post("/api/assets/import?name=iris.opju", data=blob)
    reopened = upload.get_json()
    cold = reopened["imported_chart"]
    assert cold["chart"]["binding"]["legend"][0]["label_metrics"] == "typographic"
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    reopened_view = _render(client, cold["chart"], cold["overrides"], file=reopened["id"])
    assert "Measured fit" in reopened_view["svg"]
    assert [entry["series"] for entry in cold["chart"]["binding"]["legend"][0]["entries"]] == [
        entry["series"] for entry in chart["binding"]["legend"][0]["entries"]
    ]
    displayed = _element(hot, "axes_0.legend")["bbox"]
    restored = _element(reopened_view, "axes_0.legend")["bbox"]
    assert restored == pytest.approx(displayed, abs=1e-7, rel=0)
    if moved:
        restored_anchor = next(
            patch["value"]
            for patch in reversed(cold["overrides"])
            if (patch["gid"], patch["prop"]) == ("axes_0.legend", "loc_frac")
        )
        assert restored_anchor == pytest.approx([0.55, 0.68], abs=1e-7, rel=0)
    # The OPJU anchor is stored in layer coordinates. Conversion back to page points
    # can round the final SVG decimal differently while retaining every output pixel.
    assert m.pdfbackend.compare_svg_preview_pixels(
        hot["svg"].encode(), reopened_view["svg"].encode(), 1800, tmp_path
    )


def test_native_iris_page_matches_independent_origin_export(project):
    """Compare the PNG from the regular OPJU import with OriginPro's published graph."""
    from PIL import Image, ImageChops, ImageFilter

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures" / "origin"
    upload = client.post(
        "/api/assets/import?name=iris.opju", data=(fixtures / "iris.opju").read_bytes()
    )
    assert upload.status_code == 201, upload.get_json()
    asset = upload.get_json()
    panel = asset["imported_chart"]
    with Image.open(fixtures / "iris.png") as original:
        reference = original.convert("RGB")
    page = _preview_on_white(
        client, asset["id"], panel["chart"], panel["overrides"], width=reference.width
    )
    assert abs(page.height - reference.height * page.width / reference.width) <= 2
    rendered = page.resize(reference.size, Image.Resampling.NEAREST)

    # Isolate the last line of black ink below the plot from the numbered ticks.
    def title_top(image):
        strip = image.crop((540, 1200, 1330, image.height)).convert("L")
        bounds = strip.point(lambda value: 255 if value < 110 else 0).resize(
            (1, strip.height), Image.Resampling.BOX
        )
        rows = bounds.tobytes()
        bottom = max(i for i, ink in enumerate(rows) if ink)
        return 1201 + max(i for i in range(bottom) if not rows[i])

    # Vector backends on different platforms may select a metrically different face.
    assert abs(title_top(reference) - title_top(rendered)) <= 10

    def ink(image, colour):
        channels = ImageChops.difference(image, Image.new("RGB", image.size, colour)).split()
        delta = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
        return delta.point(lambda value: 255 if value <= 2 else 0)

    # At the reference resolution allow two pixels of edge displacement. Check both
    # directions so adding marks or losing the filled interval can each fail the test.
    for label, colour in (
        ("confidence band", "#ECECD9"),
        ("regression", "#3F3F3F"),
        ("setosa", "#3B6EA8"),
        ("versicolor", "#C44E52"),
        ("virginica", "#4C9A6A"),
    ):
        original_mask, rendered_mask = (ink(image, colour) for image in (reference, rendered))
        for observed, expected in ((original_mask, rendered_mask), (rendered_mask, original_mask)):
            covered = ImageChops.darker(observed, expected.filter(ImageFilter.MaxFilter(5)))
            assert covered.histogram()[255] > 0.90 * observed.histogram()[255], label
        if label != "confidence band":
            # Each of these four keys has an independently positioned swatch in the legend.
            swatches = [
                mask.crop((1000, 815, 1160, 1135)).getbbox()
                for mask in (original_mask, rendered_mask)
            ]
            assert all(swatches), label
            for axis in (0, 1):
                centres = [(box[axis] + box[axis + 2]) / 2 for box in swatches]
                assert abs(centres[0] - centres[1]) <= 3, label


@pytest.mark.parametrize("connect", [False, True], ids=["break", "connect"])
def test_iris_missing_rows_use_one_artist_per_curve_and_preserve_native_cells(project, connect):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    _, start, _ = next(row for row in opju._windows(raw) if row[2] == "Graph1")
    frame, end = opju.record_frame(raw, start)
    header = bytearray(raw[start:end])
    flags = opju.sparse(header, 0, 57)[56]
    originwrite._replace_sparse(
        header, 56, bytes([(flags & ~64) | (64 if connect else 0)]), allow_resize=True
    )
    raw = originwrite._assemble(
        raw, {(frame, end): b"\x80" + opju.encode_varint(len(header)) + header}
    )

    def upload(name, raw):
        return import_origin_page(client, f"{name}.opju", raw)

    file, panel = upload("iris", raw)
    # A current dense panel cannot masquerade as an older format and discard
    # the native setting simply because no gaps happen to be visible yet.
    stripped = copy.deepcopy(panel["chart"])
    for curve in stripped["model"]["series"]:
        del curve["missing_rows"]
    hot = _render(client, stripped, panel["overrides"], file=file)
    rejected = post_origin_copy(
        client, file, panel, chart=stripped, patches=panel["overrides"], render=hot
    )
    untouched_origin_copy(rejected, raw)
    original = panel["chart"]["model"]["dataset"]["columns"]
    binding = panel["chart"]["binding"]
    edits = {
        "Book2_A": [0, 14],
        "Book2_B": [32],
        "Book2_H": [27, 28],
        "Book2_I": [56],
        "Book2_J": [31, 32],
    }
    for restore in (False, True):
        chart = panel["chart"]
        columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
        for key, rows in edits.items():
            for row in rows:
                columns[key][row] = original[key][row] if restore else ""
        table = worksheet_tsv(columns, pad=True)
        response = post_origin_binding(client, file, chart, dataset_text=table)
        assert response.status_code == 200, response.get_json()
        chart = response.get_json()
        assert chart["binding"] == binding
        hot = _render(client, chart, panel["overrides"], file=file)
        svg = ET.fromstring(hot["svg"])
        assert len(svg.findall(f".//*[@id='axes_0.lines_0']//{NS}use")) == (50 if restore else 47)
        fit = svg.find(f".//*[@id='axes_0.lines_5']/{NS}path")
        strokes = [list(NUMBER.findall(part)) for part in fit.get("d").split("M") if part.strip()]
        assert [len(coords) // 2 for coords in strokes] == (
            [100] if restore else [98] if connect else [27, 71]
        )
        areas = svg.findall(f".//*[@id='axes_0.fill_0']/{NS}path")
        assert len(areas) == (1 if restore or connect else 3)
        assert chart["model"]["axes"] == panel["chart"]["model"]["axes"]

        saved = post_origin_copy(
            client, file, panel, chart=chart, patches=panel["overrides"], render=hot
        )
        assert saved.status_code == 201, saved.get_json()
        copy_info = saved.get_json()
        file, panel = upload(
            "restored" if restore else "edited",
            read_origin_copy(copy_info),
        )
        assert panel["chart"]["model"]["dataset"]["columns"] == columns
        assert _render(client, panel["chart"], panel["overrides"], file=file)["svg"] == hot["svg"]


@pytest.mark.parametrize("edit_worksheet", [False, True], ids=["style", "style-then-worksheet"])
def test_reopened_iris_vertices_match_origin_viewer(project, edit_worksheet):
    """Compare worksheet row order and both interval edges with the saved native page."""
    import csv
    from itertools import groupby

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures" / "origin"

    def upload(name, content):
        return import_origin_page(client, f"{name}.opju", content)

    file, panel = upload("Iris", (fixtures / "iris.opju").read_bytes())
    edits = panel["overrides"] + [
        dict(gid=gid, prop=prop, value=value)
        for gid, prop, value in (
            ("axes_0", "xlim", [4, 9]),
            ("axes_0.fill_0", "facecolor", "#007788"),
            ("axes_0.fill_0", "alpha", 0.6),
            ("axes_0.lines_5", "linewidth", 4),
            ("axes_0.lines_5", "color", "#A82354"),
            ("axes_0.legend.texts_3", "text", "Edited fit"),
            ("fig.texts_0", "text", "Pearson r (edited)"),
        )
    ]

    def save_copy(file, panel, chart, edits):
        hot = _render(client, chart, edits, file=file)
        saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
        assert saved.status_code == 201, saved.get_json()
        output = saved.get_json()
        return upload("Reopened", read_origin_copy(output))

    file, cold = save_copy(file, panel, panel["chart"], edits)
    # Y coordinates measured from the second native copy's Viewer EMF.
    # The fit and confidence bounds in this project are independent worksheet columns.
    changes = [
        ("Book2_B", 0, 1.1, "setosa", 463.98),
        ("Book2_H", 48, 4.19363, "fit", 289.20),
        ("Book2_I", 47, 3.67323, "lower", 318.60),
        ("Book2_J", 49, 4.56696, "upper", 268.08),
    ]
    if edit_worksheet:
        chart = cold["chart"]
        columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
        for name, row, value, _, _ in changes:
            columns[name][row] = value
        table = worksheet_tsv(columns, pad=True)
        bound = post_origin_binding(client, file, chart, dataset_text=table)
        assert bound.status_code == 200, bound.get_json()
        file, cold = save_copy(file, cold, bound.get_json(), cold["overrides"])
        assert cold["chart"]["model"]["dataset"]["columns"] == columns
    svg = ET.fromstring(_render(client, cold["chart"], cold["overrides"], file=file)["svg"])
    reference = {}
    with (fixtures / "iris_viewer_geometry.csv").open(encoding="ascii", newline="") as stream:
        for row in csv.DictReader(stream):
            point = tuple(int(row[key]) * 0.06 for key in ("x_1200th_in", "y_1200th_in"))
            reference.setdefault(row["object"], []).append(point)
    if edit_worksheet:
        for _, row, _, key, native_y in changes:
            reference[key][row] = (reference[key][row][0], native_y)
    for i, species in enumerate(("setosa", "versicolor", "virginica")):
        marks = svg.findall(f".//*[@id='axes_0.lines_{i}']//{NS}use")
        points = [(float(mark.attrib["x"]), float(mark.attrib["y"])) for mark in marks]
        assert len(points) == len(reference[species]) == 50
        np.testing.assert_allclose(points, reference[species], atol=0.121, rtol=0, err_msg=species)

    def vertices(gid):
        path = svg.find(f".//*[@id='{gid}']/{NS}path")
        assert path is not None
        numbers = iter(map(float, NUMBER.findall(path.attrib["d"])))
        return list(zip(numbers, numbers, strict=True))

    np.testing.assert_allclose(vertices("axes_0.lines_5"), reference["fit"], atol=0.061, rtol=0)
    # Start the closed polygon at the upper left. Either winding draws the same interval.
    ring = [pt for pt, _ in groupby(vertices("axes_0.fill_0"))]
    if ring[0] == ring[-1]:
        ring.pop()
    start = ring.index(min(ring))
    ring = ring[start:] + ring[:start]
    if ring[1][0] == ring[0][0]:
        ring = [ring[0], *reversed(ring[1:])]
    assert len(reference["fit"]) == len(reference["upper"]) == len(reference["lower"]) == 100
    expected_band = reference["upper"] + list(reversed(reference["lower"]))
    np.testing.assert_allclose(ring, expected_band, atol=0.061, rtol=0)


@pytest.mark.parametrize("archived", [False, True])
def test_origin_long_legend_annotation_and_axis_title_reopen_from_the_published_project(
    project, monkeypatch, archived
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    with monkeypatch.context() as old:
        if archived:
            read = originchart.import_selected_page

            def prior_reader(*args, **kwargs):
                source, chart, edits, omissions = read(*args, **kwargs)
                return (
                    source,
                    chart,
                    [e for e in edits if (e["gid"], e["prop"]) != ("fig.texts_0", "fontfamily")],
                    omissions,
                )

            old.setattr(originchart, "import_selected_page", prior_reader)
        original = client.post("/api/assets/import?name=Iris.opju", data=raw).get_json()
    panel = original["imported_chart"]
    fonts = {p["gid"]: p["value"] for p in panel["overrides"] if p["prop"] == "fontfamily"}
    assert fonts.get("fig.texts_0") == (None if archived else "Arial")
    labels = {
        "axes_0.legend.texts_3": "Pooled linear regression",
        "fig.texts_0": "Pearson correlation for 150 observations: r = 0.87",
        "axes_0.xlabel": "Sepal length measured in centimetres",
    }
    patches = panel["overrides"] + [
        {"gid": gid, "prop": "text", "value": text} for gid, text in labels.items()
    ]
    hot = _render(client, panel["chart"], patches, file=original["id"])
    response = post_origin_copy(
        client, original["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    saved = read_origin_copy(result)
    assert len(saved) > len(raw)
    if not archived:
        # Editing the caption retains the native inherited face without adding a font escape.
        (graph,), _, _ = opju.read_graphs(saved)
        texts = originchart._texts(saved, graph[2][0], graph[3], {}, {})
        assert texts["Text"][0] == labels["fig.texts_0"]
    new = client.post("/api/assets/import?name=saved.opju", data=saved).get_json()
    reopened = new["imported_chart"]
    cold = _render(client, reopened["chart"], reopened["overrides"], file=new["id"])
    assert [_values(_element(cold, gid))["text"] for gid in labels] == list(labels.values())

    # The published file now owns the new text; its reset-to-source values differ
    # intentionally. Compare the values, topology and geometry the editor presents.
    def scene(result):
        return [
            (e["gid"], e["role"], e.get("bbox"), e.get("anchor"), e.get("geometry"), _values(e))
            for e in result["manifest"]["elements"]
        ]

    assert scene(hot) == scene(cold)
    _, a = _png(client, panel["chart"], patches, file=original["id"], expected_size=None)
    _, b = _png(
        client, reopened["chart"], reopened["overrides"], file=new["id"], expected_size=None
    )
    assert a.size == b.size and a.tobytes() == b.tobytes()
    assert reopened["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]


@pytest.mark.parametrize(
    ("fixture", "prop", "expected", "archived"),
    [
        ("Gantt", "ylabel", "Schedule", False),
        ("Notch", "xlabel", "% (?X)", False),
        ("BoxStyle", "xlabel", "% (?X)", True),
    ],
)
def test_implicit_x_title_show_and_native_reopen(
    project, monkeypatch, fixture, prop, expected, archived
):

    client, _ = project
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{fixture}.opju").read_bytes()
    if fixture == "Gantt":
        # Viewer follows the tick-source column even after changing the worksheet X designation.
        column = originchart.select_page(raw, None)[2]["Book1_A"].labels
        frame, _ = opju.worksheet_label_packet(raw, column)
        label = originwrite._literal_runs(b"Schedule\0")
        raw = originwrite._assemble(raw, {frame: opju.encode_varint(len(label)) + label + b"\n"})

    upload = partial(import_origin_page, client, "sample.opju")

    with monkeypatch.context() as before:
        if archived:
            read = originchart.import_selected_page

            def previous_reader(*args, **kwargs):
                result = read(*args, **kwargs)
                result[1]["model"]["axes"][0][prop] = ""
                return result

            before.setattr(originchart, "import_selected_page", previous_reader)
        file, page = upload(raw)
    chart = page["chart"]
    axis = chart["model"]["axes"][0]
    gid = "axes_0." + prop
    assert axis[prop] == ("" if archived else expected)
    assert dict(gid=gid, prop="visible", value=False) in page["overrides"]
    patches = [*page["overrides"], dict(gid=gid, prop="visible", value=True)]

    def save():
        hot = _render(client, chart, patches, file=file)
        response = post_origin_copy(client, file, page, chart=chart, patches=patches, render=hot)
        return hot, response

    if archived:
        _, response = save()
        assert response.status_code == 409, response.get_json()
        upgrade = response.get_json()
        assert upgrade["code"] == "origin_copy_axis_layout"
        assert upgrade["params"]["axes"] == {axis["id"]: {prop: expected}}
        axis.update(upgrade["params"]["axes"][axis["id"]])
    hot, response = save()
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    saved = read_origin_copy(receipt)
    assert saved.count(b"%(?X)") == raw.count(b"%(?X)") > 0
    new_file, reopened = upload(saved)
    cold = _render(client, reopened["chart"], reopened["overrides"], file=new_file)
    assert _values(_element(cold, gid))["text"] == expected
    assert cold["svg"] == hot["svg"]
    assert reopened["chart"]["model"]["dataset"] == chart["model"]["dataset"]


@pytest.mark.parametrize("archived", [False, True])
def test_worksheet_captions_reference_other_origin_layers_and_keep_local_legend_symbols(
    project, monkeypatch, archived
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    graph = originchart.select_page(raw, None)[0]
    changes = {}
    # Origin Viewer's Copy Page gives B/A, C/B, A/C for the legends and C/A/B for the titles.
    for i, (start, end) in enumerate(zip(graph[2], [*graph[2][1:], graph[3]], strict=True), 1):
        locations = {}
        native = originchart._texts(raw, start, end, locations, {})
        for key, formula in (
            ("Legend", rf"\l(1) L{i} from %({i % 3 + 1}.1X,@LS), local %(1X,@LS)"),
            ("XB", f"Axis {i} from %({(i + 1) % 3 + 1}.1X,@LS)"),
        ):
            record = locations[key][0]
            a, z = record
            changes[record] = originwrite._rewrite_text(
                raw[a:z], {(0, len(native[key][0].encode())): formula.encode()}
            )
    raw = originwrite._assemble(raw, changes)

    upload = partial(import_origin_page, client, "panels.opju")

    with monkeypatch.context() as old:
        if archived:
            reader = originchart.import_selected_page

            def previous_reader(*args, **options):
                options["legacy_caption_mode"] = "local_layers"
                return reader(*args, **options)

            old.setattr(originchart, "import_selected_page", previous_reader)
        file, page = upload(raw)
    chart = page["chart"]
    edits = [*page["overrides"], dict(gid="axes_1.legend.texts_0", prop="text", value="My label")]

    def save():
        hot = _render(client, chart, edits, file=file)
        response = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
        return hot, response

    if archived:
        assert chart["model"]["axes"][1]["xlabel"] == "Axis 2 from B"
        _, response = save()
        assert response.status_code == 409, response.get_json()
        upgrade = response.get_json()
        assert upgrade["code"] == "origin_copy_layer_captions", upgrade
        patches = upgrade["params"]["patches"]
        assert len(patches) == 5
        assert "axes_1.legend.texts_0" not in {p["gid"] for p in patches}
        edits.extend(patches)
    else:
        assert "unresolved_caption" not in page["omissions"]
        assert [legend["entries"][0]["label"] for legend in chart["binding"]["legend"]] == [
            "L1 from B, local A",
            "L2 from C, local B",
            "L3 from A, local C",
        ]
    hot, response = save()
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    candidate = read_origin_copy(receipt)
    assert b"L1 from %(2.1X,@LS)" in candidate and b"L3 from %(1.1X,@LS)" in candidate
    assert b"L2 from %(3.1X,@LS)" not in candidate
    new_file, opened = upload(candidate)
    cold = opened["chart"]
    assert [a["xlabel"] for a in cold["model"]["axes"]] == [
        "Axis 1 from C",
        "Axis 2 from A",
        "Axis 3 from B",
    ]
    assert [
        (legend["entries"][0]["label"], legend["entries"][0]["series"])
        for legend in cold["binding"]["legend"]
    ] == [
        ("L1 from B, local A", "layer1_plot1"),
        ("My label", "layer2_plot1"),
        ("L3 from A, local C", "layer3_plot1"),
    ]
    assert _render(client, cold, opened["overrides"], file=new_file)["svg"] == hot["svg"]


@pytest.mark.parametrize("drag", [False, True], ids=["anchored", "dragged"])
def test_native_legend_corner_stays_fixed_as_edited_text_changes_width(project, drag):
    import struct

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    _, page, (layer,), stop = opju.read_graphs(raw)[0][0]
    loc = {}
    originchart._texts(raw, layer, stop, loc, {})
    (a, z), (h, e) = loc["Legend"]
    size, pos = opju.varint(raw, a + 1)
    style = opju.sparse(raw[pos : pos + size], 0, 1024, minimum=103)
    style[102] = 2
    packed = originwrite._literal_runs(style)
    header = bytearray(raw[h:e])
    originwrite._replace_sparse(header, 19, struct.pack("<dd", 0.75, 0.15))
    raw = originwrite._assemble(
        raw,
        {
            (a, z): b"\x80" + originwrite._varbytes(len(packed)) + packed + raw[pos + size : z],
            (h, e): header,
        },
    )
    source = client.post("/api/assets/import?name=right.opju", data=raw).get_json()
    panel = source["imported_chart"]
    chart = panel["chart"]
    assert chart["binding"]["legend"][0]["anchor"] == "upper right"
    page_w, page_h = struct.unpack_from("<HH", page, 35)
    x, y, right, bottom = struct.unpack_from("<4H", opju.sparse(raw, layer, 122), 113)
    corner = ((x + 0.75 * (right - x)) / page_w, (y + 0.15 * (bottom - y)) / page_h)
    for change in (
        [],
        [dict(gid="axes_0.legend.texts_0", prop="text", value="Measured iris observations")],
    ):
        edits = panel["overrides"] + change
        hot = _render(client, chart, edits, file=source["id"])
        left, top, width, _ = _element(hot, "axes_0.legend")["bbox"]
        assert (left + width, top) == pytest.approx(corner, abs=1e-5)
    if drag:
        edits += [dict(gid="axes_0.legend", prop="loc_frac", value=[0.22, 0.32])]
        hot = _render(client, chart, edits, file=source["id"])
        assert _element(hot, "axes_0.legend")["anchor"] == pytest.approx([0.22, 0.32])
    response = post_origin_copy(client, source["id"], panel, chart=chart, patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    artifact = response.get_json()
    saved = read_origin_copy(artifact)
    reopened = client.post("/api/assets/import?name=copy.opju", data=saved).get_json()
    cold = reopened["imported_chart"]
    assert (
        _render(client, cold["chart"], cold["overrides"], file=reopened["id"])["svg"] == hot["svg"]
    )


def test_origin_text_styles_and_linked_title_save_from_the_inspector(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    title = dict(gid="axes_0.ylabel", prop="text", value=r"\c2(%(6Y,@LA))")
    raw = originwrite.prepare(raw, fields, {}, defaults, defaults + [title])
    source = client.post("/api/assets/import?name=iris.opju", data=raw).get_json()
    panel = source["imported_chart"]
    changes = {
        "axes_0.ylabel": {"fontsize": 18.75, "weight": "bold", "color": "#ba1654"},
        "axes_0.xlabel": {"fontfamily": "DejaVu Serif", "style": "italic"},
        "fig.texts_0": {
            "fontsize": 20.5,
            "color": "#8a22c4",
            "weight": "bold",
            "text": "Iris correlation",
        },
    }
    edits = panel["overrides"] + [
        dict(gid=gid, prop=k, value=v) for gid, props in changes.items() for k, v in props.items()
    ]
    hot = _render(client, panel["chart"], edits, file=source["id"])
    response = post_origin_copy(
        client, source["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert response.status_code == 201, response.get_json()
    artifact = response.get_json()
    saved = read_origin_copy(artifact)
    assert b"%(6Y,@LA)" in saved
    new = client.post("/api/assets/import?name=edited.opju", data=saved).get_json()
    cold = new["imported_chart"]
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert cold["chart"]["model"]["axes"][0]["ylabel"] == "Pooled linear fit"
    result = _render(client, cold["chart"], cold["overrides"], file=new["id"])
    for gid, props in changes.items():
        visible = _values(_element(result, gid))
        assert {k: visible[k] for k in props} == props


def _iris_with_note(native):
    # Seed the source record directly, including nested runs and original line breaks.
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    fields = {}
    originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    (start, end), span, _ = fields["text:note1", "text"]
    packet = originwrite._rewrite_text(raw[start:end], {span: native.encode()})
    return originwrite._assemble(raw, {(start, end): packet})


def _save_note(client, file, panel, edits):
    chart = panel["chart"]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    return hot, reply


def test_scripted_notes_never_parse_literal_dollars_or_unrecognised_math():
    assert origintext.scripted_caption(r"$5 P\-(2)") is None
    assert origintext.scripted_caption(r"F\-(1) X\=(a,b)") is None
    assert origintext.scripted_caption(r"F\-(1) X\+(\i(a b))") is None
    assert origintext.native_script_edit(r"P$_{\mathrm{a+b}}$") is None
    assert origintext.native_script_edit(r"P$_{2}$ $x$") is None
    assert origintext.native_script_edit(r"A$_{\unknown{1}}$") is None
    assert origintext.scripted_caption(r"N\-(\i(Fe))").text == r"N$_{\mathit{Fe}}$"
    assert origintext.native_script_edit("P" * 8190 + "$_{2}$") is None


@pytest.mark.parametrize("prefix", [r"\b(1 cm)", "\\b(μ1)\r\ncm"])
def test_editing_only_a_note_exponent_keeps_the_source_formatting(project, prefix):
    client, _ = project
    native = prefix + r"\+(\b(\p147(-1)))"
    raw = _iris_with_note(native)
    file, panel = import_origin_page(client, "exponent.opju", raw)
    label = origintext.scripted_caption(native).text.replace("-1", "-2")
    edits = [*panel["overrides"], dict(gid="fig.texts_0", prop="text", value=label)]
    hot, reply = _save_note(client, file, panel, edits)
    assert reply.status_code == 201, reply.json
    saved = read_origin_copy(reply.json)
    assert label.endswith(r"$^{\mathbf{-2}}$")
    # The text artist's weight alone does not set the painted exponent's font.
    spans = ET.fromstring(hot["svg"]).findall(".//*[@id='fig.texts_0']//{*}tspan")
    (digit,) = (t for t in spans if "2" in t.text)
    assert set(digit.get("style").replace(";", " ").split()) & {"700", "bold"}
    assert raw.count(native.encode()) == 1
    assert saved == raw.replace(native.encode(), native.replace("-1", "-2").encode())


def test_archived_mixed_caption_offers_only_missing_whole_label_emphasis(project, monkeypatch):
    client, _ = project
    native = r"\b(\i(First) (part))" + "\r\n" + r"\b(Second)"
    raw = _iris_with_note(native)

    # The old preview had the same words but no shared emphasis.
    read = origintext.inline_caption

    def legacy(*args):
        preview = read(*args)
        if preview:
            preview.style.pop("weight", None)
        return preview

    page = originchart.import_selected_page

    def historical(*args, **kwargs):
        return page(*args, **{**kwargs, "native_note_lines": False})

    with monkeypatch.context() as old:
        old.setattr(origintext, "inline_caption", legacy)
        old.setattr(originchart, "import_selected_page", historical)
        file, panel = import_origin_page(client, "old.opju", raw)
    assert not {"runs", "line_step"} & panel["chart"]["model"]["texts"][0].keys()
    edits = [*panel["overrides"], dict(gid="axes_0.ylabel", prop="color", value="#187865")]
    before, reply = _save_note(client, file, panel, edits)
    assert reply.status_code == 409 and reply.json["code"] == "origin_copy_layer_captions"
    preview = reply.json["params"]["patches"]
    assert preview == [dict(gid="fig.texts_0", prop="weight", value="bold")]
    edits += preview
    hot, reply = _save_note(client, file, panel, edits)
    assert hot["svg"] != before["svg"]
    assert reply.status_code == 201, reply.json
    saved = read_origin_copy(reply.json)
    assert native.encode() in saved
    file, panel = import_origin_page(client, "copy.opju", saved)
    # A new import also draws the italic word that the old preview left upright.
    (note,) = panel["chart"]["model"]["texts"]
    assert note["runs"]["lines"][0][0] == {"text": "First", "style": "italic"}
    weight = [
        p["value"]
        for p in panel["overrides"]
        if p["gid"] == "fig.texts_0" and p["prop"] == "weight"
    ]
    assert weight == ["bold"]


def test_emphasis_shared_by_every_run_follows_an_edit_of_the_note(project):
    client, _ = project
    raw = _iris_with_note(r"\b(\i(First) (part))" + "\r\n" + r"\b(Second)")
    file, panel = import_origin_page(client, "note.opju", raw)
    (note,) = panel["chart"]["model"]["texts"]
    assert not any("weight" in run for line in note["runs"]["lines"] for run in line)
    edits = [e for e in panel["overrides"] if (e["gid"], e["prop"]) != ("fig.texts_0", "weight")]
    edits.append(dict(gid="fig.texts_0", prop="weight", value="normal"))
    before = _render(client, panel["chart"], panel["overrides"], file=file)["svg"]
    assert _render(client, panel["chart"], edits, file=file)["svg"] != before


@pytest.mark.parametrize(
    ("native", "words", "saved_note"),
    [
        (r"\i(alpha)|| beta", "alpha\ngamma\n beta", r"\i(alpha)|gamma| beta"),
        (r"|\i(alpha)|beta", "gamma\nalpha\nbeta", r"gamma|\i(alpha)|beta"),
        (r"\i(alpha)|beta|", "alpha\nbeta\ngamma", r"\i(alpha)|beta|gamma"),
        (r"\i(alpha)|beta|\b(delta)", "alpha\n\ndelta", r"\i(alpha)||\b(delta)"),
        (r"\b(\i(alpha))||\b(beta)", "alpha\ngamma\nbeta", r"\b(\i(alpha))|\b(gamma)|\b(beta)"),
        (
            r"\p150(\i(alpha))||\p150(beta)",
            "alpha\ngamma\nbeta",
            r"\p150(\i(alpha))|\p150(gamma)|\p150(beta)",
        ),
        (
            r"\f:Times New Roman(\i(alpha))||\f:Times New Roman(beta)",
            "alpha\ngamma\nbeta",
            r"\f:Times New Roman(\i(alpha))|gamma|\f:Times New Roman(beta)",
        ),
        (
            r"\f:Times New Roman(\p150(\i(alpha)))||\f:Times New Roman(\p150(beta))",
            "alpha\ngamma\nbeta",
            r"\f:Times New Roman(\p150(\i(alpha)))|\p150(gamma)|\f:Times New Roman(\p150(beta))",
        ),
        (
            r"\c2(\i(alpha))||\c2(\b(beta))",
            "alpha\ngamma\nbeta",
            r"\c2(\i(alpha))|\c2(gamma)|\c2(\b(beta))",
        ),
    ],
    ids=[
        "middle",
        "first",
        "last",
        "emptied",
        "shared-bold",
        "shared-size",
        "shared-font",
        "shared-font-and-size",
        "shared-colour",
    ],
)
def test_a_note_line_filled_or_emptied_is_saved_and_reopens_the_same(
    project, native, words, saved_note
):
    client, _ = project
    file, panel = import_origin_page(
        client, "note.opju", _iris_with_note(native.replace("|", "\r\n"))
    )
    edits = [*panel["overrides"], dict(gid="fig.texts_0", prop="text", value=words)]
    hot, reply = _save_note(client, file, panel, edits)
    assert reply.status_code == 201, reply.json
    saved = read_origin_copy(reply.json)
    assert saved_note.replace("|", "\r\n").encode() in saved
    file, panel = import_origin_page(client, "copy.opju", saved)
    cold = _render(client, panel["chart"], panel["overrides"], file=file)
    assert _values(_element(cold, "fig.texts_0"))["text"] == words
    if "gamma" in words:
        assert "gamma" in "".join(ET.fromstring(hot["svg"]).itertext())


def test_native_note_scripts_survive_an_archived_colour_edit_and_a_rename(project, monkeypatch):
    client, _ = project
    native = r"P\-(Nitrate) PO\-(4) cm\+(-1)"
    raw = _iris_with_note(native)
    gid = "fig.texts_0"

    def rows(render):
        # Glyphs of one style can share a tspan. Group by the painted baseline.
        rows = {}
        for span in ET.fromstring(render["svg"]).findall(f".//*[@id='{gid}']//{{*}}tspan"):
            y = float(span.get("y").split()[0])
            rows[y] = rows.get(y, "") + "".join(span.text.split())
        return [rows[y] for y in sorted(rows)]

    with monkeypatch.context() as old:
        old.setattr(origintext, "scripted_caption", lambda *_: None)
        old.setattr(origintext, "formula_caption", lambda *_: None)
        file, panel = import_origin_page(client, "archived.opju", raw)
    edits = [*panel["overrides"], dict(gid="axes_0.ylabel", prop="color", value="#187865")]
    before, reply = _save_note(client, file, panel, edits)
    assert _values(_element(before, gid))["text"] == "P_(Nitrate) PO₄ cm⁻¹"
    assert reply.status_code == 409 and reply.json["code"] == "origin_copy_layer_captions"
    edits += reply.json["params"]["patches"]
    hot, reply = _save_note(client, file, panel, edits)
    assert reply.status_code == 201, reply.json
    assert rows(hot) == ["−1", "PPOcm", "Nitrate4"]
    saved = read_origin_copy(reply.json)
    assert native.encode() in saved
    file, panel = import_origin_page(client, "copy.opju", saved)
    assert _render(client, panel["chart"], panel["overrides"], file=file)["svg"] == hot["svg"]

    title = r"Q$_{\mathrm{Nitrite}}$"
    edits = [*panel["overrides"], dict(gid=gid, prop="text", value=title)]
    hot, reply = _save_note(client, file, panel, edits)
    assert reply.status_code == 201, reply.json
    saved = read_origin_copy(reply.json)
    assert rb"Q\-(Nitrite)" in saved and b"mathrm" not in saved
    file, panel = import_origin_page(client, "renamed.opju", saved)
    cold = _render(client, panel["chart"], panel["overrides"], file=file)
    assert _values(_element(cold, gid))["text"] == title
    assert rows(cold) == rows(hot) == ["Q", "Nitrite"]
    assert _element(cold, gid)["bbox"] == _element(hot, gid)["bbox"]


def test_origin_old_annotation_color_is_retained_when_another_object_is_edited(
    project, monkeypatch
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    with monkeypatch.context() as mp:
        importer = originchart.import_selected_page
        mp.setattr(
            originchart,
            "import_selected_page",
            lambda *a, **kw: importer(*a, **{**kw, "legacy_text": True}),
        )
        source = client.post("/api/assets/import?name=old.opju", data=raw).get_json()
    panel = source["imported_chart"]
    assert panel["chart"]["model"]["texts"][0]["color"] == "#404040"
    edits = panel["overrides"] + [dict(gid="axes_0.ylabel", prop="color", value="#187865")]
    hot = _render(client, panel["chart"], edits, file=source["id"])
    response = post_origin_copy(
        client, source["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert response.status_code == 201, response.get_json()
    result = response.get_json()
    copy = read_origin_copy(result)
    new = client.post("/api/assets/import?name=copy.opju", data=copy).get_json()["imported_chart"]
    assert new["chart"]["model"]["texts"][0]["color"] == "#404040"
    assert new["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]


@pytest.mark.parametrize("legacy", [False, True], ids=["data-anchor", "cached-page-position"])
def test_origin_data_note_follows_the_axis_after_drag_save_and_reopen(project, monkeypatch, legacy):
    from support.origin_note import with_note_anchor

    client, _ = project
    iris = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    original = with_note_anchor(iris, 34, (5, 3))
    with monkeypatch.context() as mp:
        if legacy:
            # Older panels used the cached SVG text position even for scale-attached text.
            source, *_ = originchart.import_page(original, m._chart_engine_identity())
            node = ET.fromstring(source).find(".//*[@id='note1']")
            cached = {"note1": (float(node.attrib["x"]), float(node.attrib["y"]))}
            render = originsave.origin_render
            mp.setattr(
                originsave,
                "origin_render",
                lambda *a, **kw: render(*a, **kw, saved_note_positions=cached),
            )
        asset = client.post("/api/assets/import?name=scale.opju", data=original).get_json()
    panel = asset["imported_chart"]
    gid = "fig.texts_0"
    assert ("data_anchor" in panel["chart"]["model"]["texts"][0]) != legacy
    patches = [*panel["overrides"], dict(gid="axes_0", prop="xlim", value=[3, 10])]
    if not legacy:
        patches.append(dict(gid=gid, prop="pos_data", value=[6, 4]))
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    anchor = _element(hot, gid)["anchor"]
    if not legacy:
        # A portable editable SVG must retain the same data attachment and editable drag.
        result = client.post(
            "/api/export",
            json={
                "scope": "original",
                "filename": "Data coordinate",
                "formats": ["svg"],
                "original": {
                    "figure_id": asset["id"],
                    "source_kind": "vector",
                    "w_mm": 6432 * 25.4 / 600,
                    "h_mm": 4923 * 25.4 / 600,
                    "chart": panel["chart"],
                    "chart_render_profile": chartprofile.NATIVE_PROFILE,
                    "overrides": patches,
                },
            },
        )
        report = result.get_json()
        assert result.status_code == 200 and report["outputs"][0]["status"] == "done", report
        svg = (Path(report["export_dir"]) / report["outputs"][0]["name"]).read_bytes()
        exported = client.post("/api/assets/import?name=standalone.svg", data=svg).get_json()
        shared = exported["imported_chart"]
        assert shared["chart"] == panel["chart"] and shared["overrides"] == patches
        redo = _render(client, shared["chart"], shared["overrides"], file=exported["id"])
        assert _element(redo, gid) == _element(hot, gid)
    reply = post_origin_copy(
        client, asset["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert reply.status_code == 201, reply.get_json()
    obj = reply.get_json()
    saved = read_origin_copy(obj)
    cold = client.post("/api/assets/import?name=cold.opju", data=saved).get_json()
    replay = cold["imported_chart"]
    note = replay["chart"]["model"]["texts"][0]
    assert replay["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    if not legacy:
        assert note["data_anchor"] == {"axes": "axis", "x": 6, "y": 4}
    assert not any(p["gid"] == gid and p["prop"].startswith("pos_") for p in replay["overrides"])
    again = _render(client, replay["chart"], replay["overrides"], file=cold["id"])
    assert _element(again, gid)["anchor"] == pytest.approx(anchor)
    later = replay["overrides"] + [dict(gid="axes_0", prop="invert_x", value=True)]
    mirrored = _element(_render(client, replay["chart"], later, file=cold["id"]), gid)
    left, right = 1149 / 6432, 5538 / 6432  # independently measured Viewer plot bounds
    assert mirrored["anchor"] == pytest.approx([left + right - anchor[0], anchor[1]])
    assert mirrored["drag_prop"] == "pos_data"


def test_native_legend_caption_inks_replay_without_unlinking_worksheet_labels(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/ScaSmoLines.opju").read_bytes()

    upload = partial(import_origin_page, client, "Smooth.opju")

    asset, page = upload(raw)
    for changes, labels, inks, sources in (
        (
            [(1, "color", "#4C177B"), (0, "text", "Café"), (2, "color", "#0C7858")],
            ["Café", "y2", "y3"],
            ["#000000", "#4c177b", "#0c7858"],
            ["text", "linked_text", "linked_text"],
        ),
        (
            [(1, "text", "Étude"), (1, "color", "#1769A2"), (2, "color", "#000000")],
            ["Café", "Étude", "y3"],
            ["#000000", "#1769a2", "#000000"],
            ["text", "text", "linked_text"],
        ),
    ):
        edits = page["overrides"] + [
            dict(gid=f"axes_0.legend.texts_{i}", prop=prop, value=v) for i, prop, v in changes
        ]
        hot = _render(client, page["chart"], edits, file=asset)
        res = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
        assert res.status_code == 201, res.get_json()
        info = res.get_json()
        saved = read_origin_copy(info)
        asset, page = upload(saved)
        replay = _render(client, page["chart"], page["overrides"], file=asset)
        assert replay["svg"] == hot["svg"]
        fields = {}
        originchart.import_page(saved, page["chart"]["model"]["engine"], fields=fields)
        for i, (label, color, binding) in enumerate(zip(labels, inks, sources, strict=True)):
            gid = f"axes_0.legend.texts_{i}"
            values = _values(_element(replay, gid))
            assert (values["text"], values["color"].lower(), fields[gid, "text"][2]) == (
                label,
                color,
                binding,
            )


def test_native_legend_tracks_the_caption_column_independently_of_its_swatch(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/LogLog.opju").read_bytes()
    (_, _, [layer], stop), *_ = originchart.select_page(raw, None)
    locations = {}
    text = originchart._texts(raw, layer, stop, locations, {})["Legend"][0]
    record = locations["Legend"][0]
    # The second swatch still belongs to plot 2, but uses plot 1's header.
    span = text.encode().index(b"%(2)")
    raw = originwrite._assemble(
        raw, {record: originwrite._rewrite_text(raw[slice(*record)], {(span, span + 4): b"%(1)"})}
    )

    upload = partial(import_origin_page, client, "Linked.opju")

    asset, page = upload(raw)
    chart = page["chart"]
    entries = chart["binding"]["legend"][0]["entries"]
    assert [e["series"] for e in entries] == ["plot1", "plot2", "plot3"]
    assert [e["worksheet_label"]["column"] for e in entries] == ["Book1_B", "Book1_B", "Book1_D"]

    def edit(headers):
        return post_origin_binding(client, asset, chart, depth_headers=headers)

    # The unreferenced series still owns its swatch. It grants no header write.
    assert edit({"Book1_C": {"comment": "unlinked"}}).status_code == 422
    reply = edit({"Book1_B": {"comment": "New heading\r\nSecond line"}})
    assert reply.status_code == 200, reply.get_json()
    updated = reply.get_json()
    # Keep the old displayed caption on only the second entry, even though
    # both entries originally obtained it from the same cell.
    edits = [*page["overrides"], dict(gid="axes_0.legend.texts_1", prop="text", value="x")]
    hot = _render(client, updated, edits, file=asset)
    expected = ["New heading", "x", "x^3"]

    def captions(state):
        return [_values(_element(state, f"axes_0.legend.texts_{i}"))["text"] for i in range(3)]

    assert captions(hot) == expected
    reply = post_origin_copy(client, asset, page, chart=updated, patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved = reply.get_json()
    contents = read_origin_copy(saved)
    (_, _, [layer], stop), _, records, _ = originchart.select_page(contents, None)
    assert (
        opju.worksheet_labels(contents, records["Book1_B"].labels)[3]
        == "New heading\r\nSecond line"
    )
    assert opju.worksheet_labels(contents, records["Book1_C"].labels)[3] == ""
    assert originchart._texts(contents, layer, stop, {}, {})["Legend"][0].splitlines() == [
        r"\l(1) %(1)",
        r"\l(2) x",
        r"\l(3) %(3)",
    ]
    reopened, cold = upload(contents)
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert captions(_render(client, cold["chart"], cold["overrides"], file=reopened)) == expected


def test_worksheet_report_saves_plotted_observations_and_keeps_graph_inside_workbook(project):
    from tavotto.engine import opju, originchart, originembedded

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxNWidth.opju").read_bytes()

    upload = partial(import_origin_page, client, "BoxNWidth.opju")

    asset, panel = upload(raw)
    base = panel["chart"]
    columns = copy.deepcopy(base["model"]["dataset"]["columns"])
    columns["Book2_A@3"][5] = 3.8

    def bind(values):
        table = worksheet_tsv(values, pad=True)
        response = post_origin_binding(client, asset, base, dataset_text=table)
        assert response.status_code == 200, response.get_json()
        return response.get_json()

    shortened = {**columns, "Book2_A@3": columns["Book2_A@3"][:-1]}
    rebound = _render(client, bind(shortened), panel["overrides"], file=asset)
    assert _values(_element(rebound, "axes_0.xticklabels_0"))["text"] == "N=263"
    columns["Book2_A@3"] = columns["Book2_A@3"][:120]
    columns["Book2_B@3"] += [8.5] * 4
    columns["Book2_C@3"] += [9.5] * 20
    chart = bind(columns)
    edits = [
        *panel["overrides"],
        dict(gid="axes_0.xticks", prop="fontsize", value=18),
        dict(gid="axes_1.xticks", prop="fontsize", value=12.5),
        dict(gid="axes_1.xticklabels_0", prop="text", value="Sample A"),
        dict(gid="axes_0", prop="ylim", value=[0, 16]),
        dict(gid="axes_0.fill_2", prop="facecolor", value="#10878A"),
        # Linewidth and the resized first plot range live in the same native header.
        dict(gid="axes_0.fill_0", prop="linewidth", value=2.5),
    ]
    hot = _render(client, chart, edits, file=asset)
    res = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
    assert res.status_code == 201, res.get_json()
    result = res.get_json()
    saved = read_origin_copy(result)
    assert result["preview"] == "absent"
    assert [w[2] for w in opju._windows(saved)] == ["Book2"]
    assert list(originchart._project_pages(saved)) == ["[Book2]GBoxGraph1"]
    (source,) = originembedded.sheet_graphs(raw)
    (target,) = originembedded.sheet_graphs(saved)
    assert source.graph != target.graph and source.name == target.name
    second, panel = upload(saved)
    model = panel["chart"]["model"]
    assert model["dataset"]["columns"] == columns
    assert model["axes"][0]["ylim"] == [0, 16]
    assert next(s for s in model["series"] if s["id"] == "plot3")["style"]["facecolor"] == "#10878A"
    replay = _render(client, panel["chart"], panel["overrides"], file=second)
    assert _values(_element(replay, "axes_0.fill_2")) == _values(_element(hot, "axes_0.fill_2"))
    for state in (hot, replay):
        assert _values(_element(state, "axes_0.fill_0"))["linewidth"] == 2.5
        for axis, size, texts in (
            (0, 18, ["N=120", "N=128", "N=435", "N=283", "N=408"]),
            (1, 12.5, ["Sample A", "Ham", "Bacon", "Sirloin", "Round Steak"]),
        ):
            assert _values(_element(state, f"axes_{axis}.xticks"))["fontsize"] == size
            assert [
                _values(_element(state, f"axes_{axis}.xticklabels_{i}"))["text"]
                for i in range(len(texts))
            ] == texts


def test_report_box_outliers_are_drawn_hollow_and_written_back(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/BoxNWidth.opju").read_bytes()
    asset, panel = import_origin_page(client, "Outliers.opju", raw)

    def outliers(chart):
        return [s for s in chart["model"]["series"] if s["id"].endswith("_inner_outliers")]

    # Origin 2027 draws 1, 9 and 4 of them above three of the five boxes.
    values = panel["chart"]["model"]["dataset"]["columns"]
    counts = [len(chartmodel.series_coordinates(s, values)[0]) for s in outliers(panel["chart"])]
    assert len(counts) == 5 and counts[0] == counts[1] == 0 and min(counts[2:]) > 0

    base = hot = _render(client, panel["chart"], panel["overrides"], file=asset)
    ring = _values(_element(hot, "axes_0.lines_6"))
    assert (ring["marker"], ring["markerfacecolor"], ring["markeredgecolor"]) == (
        "o",
        "#ffffff",
        "#000000",
    )

    # Origin takes a report box's outlier size from elsewhere, so it is not written.
    edits = [*panel["overrides"], dict(gid="axes_0.lines_6", prop="markersize", value=9)]
    hot = _render(client, panel["chart"], edits, file=asset)
    reply = post_origin_copy(client, asset, panel, chart=panel["chart"], patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    # One size is shared by every outlier and mean marker of the report, so the one
    # edit moves ten markers: the refused one and nine that only follow it.
    others = (7, 14, 15, 22, 23, 30, 31, 38, 39)
    refused = sorted(
        [("axes_0.lines_6", "markersize", "unsupported")]
        + [(f"axes_0.lines_{n}", "markersize", "follows") for n in others]
    )
    listed = sorted((e["gid"], e["prop"], e["reason"]) for e in result["not_saved"])
    assert listed == refused
    assert result["nothing_written"] is True
    assert read_origin_copy(result) == raw

    # Another change on the same page is still written beside the refused size.
    title = dict(gid="axes_0.xlabel", prop="color", value="#985691")
    both = [*edits, title]
    hot = _render(client, panel["chart"], both, file=asset)
    reply = post_origin_copy(client, asset, panel, chart=panel["chart"], patches=both, render=hot)
    assert reply.status_code == 201, reply.get_json()
    result = reply.get_json()
    assert "nothing_written" not in result
    copy, opened = import_origin_page(client, "Title.opju", read_origin_copy(result))
    cold = _render(client, opened["chart"], opened["overrides"], file=copy)
    assert assert_saved_or_listed(hot, base, cold, result["not_saved"]) == refused
    assert _values(_element(cold, "axes_0.xlabel"))["color"] == "#985691"

    # The outlier takes its group's color, which the box, whiskers and mean share.
    edits = [*panel["overrides"], dict(gid="axes_0.lines_6", prop="color", value="#FF0000")]
    hot = _render(client, panel["chart"], edits, file=asset)
    reply = post_origin_copy(client, asset, panel, chart=panel["chart"], patches=edits, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved, cold = import_origin_page(client, "Red.opju", read_origin_copy(reply.get_json()))
    replay = _render(client, cold["chart"], cold["overrides"], file=saved)
    for state in (hot, replay):
        assert _values(_element(state, "axes_0.fill_0"))["edgecolor"] == "#ff0000"
        assert _values(_element(state, "axes_0.fill_1"))["edgecolor"] == "#000000"
