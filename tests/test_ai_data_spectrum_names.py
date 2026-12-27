# ruff: noqa: F811 - project 是测试夹具
"""量和单位写在样品之前。原始强度和错开图都必须覆盖源表每列，样品名与列号一一对应。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as C,
    ai_data_figure as adf,
    ai_data_recipe as recipes,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_header_scripts import DOWN, marked
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_special import spectra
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
