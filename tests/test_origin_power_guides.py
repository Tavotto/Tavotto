"""A native formula collection is a set of editable guides, never worksheet traces."""

import io
import math
import re
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from PIL import Image

from support.origin_http import read_origin_copy
from tavotto.engine import originaxisstyle, originchart, originreference
from test_chart_native_api import NS, _render, project as _native_project

project = _native_project
SOURCE = Path(__file__).parent / "fixtures/origin/originlab/Tripartite.opju"
ENGINE = dict(tavotto="t", numpy="n", matplotlib="m")


def _check_viewer_numbers(scene, metric, widened=False):
    # The Viewer draws minor labels first, Matplotlib draws the major ones
    # first. Compare the visible strings on each actual SVG axis, with repeats.
    x = "0.02 0.05 0.2 0.5 2 5 20 50 0.1 1 10"
    if widened:
        x += " 0.01 100"
    y = (
        "0.007 0.02 0.03 0.05 0.07 0.2 0.3 0.5 0.7 2 3 0.01 0.1 1"
        if metric
        else "0.3 0.5 0.7 2 3 5 7 20 30 50 70 1 10 100"
    )
    for dim, expected in (("x", x), ("y", y)):
        texts = scene.findall(f".//*[@id='axes_0.{dim}axis']//{NS}text")
        assert sorted(el.text for el in texts if el.text and el.text[0].isdigit()) == sorted(
            expected.split()
        )


def _check_native_ink(raw, page, scene, axis, counts):
    # The original project embeds a low-resolution rendering independent
    # of this importer. Compare diagonal ink with parallel empty strips.
    start, end = originchart._page_previews(raw, originchart._project_pages(raw))[page]
    rgb = np.asarray(Image.open(io.BytesIO(raw[start:end])).convert("RGB"))
    height, width = rgb.shape[:2]
    _, _, sw, sh = map(float, scene.attrib["viewBox"].split())
    y, x = np.indices((height, width)) + 0.5
    ink = 255.0 - rgb[:, :, 0]
    grey = (np.ptp(rgb, axis=2) == 0) & (ink < 36)
    for exponent, expected in zip((1, -1), counts, strict=True):
        distance = np.full((height, width), np.inf)
        actual = 0
        for i, guide in enumerate(axis["power_guides"]):
            if guide["exponent"] != exponent:
                continue
            node = scene.find(f".//*[@id='axes_0.lines_{i + 2}']/{NS}path")
            if node is None:
                continue
            actual += 1
            # 记录里的浅灰没有启用（跟随网格色），真机导出与网格同色。
            assert "stroke: #d2d2d2" in node.attrib["style"]
            coords = np.array(list(map(float, re.findall(r"[-+0-9.]+", node.attrib["d"]))))
            a, b = coords.reshape(2, 2) * (width / sw, height / sh)
            v = b - a
            q = np.clip(((x - a[0]) * v[0] + (y - a[1]) * v[1]) / (v @ v), 0, 1)
            distance = np.minimum(distance, np.hypot(x - a[0] - q * v[0], y - a[1] - q * v[1]))
        assert actual == expected
        on = ink[grey & (distance < 0.3)]
        off = ink[grey & (distance >= 1.2) & (distance < 1.5)]
        assert min(on.size, off.size) > 300
        assert on.mean() > 2 * off.mean()


