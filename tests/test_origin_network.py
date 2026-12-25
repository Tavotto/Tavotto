"""Real worksheet relationships, page drawing and verified native network saves."""

import gzip
import json
import math
from copy import deepcopy
from functools import partial
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import opju, originchart, originnetwork
from test_chart_native_api import NS, NUMBER, _render, project as native_project

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
UNIT = 72 / 600


def _style(node):
    return dict(item.strip().split(": ", 1) for item in node.get("style").split(";"))


def _distance(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = max(0, min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length)) if length else 0
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def _compare(svg, reference):
    root = ET.fromstring(svg)
    assert list(map(float, root.get("viewBox").split())) == pytest.approx(
        [0, 0, 6432 * UNIT, 4923 * UNIT]
    )
    edges = root.find(".//*[@id='axes_0.collections_0']")
    for path, (native, width, ink, opacity) in zip(
        edges.iter(NS + "path"), reference["edges"], strict=True
    ):
        style = _style(path)
        assert style["stroke"] == "#" + ink
        assert float(style.get("stroke-width", 1)) == pytest.approx(max(1, width) * UNIT)
        assert float(style.get("stroke-opacity", 1)) == pytest.approx(opacity / 255, abs=1e-6)
        coords = list(map(float, NUMBER.findall(path.get("d"))))
        points = list(zip(coords[::2], coords[1::2], strict=True))
        expected = [(x * UNIT, y * UNIT) for x, y in native]
        assert math.dist(points[0], expected[0]) < 0.25
        assert math.dist(points[-1], expected[-1]) < 0.25
        # The two renderers tessellate a circular arc at different positions.
        for samples, other in ((points, expected), (expected, points)):
            assert (
                max(min(_distance(pt, a, b) for a, b in zip(other, other[1:])) for pt in samples)
                < 0.33
            )
    markers = root.find(".//*[@id='axes_0.lines_0']")
    for node, (x, y, diameter, face, edgewidth, edge) in zip(
        markers.iter(NS + "use"), reference["nodes"], strict=True
    ):
        style = _style(node)
        assert (float(node.get("x")), float(node.get("y"))) == pytest.approx(
            (x * UNIT, y * UNIT), abs=0.12
        )
        assert (style["fill"], style["stroke"]) == ("#" + face, "#" + edge)
        assert float(style.get("stroke-width", 1)) == pytest.approx(edgewidth * UNIT)
        outline = markers.find(
            ".//*[@id='" + node.get("{http://www.w3.org/1999/xlink}href")[1:] + "']"
        )
        assert float(NUMBER.findall(outline.get("d"))[1]) * 2 == pytest.approx(diameter * UNIT)
    text = {t.text: t for t in root.iter(NS + "text")}
    assert set(text) == {row[0] for row in reference["text"]}
    for i, (name, x, y, width, _, size) in enumerate(reference["text"]):
        obj = text[name]
        assert f"font-size: {round(size * UNIT)}px" in obj.get("style")
        assert abs(float(obj.get("y")) - y * UNIT) < 0.4
        if i < len(reference["nodes"]):
            assert abs(float(obj.get("x")) - (x + width / 2) * UNIT) < 0.3
        else:
            assert abs(float(obj.get("x")) - x * UNIT) < 0.4


