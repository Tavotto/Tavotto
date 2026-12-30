"""Projects Origin 2027 has re-saved can be saved back.

The samples in ``fixtures/origin/resaved`` are the public OriginLab projects of
the same names, opened and saved again in Origin 2027.
"""

import ast
from pathlib import Path
from urllib.parse import quote

import pytest

from support.origin_http import (
    assert_saved_or_listed,
    import_origin_page,
    post_origin_copy,
    read_origin_copy,
    untouched_origin_copy,
)
from tavotto.engine import opju
from test_origin_soft_save import _patch, _render, _values, project

__all__ = ["project"]

SAMPLES = Path(__file__).parent / "fixtures/origin/resaved"
ENGINE = Path(opju.__file__).parent

#: sample: (the re-save layouts it is read through, edits that reach its file)
CASES = {
    "3DXRD": (
        {"group increment block", "label settings", "title theme"},
        [("axes_0.xticks", "fontsize", 18.0), ("axes_0.lines_0", "color", "#c0392b")],
    ),
    "BarStick": (
        {"box settings"},
        [("axes_0.xlabel", "text", "East Coast Z"), ("axes_0.lines_0", "color", "#c0392b")],
    ),
    "BeAfBar": (
        {"connector pen", "group increment block", "plot settings"},
        [("axes_0.ylabel", "fontsize", 25.0)],
    ),
    "HeatmapGroup": ({"matrix selection"}, [("axes_0.xlabel", "fontsize", 17.0)]),
    "MatrixBubble": (
        {"bubble legend range", "plot settings", "short axis record"},
        [("axes_0.xlabel", "fontsize", 23.5), ("axes_0.xticks", "fontsize", 20.0)],
    ),
    "ellipse": (
        {"plot settings", "tick display block"},
        [("axes_0.xticks", "fontsize", 20.0), ("axes_0.fill_0", "facecolor", "#c0392b")],
    ),
    "3DConLine": (
        {"column rim", "title theme", "group increment block"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.texts_0", "text", "A ZZ")],
    ),
    "DistributionArea": (
        {
            "short axis record",
            "box settings",
            "box statistics",
            "group block trailer",
            "group increment block",
            "component symbols",
        },
        [("axes_0.lines_0", "color", "#ff00ff"), ("fig.texts_0", "text", "  ZZ")],
    ),
    "MeanRef": (
        {
            "mean reference line",
            "short axis record",
            "group block trailer",
            "group increment block",
        },
        [("axes_0.lines_0", "color", "#ff00ff"), ("fig.texts_0", "text", "Mean ZZ")],
    ),
    "RaisedReliefMap": (
        {"title theme", "colour scale edge", "colour scale decimals"},
        [("axes_0.images_0", "vmin", -718.25)],
    ),
    "arrow": (
        {"short axis record", "arrow record", "plot settings", "long group table"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "2009 ZZ")],
    ),
    "gpyramid": (
        {"plot settings", "pyramid label block"},
        [("axes_0.barseries_0", "facecolor", "#00ffff"), ("axes_0.barseries_0", "linewidth", 3.0)],
    ),
    "xrdpdf": (
        {"label settings", "long group table", "group increment block"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "2-Theta (degree) ZZ")],
    ),
    "BoxNWidth": (
        {
            "box settings",
            "box statistics",
            "group increment block",
            "component symbols",
            "worksheet style",
        },
        [("axes_0.lines_0", "color", "#ff00ff"), ("fig.texts_0", "text", "Sales ZZ")],
    ),
    "HorBox": (
        {"box settings", "component symbols", "box statistics", "group increment block"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "A ZZ")],
    ),
    "Notch": (
        {
            "short axis record",
            "box settings",
            "box statistics",
            "group block trailer",
            "group increment block",
            "notch mean symbol",
        },
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "% (?X) ZZ")],
    ),
    "Speedometer": (
        {"polar axis version", "pie settings", "plot settings", "added axis property"},
        [("axes_1.lines_0", "color", "#ff00ff"), ("fig.texts_0", "fontsize", 36.4)],
    ),
    "clusterellipse": (
        {"scatter centroid", "plot settings"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "Dim1 ZZ")],
    ),
    "gradbars": (
        {"short axis record", "plot settings", "gradient table"},
        [("axes_0.barseries_0", "facecolor", "#00ffff"), ("axes_0.ylabel", "text", "Year ZZ")],
    ),
    "Climate": (
        {"short axis record", "colour scale axis", "polygon drawing"},
        [
            ("axes_0.lines_0", "color", "#ff00ff"),
            ("fig.texts_0", "text", "Book: MBook1 - air.mon.mean.v501.nc ZZ"),
        ],
    ),
    "BoxStyle": (
        {"box settings", "component symbols", "box statistics", "group increment block"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "% (?X) ZZ")],
    ),
    "IShape": (
        {"short axis record", "box settings", "box statistics", "group increment block"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "% (?X) ZZ")],
    ),
    "PieCat": (
        {"pie settings", "plot settings"},
        [("axes_0.patches_0", "facecolor", "#00ffff")],
    ),
    "Ternary0at1node": (
        {"added axis property"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("fig.texts_0", "text", "% of C ZZ")],
    ),
    "csunburst": (
        {"pie ring settings", "plot settings", "sector flags"},
        [("axes_0.ring_1_label_0", "color", "#ff00ff")],
    ),
    "triHeatmap": (
        {"matrix selection", "plain heatmap cells"},
        [("axes_0.xlabel", "text", "Long Name ZZ")],
    ),
    "CorrelationNetwork": (
        {"plot settings", "network settings", "tick display block"},
        [("axes_0.xlabel", "color", "#ff00ff")],
    ),
    "MeanConnBox": (
        {"box settings", "box statistics", "connected box pens", "group increment block"},
        [("axes_0.lines_0", "color", "#ff00ff"), ("axes_0.xlabel", "text", "% (?X) ZZ")],
    ),
    "RadialBub": (
        {"plot settings", "bubble appearance"},
        [("axes_0.legend", "fontsize", 23)],
    ),
    "XPSArea": (
        {"group increment block", "plot settings", "group fill settings"},
        [
            ("axes_0.lines_0", "color", "#ff00ff"),
            ("axes_0.xlabel", "text", "Binding energy (eV) ZZ"),
        ],
    ),
    "gcirbar": (
        {
            "circular bar labels",
            "plot settings",
            "radial label block",
            "polar axis version",
            "added axis property",
        },
        [("axes_0.barseries_0", "facecolor", "#00ffff"), ("axes_0.barseries_0", "linewidth", 2.0)],
    ),
    "waterfallcolorfill": (
        {"axis group start", "group block trailer", "group increment block"},
        [("axes_0.xlabel", "color", "#ff00ff"), ("axes_0", "facecolor", "#00ffff")],
    ),
}

