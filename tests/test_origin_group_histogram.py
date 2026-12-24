"""A scatter page and its rotated histogram share the same worksheet after native save."""

import io
import itertools
import json
import math
import re
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import chartmodel, opju, originaxisstyle, originchart, originwrite
from test_chart_native_api import NS, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _check_vertices(svg, groups):
    scene = ET.fromstring(svg)
    for i, expected in enumerate(groups):
        paths = scene.find(f".//*[@id='axes_1.barseries_{i}']").findall(f".//{NS}path")
        assert len(paths) == len(expected)
        for path, native in zip(paths, expected, strict=True):
            vertices = list(map(float, re.findall(r"[-+]?\d+(?:\.\d+)?", path.attrib["d"])))
            points = list(zip(vertices[::2], vertices[1::2], strict=True))
            assert len(points) == 4
            # Viewer and SVG may start on different corners or wind oppositely.
            assert (
                min(
                    max(math.dist(a, b) for a, b in zip(order, native, strict=True))
                    for order in itertools.permutations(points)
                )
                < 0.21
            )


def _check_identity_against_embedded_preview(raw, svg):
    import numpy as np
    from PIL import Image

    start, end = originchart._page_previews(raw, originchart._project_pages(raw))["Graph1"]
    rgb = np.asarray(Image.open(io.BytesIO(raw[start:end])).convert("RGB"))
    height, width = rgb.shape[:2]
    assert (width, height) == (200, 152)
    page = ET.fromstring(svg)
    _, _, sw, sh = map(float, page.attrib["viewBox"].split())
    path = page.find(".//*[@id='axes_0.lines_2']").find(NS + "path")
    assert "stroke: #404040" in path.attrib["style"] and "stroke-dasharray" in path.attrib["style"]
    coords = np.array(list(map(float, re.findall(r"[-+]?\d+(?:\.\d+)?", path.attrib["d"]))))
    a, b = coords.reshape(2, 2) * (width / sw, height / sh)
    # Inside this part of the source thumbnail, only the guide paints neutral
    # pixels. Select its ink independently of the Tavotto line coordinates.
    y, x = np.indices((height, width))
    ink = (
        (x >= 40)
        & (x <= 88)
        & (y > 68)
        & (y < 123)
        & (rgb.max(2) < 240)
        & (np.ptp(rgb, axis=2) <= 1)
    )
    assert ink.sum() == 40
    slope = (b[1] - a[1]) / (b[0] - a[0])
    distances = abs(y[ink] + 0.5 - a[1] - slope * (x[ink] + 0.5 - a[0])) / math.hypot(1, slope)
    assert max(distances) < 0.76


@pytest.mark.parametrize("variant", ["original", "stored"])
def test_source_measurement_updates_native_scatter_difference_and_group_counts(project, variant):
    client, _ = project
    stored = variant == "stored"
    path = FIXTURES / ("CornerHist-stored-counts.opju" if stored else "CornerHist.opju")
    original = path.read_bytes()
    oracle = json.loads((FIXTURES / "corner-histogram-viewer.json").read_text())

    def upload(raw, name):
        return import_origin_page(client, f"{name}.opju", raw)

    file, page = upload(original, "Corner")
    chart, edits = page["chart"], page["overrides"]
    model = chart["model"]
    assert model["column_differences"] == {"Book1_D": ["Book1_A", "Book1_B"]}
    assert model["axes"][1]["rotation"] == -45
    assert page["omissions"] == []
    columns = model["dataset"]["columns"]
    scatter, *bars = model["series"]
    assert (scatter["x"], scatter["y"]) == ("Book1_A", "Book1_B")
    assert [chartmodel.series_coordinates(s, columns)[1] for s in bars] == [
        [6, 3, 3, 3] if stored else [3, 3, 6, 3],
        [1, 4, 8, 3, 1],
    ]
    hot_svg = _render(client, chart, edits, file=file)["svg"]
    _check_vertices(hot_svg, oracle[variant]["groups"])
    _check_identity_against_embedded_preview(original, hot_svg)

    def png(asset, state, overrides):
        r = client.post(
            "/api/engine/preview_png", json=dict(id=asset, chart=state, patches=overrides, w=800)
        )
        assert r.status_code == 200
        return r.data

    def save_copy(state, hot, name):
        response = post_origin_copy(client, file, page, chart=state, patches=edits, render=hot)
        assert response.status_code == 201, response.get_json()
        receipt = response.get_json()
        assert receipt["preview"] == "updated_with_secondary"
        candidate = read_origin_copy(receipt)
        return upload(candidate, name)

    if stored:
        # A style edit must not refresh the cached bars, even on native reopen.
        edits = [*edits, dict(gid="axes_1.barseries_0", prop="edgecolor", value="#36905F")]
        styled = _render(client, chart, edits, file=file)
        assert "#36905f" in styled["svg"].lower()
        _check_vertices(styled["svg"], oracle[variant]["groups"])
        new_file, new_page = save_copy(chart, styled, "Styled")
        assert new_page["omissions"] == page["omissions"]
        assert png(new_file, new_page["chart"], new_page["overrides"]) == png(file, chart, edits)
        file, page = new_file, new_page
        chart, edits = page["chart"], page["overrides"]
        model = chart["model"]
        columns = model["dataset"]["columns"]
        scatter, *bars = model["series"]
        assert _render(client, chart, edits, file=file)["svg"] == styled["svg"]

    def change(name, value):
        table = [list(row) for row in zip(*columns.values(), strict=True)]
        table[0][list(columns).index(name)] = value
        return client.post(
            "/api/svg/chart/bind",
            json={
                "file": file,
                "existing_chart": chart,
                "scene_digest": model["scene_digest"],
                "dataset_text": "\n".join("\t".join(map(str, row)) for row in [columns, *table]),
            },
        )

    assert change("Book1_D", 0.25).status_code == 422
    response = change("Book1_A", columns["Book1_B"][0] + 0.25)
    assert response.status_code == 200, response.get_json()
    updated = response.get_json()
    values = updated["model"]["dataset"]["columns"]
    assert values["Book1_D"][0] == 0.25
    assert [chartmodel.series_coordinates(s, values)[1] for s in bars] == [
        [2, 3, 6, 4],
        [1, 4, 8, 3, 1],
    ]
    hot = _render(client, updated, edits, file=file)
    _check_vertices(hot["svg"], oracle["edited"]["groups"])
    other, reopened = save_copy(updated, hot, "Edited")
    assert reopened["omissions"] == []
    assert all(
        "cache" not in s["sample_histogram"] for s in reopened["chart"]["model"]["series"][1:]
    )
    cold = reopened["chart"]
    assert cold["model"]["dataset"] == updated["model"]["dataset"]
    assert cold["model"]["column_differences"] == model["column_differences"]

    assert _render(client, cold, reopened["overrides"], file=other)["svg"] == hot["svg"]
    assert png(other, cold, reopened["overrides"]) == png(file, updated, edits)
    assert path.read_bytes() == original