def test_edit_network_through_shared_bind_render_and_native_save(project):
    client, _ = project
    with gzip.open(FIXTURES / "correlation-network-viewer.json.gz", "rt") as f:
        refs = json.load(f)

    load = partial(import_origin_page, client, "Network.opju")

    fid, page = load((FIXTURES / "CorrelationNetwork.opju").read_bytes())
    chart = page["chart"]
    edges, nodes = chart["model"]["series"]
    scale = edges["stroke_scale"]
    links = scale["links"]
    orig = chart["model"]["dataset"]["columns"]
    assert len(orig[nodes["x"]]) == 9 and len(orig[scale["column"]]) == 36
    _compare(_render(client, chart, page["overrides"], file=fid)["svg"], refs["source"])

    def bind(columns):
        return post_origin_binding(
            client, fid, chart, dataset_text=worksheet_tsv(columns, pad=True)
        )

    cols = deepcopy(orig)
    cols[links["target"]][0] = "Milk"
    response = bind(cols)
    assert response.status_code == 200, response.json
    _compare(_render(client, response.json, page["overrides"], file=fid)["svg"], refs["endpoint"])
    cols[links["target"]][0] = "missing node"
    assert bind(cols).status_code == 422

    for reference, count, hide_first in (
        ("self", 1, False),
        ("triple", 3, False),
        ("zero_first", 2, True),
    ):
        columns = deepcopy(orig)
        columns[links["target"]][:count] = [orig[links["node_keys"]][0]] * count
        if hide_first:
            columns[scale["column"]][0] = 0
        response = bind(columns)
        assert response.status_code == 200, response.json
        _compare(
            _render(client, response.json, page["overrides"], file=fid)["svg"], refs[reference]
        )

    # Coincident but distinct keys do not make a self-link. The observation
    # stays in the worksheet even if its two symbols cover the entire stroke.
    for reference, separation in (("coincident", 0), ("overlap_links", 0.03)):
        columns = deepcopy(orig)
        columns[nodes["x"]][1] = columns[nodes["x"]][0] + separation
        columns[nodes["y"]][1] = columns[nodes["y"]][0]
        if separation:
            columns[links["target"]][1] = columns[links["node_keys"]][1]
        response = bind(columns)
        assert response.status_code == 200, response.json
        assert len(response.json["model"]["dataset"]["columns"][scale["column"]]) == 36
        _compare(
            _render(client, response.json, page["overrides"], file=fid)["svg"], refs[reference]
        )

    # Milk has both incoming and outgoing links. An explicitly retargeted
    # observation must keep the new endpoint when the node itself is renamed.
    cols = deepcopy(orig)
    cols[links["node_keys"]][3] = "03"
    target = cols[links["target"]].index("Milk")
    cols[links["target"]][target] = "Fish"
    response = bind(cols)
    assert response.status_code == 200, response.json
    for key in (links["source"], links["target"]):
        assert response.json["model"]["dataset"]["columns"][key] == [
            "03" if value == "Milk" else value for value in cols[key]
        ]
    # Existing keys cannot collide. Nor can a new observation use a stale key.
    cols[links["node_keys"]][3] = "Fish"
    assert bind(cols).status_code == 422
    cols[links["node_keys"]][3] = "03"
    cols[links["target"]][0] = "Milk"
    assert bind(cols).status_code == 422

    cols = deepcopy(orig)
    cols[nodes["x"]][0], cols[nodes["y"]][0] = 0.35, 0.25
    cols[scale["column"]][0], cols[scale["column"]][4] = -0.85, 0
    cols[links["node_keys"]][0] = "01"
    response = bind(cols)
    assert response.status_code == 200, response.json
    edited = response.json
    expected = deepcopy(cols)
    for key in (links["source"], links["target"]):
        expected[key] = ["01" if v == "Red Meat" else v for v in orig[key]]
    assert edited["model"]["dataset"]["columns"] == expected
    patches = [
        *page["overrides"],
        dict(gid="axes_0.collections_0", prop="linewidth", value=6),
        dict(gid="axes_0.lines_0", prop="markerfacecolor", value="#FFDD99"),
        dict(gid="axes_0.lines_0", prop="markeredgecolor", value="#315585"),
    ]
    hot = _render(client, edited, patches, file=fid)
    _compare(hot["svg"], refs["edited"])
    response = post_origin_copy(client, fid, page, chart=edited, patches=patches, render=hot)
    assert response.status_code == 201, response.json
    copy = read_origin_copy(response.json)
    cid, cold = load(copy)
    assert cold["chart"]["model"]["dataset"]["columns"] == expected
    assert _render(client, cold["chart"], cold["overrides"], file=cid)["svg"] == hot["svg"]


@pytest.mark.parametrize(
    ("reference", "right", "bottom"), [("thin", 2834, 4628), ("short", 5026, 2436)]
)
def test_network_color_scale_follows_resized_axes_in_native_copy(project, reference, right, bottom):
    client, _ = project
    source = (FIXTURES / "CorrelationNetwork.opju").read_bytes()
    with gzip.open(FIXTURES / "correlation-network-viewer.json.gz", "rt") as f:
        expected = json.load(f)[reference]

    load = partial(import_origin_page, client, "Network.opju")

    fid, panel = load(source)
    chart = panel["chart"]
    columns = deepcopy(chart["model"]["dataset"]["columns"])
    links = chart["model"]["series"][0]["stroke_scale"]["links"]
    columns[links["target"]][0] = columns[links["source"]][0]
    bound = post_origin_binding(client, fid, chart, dataset_text=worksheet_tsv(columns, pad=True))
    assert bound.status_code == 200, bound.json
    viewport = [642 / 6432, 1 - bottom / 4923, (right - 642) / 6432, (bottom - 244) / 4923]
    patches = [*panel["overrides"], dict(gid="axes_0", prop="position", value=viewport)]
    hot = _render(client, bound.json, patches, file=fid)
    _compare(hot["svg"], expected)
    saved = post_origin_copy(client, fid, panel, chart=bound.json, patches=patches, render=hot)
    assert saved.status_code == 201, saved.json
    cid, cold = load(read_origin_copy(saved.json))
    assert cold["chart"]["model"]["dataset"] == bound.json["model"]["dataset"]
    _compare(_render(client, cold["chart"], cold["overrides"], file=cid)["svg"], expected)