@pytest.mark.parametrize(
    ("page", "family", "counts"),
    [("Graph1", 15, (13, 13)), ("Graph4", 15, (13, 13)), ("Graph2", 17, (12, 13))],
)
def test_edit_two_reference_families_and_reopen(project, page, family, counts):
    client, root = project
    raw = SOURCE.read_bytes()

    def upload(payload, name):
        response = client.post(
            "/api/assets/import", query_string=dict(name=name + ".opju", page=page), data=payload
        )
        assert response.status_code == 201, response.get_json()
        data = response.get_json()
        return data["id"], data["imported_chart"]

    file, original = upload(raw, "formula")
    chart = original["chart"]
    axis = chart["model"]["axes"][0]
    guides = axis["power_guides"]
    assert len(chart["model"]["series"]) == 2
    assert len(guides) == 2 * family
    metric = page == "Graph2"
    assert sum("caption" in g for g in guides) == (16 if metric else 14)
    assert guides[0]["factor"] == pytest.approx((10 if metric else 1000) / 0.1591549)
    assert guides[family]["factor"] == pytest.approx(100 / (0.64070659 if metric else 0.016273972))
    assert [g["exponent"] for g in guides] == [1] * family + [-1] * family
    before = _render(client, chart, original["overrides"], file=file)
    scene = ET.fromstring(before["svg"])
    _check_native_ink(raw, page, scene, axis, counts)
    _check_viewer_numbers(scene, metric)
    assert axis["log_ticks"]["x"]["label_subs"] == [2, 5]
    assert axis["log_ticks"]["y"]["label_subs"] == [2, 3, 5, 7]
    name = guides[3]["caption"]
    ordinal = next(i for i, item in enumerate(chart["model"]["texts"]) if item["id"] == name)
    gid = f"fig.texts_{ordinal}"
    label = "0.010 m" if metric else "1.0 in."

    def caption(svg):
        return svg.find(f".//*[@id='{gid}']/{NS}text")

    if page == "Graph1":
        assert guides[3]["caption_x"] == pytest.approx(1.0730191047)
        assert float(caption(scene).get("x")) == pytest.approx(413.65, abs=0.2)
    changes = [
        dict(gid="axes_0.lines_5", prop="color", value="#BB254A"),
        dict(gid="axes_0.lines_5", prop="linewidth", value=2),
        dict(gid="axes_0.lines_5", prop="linestyle", value="--"),
        dict(gid=f"axes_0.lines_{family + 5}", prop="color", value="#008B87"),
        dict(gid=f"axes_0.lines_{family + 5}", prop="linewidth", value=2.5),
        dict(gid="axes_0.lines_11", prop="visible", value=False),
        dict(gid=gid, prop="text", value=label),
        dict(gid="axes_0", prop="xlim", value=[0.01, 100.0]),
    ]
    edits = original["overrides"] + changes
    hot = _render(client, chart, edits, file=file)
    changed = ET.fromstring(hot["svg"])
    _check_viewer_numbers(changed, metric, widened=True)
    assert caption(changed).text == label
    assert caption(changed).get("transform") != caption(scene).get("transform")
    if metric:
        # RLX9 has a stale anchor outside its own curve. When the interval
        # expands, the line and its automatic label must come back together.
        assert scene.find(f".//*[@id='axes_0.lines_8']/{NS}path") is None
        assert scene.find(f".//*[@id='fig.texts_9']/{NS}text") is None
        assert changed.find(f".//*[@id='axes_0.lines_8']/{NS}path") is not None
        assert changed.find(f".//*[@id='fig.texts_9']/{NS}text").text == "1e-05 m"
    body = dict(
        id=file,
        chart=chart,
        patches=edits,
        origin_source=original["origin_source"],
        chart_revision=hot["chart_revision"],
    )
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    candidate = read_origin_copy(receipt)
    assert (
        root / "tavottofile/chart_sources" / (body["origin_source"]["sha256"] + ".opju")
    ).read_bytes() == raw

    def formulas(payload):
        (_, _, [layer], end), *_ = originchart.select_page(payload, page)
        axes = originaxisstyle.read(payload, layer, end, linestyles=originchart.LINESTYLES)
        return [
            expression
            for dim in "xy"
            for expression in re.findall(
                rb"\x01\xff\x12\x00\x02.([^\x03]+)\x03All\x00", axes.scale_record(dim), re.S
            )
        ]

    equations = formulas(raw)
    assert len(equations) == 2 * family
    assert formulas(candidate) == equations
    cold_file, cold = upload(candidate, "replay")
    model = cold["chart"]["model"]
    assert model["dataset"] == chart["model"]["dataset"]
    copied = model["axes"][0]["power_guides"]
    assert len(copied) == 2 * family
    assert copied[3]["pen"] == dict(visible=True, color="#BB254A", linewidth=2, linestyle="--")
    assert copied[9]["pen"]["visible"] is False
    assert copied[family + 3]["pen"]["color"] == "#008B87"
    assert copied[family + 3]["pen"]["linewidth"] == 2.5
    for i, g in enumerate(copied):
        if i not in (3, 9, family + 3):
            assert g == guides[i]
    replay = _render(client, cold["chart"], cold["overrides"], file=cold_file)

    # A label edit also changes the digest used to namespace the source SVG.
    def shape(svg):
        return re.sub(r"tvsrc_[a-f0-9]+_", "tvsrc_", svg)

    assert shape(hot["svg"]) == shape(replay["svg"])


