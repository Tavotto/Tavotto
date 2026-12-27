# ruff: noqa: F811 - project 是测试夹具
"""按相同顺序多次记录的时间表。每一项有独立的量纲与缺测位置，没有给出的组名不能推断。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import project, propose, put  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def observations():
    return [
        ["Week", "pH", "Salt (mg/l)", "Zn (mg/L)", "Iron (µg/l)", "Score"],
        *[
            [
                n,
                7 - i / 5 + n / 8,
                None if i == n == 2 else n + i / 2,
                n - i,
                n + 1 / (1 + i),
                i / (2 + n),
            ]
            for i in range(5)
            for n in range(1, 9)
        ],
    ]


def test_pooled_time_summaries_keep_measurements_separate(tmp_path):
    rows = observations()
    s = read(book(tmp_path, rows))
    items = _proposed_items(tmp_path)
    assert [i["values"]["y"] for i in items] == [[c] for c in s.columns[1:-1]]
    # 趋势图中的空格不补点，按实际画出的点数核对。
    assert [i["facts"]["drawn"] for i in items] == [40, 39, 40, 40]
    for item in items:
        assert item["title_code"] == "line_band" and item["values"]["x"] == "Week"
        assert not item["values"].get("group") and not item["values"].get("unit")
        assert item["facts"]["rows"] == 40
        assert item["quantity"] == item["values"]["y"][0]


def test_cycle_roles_and_manual_selection_still_allow_a_score(tmp_path):
    path = book(tmp_path, observations())
    s = read(path)
    assert s.design[s.columns[0]] == "block"
    items = _proposed_items(tmp_path, answers={"x": "Week", "y": "Score"})
    assert items[0]["values"]["y"] == ["Score"]


def test_other_mixed_scales_in_a_calendar_also_get_separate_bands(tmp_path):
    rows = observations()
    rows[0] = ["月数", "温度（摄氏度）", "流量（m3/s）"]
    book(tmp_path, [row[:3] for row in rows])
    assert [i["values"]["y"] for i in _proposed_items(tmp_path)] == [[c] for c in rows[0][1:]]


@pytest.mark.parametrize("u", ["mg", "µg", "mmol", "g"])
def test_litre_in_a_concentration_accepts_both_symbols(u):
    assert adf.column_unit(f"Salt ({u}/l)") == adf.column_unit(f"Salt ({u}/L)") is not None
    assert adf.column_unit("label (l)") is None
    assert adf.column_unit("Name (salt/l)") is None
    assert adf.column_unit("Depth (mm)") != adf.column_unit("Dye (mM)")


@pytest.mark.parametrize("change", ["name", "grid", "id", "same", "only_one", "text"])
def test_split_only_with_compatible_repeated_time_coordinates(tmp_path, change):
    rows = observations()
    if change == "name":
        rows[0][0] = "Batch"
    elif change == "grid":
        rows[12][0] = 4.5
    elif change == "id":
        rows[0][-1] = "Sample ID"
        for i, row in enumerate(rows[1:]):
            row[-1] = i + 1
    elif change == "same":
        rows[0][1] = "Cu (mg/L)"
        rows[0][4] = "Pb (mg/L)"
    elif change == "only_one":
        rows = rows[:9]
    elif change == "text":
        rows[3][1] = "BDL"
    assert not recipe._cycle_measures(read(book(tmp_path, rows)))


@pytest.mark.parametrize("levels", [(25, 60), (25, 25, 60, 60)])
@pytest.mark.parametrize("jitter", [0.0, 0.2])
def test_cycles_run_under_different_conditions_are_never_averaged(tmp_path, levels, jitter):
    rows = [["Time (h)", "Temp (°C)", "Conc (mM)"]]
    for k, level in enumerate(levels):
        rows += [
            [t, level + jitter * (t % 2), (t + 1) * (1 if level == 25 else 3) + k / 10]
            for t in range(6)
        ]
    s = read(book(tmp_path, rows))
    assert not recipe._cycle_measures(s)
    for item in _proposed_items(tmp_path):
        y = item["values"]["y"]
        assert "Conc (mM)" not in y or item["values"].get("group"), item


def test_a_reading_without_a_unit_gets_its_own_band(tmp_path):
    rows = [["Time (h)", "pH", "Product (mM)", "OD600"]]
    for c in (0, 1):
        rows += [
            [t, 7 - t / 10 - c * 0.4, (t + 1) * (1 + c * 2), (t + 1) * (1 + c) / 10]
            for t in range(6)
        ]
    book(tmp_path, rows)
    assert [i["values"]["y"] for i in _proposed_items(tmp_path)] == [[c] for c in rows[0][1:]]


@pytest.mark.parametrize("extra", [True, False])
def test_a_reading_that_does_not_fit_is_reported_and_can_be_chosen(project, extra):
    _, client, figs, _ = project
    rows = [["Time (h)", "pH", "Salt (mg/l)", "Heat (°C)", "Iron (µm)", "OD600"]]
    for c in (0, 1):
        rows += [
            [t, 7 - t / 10 - c / 9, t + 1 + c, t * 2 + 3 + c, t + 4 + c, (t + 1 + c) / 10]
            for t in range(6)
        ]
    if not extra:
        rows = [r[:-1] for r in rows]
    put(figs, "data/seq.csv", rows)
    reply = propose(client, table="seq.csv", render="lazy", understand=False).get_json()
    assert [i["values"]["y"] for i in reply["items"]] == [[c] for c in rows[0][1:5]]
    left = reply["roles"].get("columns_left")
    assert left == ({"shown": 4, "total": 5} if extra else None)
    if extra:
        assert "OD600" in reply["roles"]["options"]["y"]
        chosen = propose(
            client,
            table="seq.csv",
            answers={"x": "Time (h)", "y": "OD600"},
            render="lazy",
            understand=False,
        ).get_json()
        assert chosen["items"][0]["values"]["y"] == ["OD600"]