#: Pages to open in the projects that hold more than one.
PAGES = {
    "waterfallcolorfill": "Graph1",
    "3DConLine": "Graph2",
    "DistributionArea": "Graph2",
    "MeanRef": "Graph2",
    "RaisedReliefMap": "Graph1",
    "arrow": "Graph1",
    "gpyramid": "Graph2",
    "xrdpdf": "Graph1",
    "BoxNWidth": "[Book2]GBoxGraph1",
    "HorBox": "Graph2",
    "Notch": "Graph1",
    "Speedometer": "Graph1",
    "clusterellipse": "Graph1",
    "gradbars": "Graph1",
    "Climate": "Graph4",
    "BoxStyle": "Graph1",
    "IShape": "Graph1",
    "PieCat": "Graph2",
    "Ternary0at1node": "Graph1",
    "csunburst": "Graph1",
    "triHeatmap": "Graph1",
    "CorrelationNetwork": "Graph1",
    "MeanConnBox": "Graph1",
    "RadialBub": "Graph1",
    "XPSArea": "Graph1",
    "gcirbar": "Graph1",
}


def _import(client, monkeypatch, name, data):
    used = set()
    note = opju.note_resaved_layout

    def spy(layout):
        used.add(layout)
        note(layout)

    with monkeypatch.context() as patched:
        patched.setattr(opju, "note_resaved_layout", spy)
        asset, page = import_origin_page(client, name, data)
    return asset, page, used


def test_every_checked_layout_has_a_sample():
    saved = set().union(*(layouts for layouts, _ in CASES.values()))
    assert saved == opju.CHECKED_RESAVED_LAYOUTS


def test_an_unchecked_layout_still_withholds_write_back(project, monkeypatch):
    client, _ = project
    checked = opju.CHECKED_RESAVED_LAYOUTS - {"axis group start"}
    monkeypatch.setattr(opju, "CHECKED_RESAVED_LAYOUTS", checked)
    data = (SAMPLES / "waterfallcolorfill.opju").read_bytes()
    _, page, used = _import(client, monkeypatch, "waterfallcolorfill.opju&page=Graph1", data)
    assert used - opju.CHECKED_RESAVED_LAYOUTS == {"axis group start"}
    assert "origin_source" not in page


def test_every_checked_layout_is_still_reported_by_a_reader():
    noted = {
        node.args[0].value
        for path in ENGINE.glob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and getattr(node.func, "attr", getattr(node.func, "id", None)) == "note_resaved_layout"
    }
    assert opju.CHECKED_RESAVED_LAYOUTS <= noted


@pytest.mark.parametrize("name", CASES)
def test_a_resaved_project_is_saved_back(project, monkeypatch, name):
    client, _ = project
    layouts, changes = CASES[name]
    source = (SAMPLES / f"{name}.opju").read_bytes()
    query = f"&page={quote(PAGES[name])}" if name in PAGES else ""
    asset, page, used = _import(client, monkeypatch, f"{name}.opju{query}", source)
    assert used == layouts
    chart = page["chart"]
    base = _render(client, chart, page["overrides"], file=asset)

    untouched_origin_copy(
        post_origin_copy(client, asset, page, chart=chart, patches=page["overrides"], render=base),
        source,
    )

    edits = [*page["overrides"], *(_patch(*change) for change in changes)]
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    copy = read_origin_copy(receipt)
    assert copy != source
    cold_asset, cold_page = import_origin_page(client, f"{name}-saved.opju{query}", copy)
    cold = _render(client, cold_page["chart"], cold_page["overrides"], file=cold_asset)
    listed = assert_saved_or_listed(hot, base, cold, receipt.get("not_saved", []))
    reread = _values(cold["manifest"])
    for gid, prop, value in changes:
        if not any(entry[:2] == (gid, prop) for entry in listed):
            assert reread[gid, prop] == value, (gid, prop)
    assert any(reread[gid, prop] == value for gid, prop, value in changes)
