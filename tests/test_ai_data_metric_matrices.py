# ruff: noqa: F811 - project 是测试夹具
"""表下面是同一批数据按指标转置的副本。每个名字和数值都要能对上。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read, same_table_three_ways


def _comparison():
    groups = ["Alpha", "Beta", "Gamma", "Delta"]
    tasks = [f"Job {i}" for i in range(1, 9)]
    headers = [
        ["Results"],
        ["Problem", *[v for g in groups for v in (g, None)]],
        [None, *(["cost", "accuracy"] * len(groups))],
    ]
    data = [
        [name, *[v for j in range(len(groups)) for v in (140 + i * (j + 1), 0.95 - 0.01 * (i + j))]]
        for i, name in enumerate(tasks)
    ]
    rows = headers + data
    for k, title in enumerate(("Cost", "Accuracy")):
        rows.extend(
            [
                [None],
                [title],
                [None, *tasks],
                *[[g, *[d[1 + 2 * j + k] for d in data]] for j, g in enumerate(groups)],
            ]
        )
    merges = ["A1:I1", "B2:C2", "D2:E2", "F2:G2", "H2:I2", "A13:C13", "A20:C20"]
    return rows, merges


def test_exact_transposes_select_the_primary_region_including_on_reread(tmp_path, monkeypatch):
    path = book(tmp_path, *_comparison())
    s = read(path)
    assert s.region == "A1:I11" and len(s.rows) == 8
    assert s.columns[1:3] == ["Alpha · cost", "Alpha · accuracy"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)
    with adf.xlsxread.XlsxBook(path, max_columns=64) as workbook:
        light = adf._summarize_book(workbook, "Raw", keep_rows=False, parse=adf.parse_cell)
    assert (light.region, light.row_count) == (s.region, len(s.rows))


@pytest.mark.parametrize(
    "cell,value",
    [
        ((14, 2), 0.5),
        ((14, 0), "different"),
        ((13, 1), "other"),
        ((22, 1), None),
        ((24, 2), -1),
        ((12, 4), 123),
    ],
)
def test_changed_values_names_holes_or_unrelated_numbers_are_not_copies(tmp_path, cell, value):
    rows, merges = _comparison()
    i, j = cell
    rows[i] += [None] * max(0, j + 1 - len(rows[i]))
    rows[i][j] = value
    with adf.xlsxread.XlsxBook(book(tmp_path, rows, merges), max_columns=64) as b:
        table = b.read("Raw")
        assert adf._mirrored_tables(table, b.row_numbers, b.merges) is None


def test_metric_heatmaps_keep_their_original_cells_and_one_scale_each(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    book(data, *_comparison())
    out = propose(client, table="t.xlsx", sheet="Raw", render="lazy", understand=False).get_json()
    top, other = out["items"][:2]
    for item, metric in [(top, "accuracy"), (other, "cost")]:
        assert item["title_code"] == "heatmap"
        assert item["values"]["y"] == [
            g + " · " + metric for g in ("Alpha", "Beta", "Gamma", "Delta")
        ]
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"
    (path,) = (data / "tavotto_figures").glob("*_figure*.py")
    assert "A1:I11" in path.read_text("utf-8")


def test_unordered_metrics_do_not_create_an_automatic_fit_and_still_allow_picks(project):
    """打乱行序后第一项指标也不是另一项的横轴。明确点过两列仍按点选画。"""
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    rows, merges = _comparison()
    rows[3], rows[6] = rows[6], rows[3]
    for row in rows[3:11]:
        row[1] += 0.125
    book(data, rows[:11], merges[:5])

    def choices(**answers):
        reply = propose(
            client, table="t.xlsx", sheet="Raw", render="lazy", understand=False, answers=answers
        ).get_json()
        return reply["items"]

    default = choices()
    assert [(item["title_code"], item.get("quantity")) for item in default] == [
        ("heatmap", "accuracy"),
        ("heatmap", "cost"),
    ]
    assert not any(item.get("reading") for item in default)
    x, y = "Alpha · cost", "Alpha · accuracy"
    own = choices(x=x, y=y)[0]["values"]
    assert own["x"] == x and own["y"] == [y]
