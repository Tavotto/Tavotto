"""Projects Origin 2027 has re-saved can be saved back.

The samples in ``fixtures/origin/resaved`` are the public OriginLab projects of
the same names, opened and saved again in Origin 2027.
"""

import ast
from pathlib import Path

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
}

#: Checked layouts whose pages also carry layouts not yet checked, so no page is
#: offered back through them alone. ``polygon drawing`` has no sample page here;
#: ``test_origin_resaved_layouts.py`` covers it with made bytes.
AWAITING_NEIGHBOURS = {
    "component symbols": "BoxNWidth",
    "connected box pens": "MeanConnBox",
    "mean reference line": "MeanRef",
    "polygon drawing": None,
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
    assert saved | AWAITING_NEIGHBOURS.keys() == opju.CHECKED_RESAVED_LAYOUTS


@pytest.mark.parametrize("layout,name", [item for item in AWAITING_NEIGHBOURS.items() if item[1]])
def test_an_unchecked_neighbour_still_withholds_write_back(project, monkeypatch, layout, name):
    client, _ = project
    data = (SAMPLES / f"{name}.opju").read_bytes()
    _, page, used = _import(client, monkeypatch, f"{name}.opju", data)
    assert layout in used
    assert used - opju.CHECKED_RESAVED_LAYOUTS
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
    asset, page, used = _import(client, monkeypatch, f"{name}.opju", source)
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
    cold_asset, cold_page = import_origin_page(client, f"{name}-saved.opju", copy)
    cold = _render(client, cold_page["chart"], cold_page["overrides"], file=cold_asset)
    listed = assert_saved_or_listed(hot, base, cold, receipt.get("not_saved", []))
    reread = _values(cold["manifest"])
    for gid, prop, value in changes:
        if not any(entry[:2] == (gid, prop) for entry in listed):
            assert reread[gid, prop] == value, (gid, prop)
    assert any(reread[gid, prop] == value for gid, prop, value in changes)
