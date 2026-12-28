# ruff: noqa: F811 - project 是测试夹具
"""按条件报告的百分比要能从读数复算，不能把最大参考值或固定时间当作一组。"""

from statistics import mean, stdev

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

CONDITIONS = [f"{i} nM Salt" for i in range(4)]


def series():
    percent = [[-2, 30, -5, 43], [0, 15, 10, 30], [-3, 48, -7, 37]]
    limits = [2.1, 2.3, 1.7]
    return [
        ["Max Response", None, "Time (s)", *CONDITIONS],
        *[[x, None, 12, *[1 + y * (x - 1) / 100 for y in row]] for row, x in zip(percent, limits)],
        [],
        *[[None, None, f"2025-05-0{i}", *r] for i, r in enumerate(percent, 1)],
        [],
        [None, None, "Mean", *map(mean, zip(*percent))],
        [None, None, "SD", *map(stdev, zip(*percent))],
    ]


def test_normalized_readings_keep_negative_values_and_the_stated_sd(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    rows = series()
    path = book(folder, rows)
    s = read(path)
    assert s.columns == CONDITIONS and s.sections == "normalized"
    assert s.section_details == ("Response (%) · Time (s) = 12",)
    assert [[float(v) for v in r] for r in s.rows] == [r[3:] for r in rows[5:8]]
    out = propose(client, table=path.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "points_mean" and top["values"]["y"] == CONDITIONS
    # 允许分组分布作为备选，但不能拿第一个条件作横轴去拟合其余条件。
    assert all(
        i["values"]["family"] in ("comparison", "distribution") and i["values"]["y"] == CONDITIONS
        for i in out["items"]
    )
    assert top["values"]["layers"][-1] == {
        "mark": "errorbar",
        "summary": "mean_sd",
        "role": "overlay",
    }
    done = commit(client, out["session"], top["id"]).get_json()
    assert done["data_check"] == "verified"
    # 只点上半块时画原始读数，不跨区读下方结果。
    raw = propose(
        client, table=path.name, sheet="Raw", region="A1:G4", render="lazy", understand=False
    ).get_json()
    assert raw["items"][0]["values"]["y"] == CONDITIONS
    assert read(path, region="A1:G4").sections is None
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", "normalized") == (s.columns, s.rows)
    rows[5][3] = 2
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(book(folder, rows), "Raw", "normalized")


@pytest.mark.parametrize(
    "i,j,value",
    [
        (1, 0, 1),
        (2, 2, 13),
        (2, 3, "ND"),
        (5, 4, -100),
        (5, 2, "2025-05-02"),
        (9, 5, 88),
        (10, 2, "SEM"),
        (10, 6, 0),
        (0, 5, CONDITIONS[0]),
        (1, 1, "note"),
        (6, 0, 12),
    ],
)
def test_reference_is_not_enough_to_combine_unrelated_blocks(i, j, value):
    rows = series()
    rows[i][j] = value
    table = [["" if v is None else str(v) for v in r] for r in rows if r]
    assert adf.measured_sections(table, list(range(1, len(table) + 1)), []) is None
