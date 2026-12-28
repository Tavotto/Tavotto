# ruff: noqa: F811 - project 是测试夹具
"""读不准就少画、说清楚：没进图的数字不许静默丢掉；生成的脚本重读时，表一换了样子就停下。

判据的主语是两样东西：父进程读出来的摘要，和生成脚本里那句读表表达式在**改过的源文件**上的结果。夹具全是合成小表。
"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_template as tpl
from tests.test_ai_data_bins import profiles
from tests.test_ai_data_channel_axes import traces
from tests.test_ai_data_nested import balanced
from tests.test_ai_data_notebook_runs import run
from tests.test_ai_data_propose import project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

SIDE = [["Time (min)", "Area"], [1, 900], [2, 800], [3, 700]]


def runs():
    return run("control", 30, [0, 1, 2, 4, 5], 6) + run("sample", 120, [0, 0.5, 2, 3], 8)


def rerun(tmp_path, monkeypatch, summary, changed, merges=()):
    """拿原表摘要写出的读表表达式，读改过的那份表。"""
    entry = adf.TableEntry("t.xlsx", "Raw", True, summary)
    expr = tpl._xlsx_reader_expr(entry, "DATA", "SHEET")
    module = runtime(tmp_path, monkeypatch)
    path = book(tmp_path, changed, merges=merges, name="changed.xlsx")
    return eval(expr, {**vars(module), "DATA": path, "SHEET": "Raw"})  # noqa: S307


# --------------------------------------------------------------------------- 静默丢数据


def test_a_table_above_the_runs_is_not_silently_dropped(tmp_path):
    assert read(book(tmp_path, runs())).sections == "runs"
    try:
        s = read(book(tmp_path, [*SIDE, [], *runs()], name="above.xlsx"))
    except adf.DataSourceError:
        return  # 交给用户选一块
    assert s.sections != "runs"


@pytest.mark.parametrize("where", ["between", "after"])
def test_numbers_beside_the_runs_are_reported_as_not_drawn(project, where):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    side = [[None, None, *r] for r in SIDE]
    first, second = run("control", 30, [0, 1, 2, 4], 6), run("sample", 120, [0, 1, 2, 3], 8)
    rows = [*first, *side, *second] if where == "between" else [*first, *second, *side]
    path = book(data, rows)
    s = read(path)
    assert s.sections == "runs" and len(s.unread_rows) == 3
    out = propose(client, table=path.name, render="lazy", understand=False).get_json()
    for item in out["items"]:
        assert item["unplotted"]["count"] >= 3, item
        assert "skipped_missing" not in (item.get("facts") or {})


@pytest.mark.parametrize("word", ["Mean", "平均值", "Total"])
def test_a_summary_row_is_not_another_strain(tmp_path, word):
    rows = balanced()
    assert read(book(tmp_path, rows)).sections == "biological"
    extra = [word, *rows[-1][1:]]
    try:
        s = read(book(tmp_path, [*rows, extra], name="mean.xlsx"))
    except adf.DataSourceError:
        return
    assert s.sections != "biological"


@pytest.mark.parametrize(
    "name", ["weights", "final_weight", "wtfinal", "wt", "加权系数", "权重系数", "WGT1", "pw"]
)
def test_an_unfamiliar_weight_column_stops_the_unweighted_count(name):
    header = ["id", "participant_type", "Attitude_category", name]
    rows = [["1", "Parent", "Yes", "2"], ["2", "Teen", "No", "1"]]
    assert adf._survey_columns(header[:3], [r[:3] for r in rows])
    assert adf._survey_columns(header, rows) == ()


def test_a_register_total_row_is_not_a_category():
    header = ["province code", "province", "county code", "county", "major class"]
    rows = [["34", "A", str(3400 + i), "x", ["north", "south", "east"][i % 3]] for i in range(9)]
    assert adf.frequency_table((header, rows), ("counts", "major class"))
    with pytest.raises(ValueError):
        adf.frequency_table(
            (header, [*rows, ["34", "A", "1", "x", "Total"]]), ("counts", "major class")
        )


# --------------------------------------------------------------------------- 脚本重读


def two_layers(first="ctrl", second="drug"):
    values = {"ctrl": lambda i: [i + 1, i + 2], "drug": lambda i: [i * 9 + 50, i * 9 + 60]}
    return [
        ["t", first, None, second, None],
        [None, "r1", "r2", "r1", "r2"],
        *[[i, *values[first](i), *values[second](i)] for i in range(10)],
    ]


def test_swapped_group_blocks_stop_the_script(tmp_path, monkeypatch):
    merges = ("B1:C1", "D1:E1")
    s = read(book(tmp_path, two_layers(), merges=merges))
    assert s.header_layers
    rerun(tmp_path, monkeypatch, s, two_layers(), merges)
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, two_layers("drug", "ctrl"), merges)


def swapped_channels():
    return [[*r[3:], *r[:3]] for r in traces()]


def other_units():
    rows = traces()
    rows[1] = ["ms", "a.u.", "a.u.", "ms", "a.u.", ""]
    return rows


@pytest.mark.parametrize(
    "changed",
    [swapped_channels, other_units, lambda: [*traces(), [], ["Dose", "Area"], [1, 900], [2, 800]]],
    ids=["swapped", "units", "appended"],
)
def test_channel_script_stops_when_the_table_changes(tmp_path, monkeypatch, changed):
    s = read(book(tmp_path, traces()))
    assert s.trace_pairs
    rerun(tmp_path, monkeypatch, s, traces())
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, changed())


def numbered():
    return [
        ["x1", None, None, "x2", None],
        *[[i, i * 2 + 1, i * 3, i * 5, 100 - i] for i in range(10)],
    ]


@pytest.mark.parametrize(
    "changed",
    [
        lambda: [*numbered(), [], ["Dose", "Area"], [1, 900], [2, 800]],
        lambda: [["x1", "gain", "loss", "x2", "heat"], *numbered()[1:]],
    ],
    ids=["appended", "renamed"],
)
def test_numbered_axis_script_stops_when_the_table_changes(tmp_path, monkeypatch, changed):
    s = read(book(tmp_path, numbered()))
    assert s.numbered_axes
    rerun(tmp_path, monkeypatch, s, numbered())
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, changed())


def test_a_renamed_bin_axis_stops_the_script(tmp_path, monkeypatch):
    merges = ("B1:D1", "B9:G9")
    s = read(book(tmp_path, profiles(), merges=merges))
    assert s.sections == "intervals"
    changed = [
        [v.replace("(nm)", "(µm)") if isinstance(v, str) else v for v in r] for r in profiles()
    ]
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, changed, merges)


def footer(n, extra=()):
    return [
        ["ctrl", "drugA", "drugB"],
        *[[1 + i / 10, 2 + i / 10, 3 + i / 10] for i in range(n)],
        ["A vs B", "0.01", None],
        ["A vs C", "0.002", None],
        *extra,
    ]


@pytest.mark.parametrize(
    "changed",
    [lambda: footer(10), lambda: footer(8, [[], ["Dose", "Area"], [1, 900]])],
    ids=["more_rows", "another_table"],
)
def test_fixed_region_script_stops_when_cells_outside_it_move(tmp_path, monkeypatch, changed):
    s = read(book(tmp_path, footer(8)))
    assert s.region and s.region_guard
    rerun(tmp_path, monkeypatch, s, footer(8))
    new_p = footer(8)
    new_p[-1][1] = "0.5"  # 只改块外的统计值：照常重画
    rerun(tmp_path, monkeypatch, s, new_p)
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, changed())


def survey(weight=False):
    head = ["id", "participant_type", "Attitude_category", *[f"q{i}" for i in range(65)]]
    rows = [
        [i, "Parent" if i < 20 else "Teen", "Yes" if i % 3 else "No", *[i % 5] * 65]
        for i in range(40)
    ]
    if weight:
        return [[*head, "weight"], *[[*r, 1 + math.floor(r[0] % 7)] for r in rows]]
    return [head, *rows]


def test_a_weight_column_added_later_stops_the_survey_script(tmp_path, monkeypatch):
    s = read(book(tmp_path, survey()))
    assert s.frequency[0] == "cross"
    rerun(tmp_path, monkeypatch, s, survey())
    with pytest.raises(ValueError):
        rerun(tmp_path, monkeypatch, s, survey(weight=True))


def test_the_sheet_list_shows_the_original_shape_of_a_counted_table(tmp_path):
    sheet = adf.xlsx_sheets(book(tmp_path, survey()), counts=True)[0]
    assert (sheet["rows"], sheet["columns"]) == (40, 68)