@pytest.mark.parametrize("bad", [b"0.1591549*Y/0", b"0.1591549*Z/1", b"0.1591549*Y/1+run()"])
def test_unrecognized_equation_never_guessed(bad):
    assert originreference._power_relation("x", bad) is None
    assert originreference._power_relation("y", b"1/(0 * x)") is None
    assert originreference._power_relation("x", b"1*Y/1e999") is None


def test_one_unresolved_formula_keeps_the_reference_diagnostic():
    raw = SOURCE.read_bytes()
    expr = b"0.1591549*Y/1000"
    edited = raw.replace(expr, expr.replace(b"*Y", b"*Z"))
    assert edited != raw
    _, chart, _, missing = originchart.import_page(edited, ENGINE, page="Graph1")
    assert "power_guides" not in chart["model"]["axes"][0]
    assert "reference_lines" in missing


@pytest.mark.parametrize("exponent", [1, -1])
def test_power_guides_clip_inverted_axes_and_follow_scale_edits(exponent):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tavotto.engine.svgchart import _reference_line

    fig = Figure()
    canvas = FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.set(xscale="log", yscale="log", xlim=(100, 0.01), ylim=(10, 0.1))
    pen = dict(color="#404040", linewidth=1, linestyle="-", visible=True)
    line = _reference_line(ax, pen, 1, power=dict(factor=2, exponent=exponent))
    xs, ys = line.get_data()
    assert sorted(ys) == pytest.approx([0.1, 10])
    assert list(xs) == pytest.approx([0.05, 5] if exponent == 1 else [0.2, 20])
    ax.set_yscale("linear")
    canvas.draw()
    xs, ys = line.get_data()
    assert len(xs) > 2
    assert all(math.isclose(y, 2 * x**exponent) for x, y in zip(xs, ys, strict=True))
    ax.set_ylim(500, 300)
    canvas.draw()
    assert not len(line.get_xdata())


def test_counted_minor_label_indices_and_dormant_tick_slots():
    from dataclasses import replace

    from matplotlib.figure import Figure

    from tavotto.engine import opju
    from tavotto.engine.chartlogticks import install

    raw = SOURCE.read_bytes()
    (_, _, [layer], end), *_ = originchart.select_page(raw, "Graph1")
    axes = originaxisstyle.read(raw, layer, end, linestyles=originchart.LINESTYLES)
    edge = axes.edges["x", "near"]
    assert edge.suffix == bytes([0, 0, 2, 1, 4, 0, 0])

    def selection(indices):
        varied = replace(edge, suffix=bytes([0, 0, 2, *indices, 0, 0]))
        return originaxisstyle.log_minor_labels(varied, list(range(2, 10)))

    for invalid in ([0, 4], [2, 2], [4, 1], [2, 9], [2]):
        with pytest.raises(opju.OriginFormatError):
            selection(invalid)
    # Only change the subdivision numbers. The independent Reader export
    # for this edit marks 3 and 7 instead of 2 and 5 in every visible decade.
    selected = selection([2, 6])
    assert selected == [3, 7]
    ax = Figure().subplots()
    ax.set(xscale="log", xlim=(0.01584, 58.04))
    axis = ax.xaxis
    axis.set_major_formatter(lambda value, pos: f"{value:g}")
    policy = dict(
        increment=1,
        max_ticks=20,
        linear_decades=1,
        minor_count=0,
        decade_subs=[],
        label_subs=selected,
    )
    install(axis, policy)

    def numbers():
        a, b = sorted(ax.get_xlim())
        return [
            text
            for tick in axis.get_minor_ticks()
            if a <= tick.get_loc() <= b and (text := tick.label1.get_text())
        ]

    def draw():
        from matplotlib.backends.backend_agg import FigureCanvasAgg

        FigureCanvasAgg(ax.get_figure()).draw()

    draw()
    assert numbers() == []
    axis.set_minor_locator(axis.get_major_locator()._tavotto_minor_locator())
    draw()
    assert numbers() == ["0.03", "0.07", "0.3", "0.7", "3", "7", "30"]
    ax.set_xlim(8, 0.1)
    draw()
    assert numbers() == ["0.3", "0.7", "3", "7"]