def test_stored_counts_require_the_same_group_membership_and_grid():
    raw = (FIXTURES / "CornerHist-stored-counts.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, dict(tavotto="t", numpy="n", matplotlib="m"))
    model = chart["model"]
    bar = model["series"][1]
    columns = model["dataset"]["columns"]
    groups = columns["Book1_C"]
    recipe = bar["sample_histogram"]

    def heights(**changes):
        series = dict(bar, sample_histogram={**recipe, **changes})
        return chartmodel.series_coordinates(series, columns)[1]

    assert heights() == [6, 3, 3, 3]
    assert heights(start=-4) == heights(bins=7) == [3, 3, 6, 3]
    assert heights(step=2) == [6, 9]
    assert heights(group_index=1) == [1, 4, 8, 3, 1]
    # Group size alone cannot detect two observations trading places.
    groups[1], groups[3] = groups[3], groups[1]
    assert heights() == [2, 4, 6, 3]
    groups[1], groups[3] = groups[3], groups[1]
    assert heights() == [6, 3, 3, 3]


def test_a_different_active_reference_expression_is_reported_by_the_importer():
    raw = (FIXTURES / "CornerHist.opju").read_bytes()
    selected = originchart.select_page(raw, "Graph1")
    cartesian = originaxisstyle.read(raw, *selected[0][2], linestyles=originchart.LINESTYLES)
    expression = b"\x01\xff\x12\x00\x01\x01x\x03All\0"
    assert cartesian.body.count(expression) == 1
    body = cartesian.body.replace(expression, expression.replace(b"x", b"y"))
    span, packet = replace(cartesian, body=body).write(raw, {}, opju.encode_varint)
    changed = originwrite._assemble(raw, {span: packet})
    _, chart, _, missing = originchart.import_view(
        changed,
        originchart.select_page(changed, "Graph1"),
        dict(tavotto="t", numpy="n", matplotlib="m"),
    )
    assert "identity_line" not in chart["model"]["axes"][0]
    assert "reference_lines" in missing


def test_identity_line_follows_scale_and_viewport_edits_at_draw_time():
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tavotto.engine.svgchart import _reference_line

    figure = Figure()
    canvas = FigureCanvasAgg(figure)
    ax = figure.subplots()
    ax.set(xlim=(1, 10), ylim=(10, 1))
    line = _reference_line(ax, dict(color="#404040", linewidth=2, linestyle="--"), 1)
    assert list(line.get_xdata()) == [1, 10]
    ax.set_xscale("log")
    canvas.draw()
    xs, ys = line.get_data()
    assert len(xs) > 2 and list(xs) == list(ys)
    assert (xs[0], xs[-1]) == (1, 10)
    ax.set_ylim(20, 30)
    canvas.draw()
    assert len(line.get_xdata()) == 0


def test_formula_must_belong_to_the_histogram_column_and_match_its_values():
    source = (FIXTURES / "CornerHist.opju").read_bytes()
    assert source.count(b"A-B") == 1
    for expression in (b"A+B", b"B-A"):
        changed = source.replace(b"A-B", expression)
        with pytest.raises(originchart.LayerSelectionRequired) as error:
            originchart.import_view(
                changed,
                originchart.select_page(changed, "Graph1"),
                dict(tavotto="test", matplotlib="test", numpy="test"),
                suggest_layers=True,
            )
        assert error.value.numbers == [1]
