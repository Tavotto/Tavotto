# ruff: noqa: F811 - project 是测试夹具
"""量和单位写在样品之前。原始强度和错开图都必须覆盖源表每列，样品名与列号一一对应。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as C,
    ai_data_figure as adf,
    ai_data_propose as prop,
    ai_data_recipe as recipes,
    ai_data_template as tpl,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_header_scripts import DOWN, marked
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_special import spectra
from tests.test_ai_data_template import needs_worker, probe
from tests.test_ai_data_xlsx_layers import book, read

SIGNAL = "Intensity(a.u.)"
SAMPLES = ["Resin", "Resin-Fe3O4", "Coated", "Coated thin", "Bare"]
YS = [SIGNAL + " OF " + s for s in SAMPLES]
X = "2Theta(deg.)"


def scan(folder, n=5):
    rows = [[X, *YS[:n]], *spectra(n)]
    return marked(
        book(folder, rows),
        {YS[1]: [(SIGNAL + " OF Resin-Fe", ""), ("3", DOWN), ("O", ""), ("4", DOWN)]},
    )


def test_prefix_retains_source_names_units_and_all_values(tmp_path):
    path = scan(tmp_path)
    s = read(path)
    assert C.shared_quantity(YS) == (SIGNAL, SAMPLES)
    assert s.columns == [X, *YS]
    assert adf.column_unit(YS[2], s) == adf.column_unit("A (a.u.)", s) is not None
    assert adf.unit_shown(YS, s) == "a.u."
    items = _proposed_items(tmp_path, table=path.name, sheet="Raw")
    assert items[0]["title_code"] == "line_points"
    assert items[0]["values"]["x"] == X and items[0]["values"]["y"] == YS
    assert items[-1]["title_code"] == "offset_lines"


@pytest.mark.parametrize("choice", [0, -1])
def test_overlay_and_offset_keep_the_sample_identity_and_verified_data(project, choice):
    _, client, figs, _ = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = scan(folder)
    original = path.read_bytes()
    out = propose(client, table=path.name, sheet="Raw", render="lazy", understand=False).get_json()
    item = out["items"][choice]
    assert item["title_code"] == ("line_points" if choice == 0 else "offset_lines")
    status = commit(client, out["session"], item["id"]).get_json()
    assert status["data_check"] == "verified"
    script = (figs / status["script"]).read_text(encoding="utf8")
    assert "Resin-Fe$_{3}$O$_{4}$" in script and "2θ(deg.)" in script
    assert all(repr(name) in script for name in YS)
    assert path.read_bytes() == original


def test_selecting_a_subset_keeps_the_named_columns_and_order(tmp_path):
    path = scan(tmp_path)
    subset = [YS[4], YS[0]]
    items = _proposed_items(
        tmp_path, table=path.name, sheet="Raw", answers={"x": X, "y": subset, "group": "none"}
    )
    assert all(item["values"]["y"] == subset for item in items)


@pytest.mark.parametrize(
    "value",
    [
        "Intensity(mV) of Bare",
        "Absorbance(a.u.) of Bare",
        "Intensity(a.u.) of resin",
        "Intensity(a.u.) of ",
        "Intensity(a.u.) offset",
        "Intensity(a.u.) of S (mV)",
        "Intensity(a.u.) of S fit",
    ],
)
def test_ambiguous_prefix_never_promises_a_shared_signal(value):
    assert C.shared_quantity([YS[0], value]) is None


def test_incompatible_signal_units_cannot_share_one_axis(tmp_path):
    other = "Intensity (mV) of Sample"
    cols = [YS[0], other]
    s = read(book(tmp_path, [[X, *cols], *spectra(2)]))
    assert not recipes.multi_y_ok(s, cols)
    assert all(i["title_code"] != "offset_lines" for i in _proposed_items(tmp_path))


def test_explicitly_different_quantities_are_not_one_signal(tmp_path):
    cols = [*YS[:3], "Absorbance(a.u.) OF fourth"]
    s = read(book(tmp_path, [[X, *cols], *spectra(4)]))
    assert recipes.panel_columns(s, cols) is None
    assert all(i["title_code"] != "offset_lines" for i in _proposed_items(tmp_path))


def test_signal_unit_is_not_duplicated_from_the_row(tmp_path):
    s = read(book(tmp_path, [[X, *YS], ["deg", *(["a.u."] * 5)], *spectra(5)]))
    assert s.units_row
    assert adf.axis_label(YS[0], s) == YS[0]
    assert adf.shared_row_unit(YS, s) is None


@needs_worker
@pytest.mark.parametrize("cap", [None, 116.0, 80.0])
def test_long_labels_leave_room_for_the_scan_and_keep_the_scale_clear(tmp_path, cap):
    tail = "Hollow Fe3O4-SiO2-Chitosan"
    sample = SIGNAL + " OF " + tail
    path = marked(
        book(tmp_path, [[X, *YS[:4], sample], *spectra(5)]),
        {
            sample: [
                (SIGNAL + " OF Hollow Fe", ""),
                ("3", DOWN),
                ("O", ""),
                ("4", DOWN),
                ("-SiO", ""),
                ("2-", DOWN),
                ("Chitosan", ""),
            ]
        },
    )
    (entry,) = adf.profile_folder(tmp_path).tables
    project = str(tmp_path)
    out = prop.propose(tmp_path, project=project, folder=None, render="lazy", understand=False)
    try:
        last = out["items"][-1]
        assert last["title_code"] == "offset_lines"
        _, item = prop.get_item(project, out["session"], last["id"])
        style = dict(tpl._STYLE_DEFAULTS)
        if cap:
            style["max_width_mm"] = cap
        rendered = tpl.render_recipe_script(
            entry, item.recipe, data_rel=path.name, stem="fig", style=style
        )
        got = probe(
            tmp_path,
            rendered,
            """
fig.draw_without_rendering()
ax,=fig.axes
scale,=[l for l in ax.lines if l.get_label() == "_scale"]
label,=[t for t in ax.texts if t.get_text().endswith("a.u.")]
ticks=[t for t in ax.get_yticklabels() if t.get_text()]
texts=[t.get_window_extent() for t in ticks+[label]]
result=dict(
    width=fig.get_figwidth()*25.4,
    ratio=ax.bbox.width/fig.bbox.width,
    clear=bool(label.get_window_extent().x0 > scale.get_window_extent().x1+1),
    inside=all(b.x0>=0 and b.x1<=fig.bbox.width for b in texts),
    separate=all(not a.overlaps(b) for a,b in zip(texts,texts[1:])),
    name=ticks[-1].get_text(),
)
""",
        )
        assert got["width"] == pytest.approx(cap or 150.0)
        assert got["ratio"] >= (0.42 if cap == 80.0 else 0.5)
        assert got["inside"] and got["separate"] and got["clear"]
        assert (
            got["name"].replace("-\n", "-").replace("\n", " ")
            == "Hollow Fe$_{3}$O$_{4}$-SiO$_{2}$-Chitosan"
        )
    finally:
        prop.discard(project, out["session"])
