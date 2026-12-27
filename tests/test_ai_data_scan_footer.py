"""多组扫描的文件结束符不能混进测量列。每组的横轴仍按自己的记录取。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_reread import rerun
from tests.test_ai_data_xlsx_layers import book, read, same_table_three_ways


def scans():
    return [
        ["Reference", None, None, "Sample", None],
        [None] * 5,
        ["2θ", "Intensity (cps)", None, "2θ", "Intensity (cps)"],
        *[[i / 2, i * i, None, 30 - i / 3, 250 - i * i] for i in range(10, 22)],
        ["*RAS_INT_END", "--", None, "*RAS_INT_END", "--"],
        ["*RAS_DATA_END", "--", None, "*RAS_DATA_END", "--"],
    ]


def test_the_instrument_footer_is_outside_each_trace(tmp_path, monkeypatch):
    path = book(tmp_path, scans())
    s = read(path)
    assert s.region == "A1:E15"
    assert s.header_layers[0] == 2
    assert s.row_numbers == list(range(4, 16))
    assert s.rows[0] == ["5.0", "100", "26.666666666666668", "150"]
    assert recipe.named_xy_pairs(s)
    assert recipe.xy_pairs(s) == (
        ("Reference · 2θ", "Reference · Intensity (cps)"),
        ("Sample · 2θ", "Sample · Intensity (cps)"),
    )
    same_table_three_ways(tmp_path, monkeypatch, path, s)
    top = _proposed_items(tmp_path)[0]
    assert top["title_code"] == "line_points"
    assert top["facts"]["groups"] == 2 and top["unplotted"]["count"] == 0


def test_a_user_selected_region_is_not_shortened(tmp_path):
    p = book(tmp_path, scans())
    s = read(p, region="A1:B17")
    assert s.region == "A1:B17"
    assert s.rows[-1] == ["*RAS_DATA_END", "--"]


@pytest.mark.parametrize(
    "change",
    ["partial", "other", "number", "extra", "gap", "mixed", "constant", "order", "name"],
)
def test_only_exact_closing_pairs_can_end_a_numeric_scan(tmp_path, change):
    rows = scans()
    if change == "partial":
        rows.pop()
    elif change == "other":
        rows[-2][3] = "*RAS_DATA_END"
    elif change == "number":
        rows[-1][1] = 0
    elif change == "extra":
        rows.append([19, 4, None, 13, 2])
    elif change == "gap":
        rows[5] = [None] * 5
    elif change == "mixed":
        rows[8][4] = "baseline"
    elif change == "constant":
        for row in rows[3:-2]:
            row[0] = 17
    elif change == "order":
        rows[5][3] = 1
    elif change == "name":
        rows[2][0] = rows[2][3] = "Day group"
    p = book(tmp_path, rows)
    # 仍能读回去的原表，末行必须在，不能静默截短。
    s = adf.inspect_data_source(p, "Raw", v2=True)
    assert s.region is None and s.row_numbers[-1] == len(rows)


@pytest.mark.parametrize("angle", ["2θ", "2-Theta (deg)"])
def test_overlay_and_panels_keep_all_angles_without_a_straight_fit(tmp_path, angle):
    rows = scans()
    rows[2][0] = rows[2][3] = angle
    path = book(tmp_path, rows)
    s = read(path)
    out = recipe.default_candidates(
        adf.profile_folder(tmp_path),
        table=path.name,
        sheet="Raw",
        confirmed=recipe.Confirmed(),
        values=s,
    )
    assert [item.code for item in out.items] == ["line_points", "trend_facets"]
    trace, panel = [item.recipe for item in out.items]
    assert panel.channel_panels and not trace.channel_panels
    assert panel.stack_xs == trace.stack_xs == tuple(s.columns[::2])
    assert panel.stack == trace.stack == tuple(s.columns[1::2])
    assert panel.stack_labels == ("Reference", "Sample")
    assert [layer.mark for layer in panel.layers] == ["points", "line"]
    data = recipe.with_cells_applied(s, panel)
    assert data.rows == [
        [r[j], r[j + 1], g] for j, g in [(0, "Reference"), (2, "Sample")] for r in s.rows
    ]
    items = _proposed_items(tmp_path)
    assert items[1]["values"]["panels"] == [0, 1]
    assert all(i["facts"]["drawn"] == 24 for i in items)


def test_a_pair_of_ordinary_measurements_is_not_a_diffraction_trace(tmp_path):
    rows = scans()
    rows[2] = ["Voltage", "Current", None, "Voltage", "Current"]
    book(tmp_path, rows)
    assert "scatter_fit" in [i["title_code"] for i in _proposed_items(tmp_path)]


def two_named_scans():
    return [
        ["A", "A", "B", "B"],
        ["2θ", "Intensity", "2θ", "Intensity"],
        *[[10 + i / 2, 100 + i, 20 + i / 2, 200 + i * 2] for i in range(20)],
        ["*RAS_INT_END", "--", "*RAS_INT_END", "--"],
        ["*RAS_DATA_END", "--", "*RAS_DATA_END", "--"],
    ]


@pytest.mark.parametrize("change", ["append", "swap"])
def test_the_saved_reader_stops_when_the_scan_changed(tmp_path, monkeypatch, change):
    rows = two_named_scans()
    s = read(book(tmp_path, rows))
    assert rerun(tmp_path, monkeypatch, s, rows)[1] == [list(r) for r in s.rows]
    if change == "append":
        more = [[20 + i / 2, 500 + i, 30 + i / 2, 600 + i] for i in range(5)]
        changed = [*rows[:-2], *more, *rows[-2:]]
    else:  # 两组连组名一起对调
        changed = [["B", "B", "A", "A"], rows[1]]
        changed += [[r[2], r[3], r[0], r[1]] for r in rows[2:-2]] + rows[-2:]
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, changed)