def _compare_horizontal_scale(svg, expected):
    root = ET.fromstring(svg)
    scale = root.find(".//*[@id='axes_1.colorbar.solids']")
    for path, (ink, lo, hi) in zip(scale.iter(NS + "path"), expected["swatches"], strict=True):
        coords = list(map(float, NUMBER.findall(path.get("d"))))
        assert _style(path)["fill"] == "#" + ink
        bounds = [min(coords[::2]), min(coords[1::2]), max(coords[::2]), max(coords[1::2])]
        assert bounds == pytest.approx([v * UNIT for v in (*lo, *hi)], abs=UNIT)
    ticks = root.find(".//*[@id='axes_1.xaxis']")
    for label, (value, x, y) in zip(ticks.iter(NS + "text"), expected["labels"], strict=True):
        assert label.text == value
        assert (float(label.get("x")), float(label.get("y"))) == pytest.approx(
            (x * UNIT, y * UNIT), abs=UNIT * 1.5
        )
    marks = []
    for use in ticks.iter(NS + "use"):
        x, y = float(use.get("x")), float(use.get("y"))
        ref = use.get("{http://www.w3.org/1999/xlink}href")[1:]
        _, _, dx, dy = map(float, NUMBER.findall(root.find(f".//*[@id='{ref}']").get("d")))
        marks.append((x, y, x + dx, y + dy))
    native = [tuple(v * UNIT for p in pair for v in p) for pair in expected["ticks"]]
    for actual, wanted in zip(sorted(marks), sorted(native), strict=True):
        assert actual == pytest.approx(wanted, abs=UNIT * 1.5)


@pytest.mark.parametrize(
    ("case", "gid", "prop", "value"),
    (
        ("half", "axes_0", "position", [642 / 6432, 1 - 2436 / 4923, 2192 / 6432, 2192 / 4923]),
        ("ticks", "axes_1.xticks", "length", 6 * (72 / 70)),
        ("long_ticks", "axes_1.xticks", "length", 40 * (72 / 70)),
        ("palette", "axes_1.colorbar", "cmap", "viridis"),
    ),
)
def test_horizontal_scale_edits_keep_its_ticks_and_layout_on_native_reopen(
    project, case, gid, prop, value
):
    from tavotto.engine import originwrite

    client, _ = project
    with gzip.open(FIXTURES / "horizontal-scale-viewer.json.gz", "rt") as stream:
        ref = json.load(stream)
    # Change only the guide in an existing real project. Both annotation records
    # come from OriginLab projects and the comparison comes from the official Viewer.
    source = (FIXTURES / "CorrelationNetwork.opju").read_bytes()
    old = bytes.fromhex(ref["original_guide"])
    assert source.count(old) == 1
    begin = source.index(old)
    raw = originwrite._assemble(
        source, {(begin, begin + len(old)): bytes.fromhex(ref["horizontal_guide"])}
    )

    load = partial(import_origin_page, client, "Across.opju")

    fid, panel = load(raw)
    chart = panel["chart"]
    _compare_horizontal_scale(
        _render(client, chart, panel["overrides"], file=fid)["svg"], ref["pages"]["source"]
    )
    if case == "ticks":
        # Inspector lengths are in layout points. Converted to the original page
        # they need not land on an exact native tick pen step.
        fractional = [*panel["overrides"], dict(gid=gid, prop=prop, value=value - 0.03)]
        live = _render(client, chart, fractional, file=fid)
        preview = post_origin_copy(client, fid, panel, chart=chart, patches=fractional, render=live)
        assert preview.status_code == 409
        assert preview.json["code"] == "origin_copy_scale_tick_length"
        assert preview.json["params"]["patches"] == [dict(gid=gid, prop=prop, value=value)]
    patches = [*panel["overrides"], dict(gid=gid, prop=prop, value=value)]
    hot = _render(client, chart, patches, file=fid)
    expected = ref["pages"][case]
    _compare_horizontal_scale(hot["svg"], expected)
    response = post_origin_copy(client, fid, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.json
    cold_id, cold = load(read_origin_copy(response.json))
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    _compare_horizontal_scale(
        _render(client, cold["chart"], cold["overrides"], file=cold_id)["svg"], expected
    )


def test_shared_native_tick_length_accounts_for_both_arms():
    from dataclasses import replace

    from tavotto.engine import opju, originscaleaxis

    edge = originscaleaxis.ScaleEdge(0, 0, b"", 2 << 26, {}, b"", b"", 1.25)
    both = replace(edge, flags=3 << 26)
    nearest = originscaleaxis.nearest_tick_length
    assert nearest([edge], 10.87) == 10.875
    assert nearest([edge, both], 10.87) == 10.75
    assert nearest([both, edge], 0) == 0
    assert nearest([both, edge], edge.length_in_points(65535)) == edge.length_in_points(65534)
    for value in (-1, float("nan"), float("inf"), True, "6", edge.length_in_points(65536)):
        with pytest.raises(opju.OriginFormatError):
            nearest([edge, both], value)


def test_network_nodes_open_without_omissions_only_with_the_verified_symbol(monkeypatch):
    raw = (FIXTURES / "CorrelationNetwork.opju").read_bytes()
    engine = dict(tavotto="test", matplotlib="test", numpy="test")
    *_, omissions = originchart.import_page(raw, engine)
    assert "symbol_appearance" not in omissions
    real = originnetwork.add_network

    def other_shape(raw, plot, *args, **kwargs):
        record = bytearray(plot[0])
        record[23] = 3
        return real(raw, (bytes(record), *plot[1:]), *args, **kwargs)

    monkeypatch.setattr(originnetwork, "add_network", other_shape)
    with pytest.raises(opju.OriginFormatError, match="Unsupported network node symbol"):
        originchart.import_page(raw, engine)
