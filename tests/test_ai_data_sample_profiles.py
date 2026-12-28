# ruff: noqa: F811 - project 是测试夹具
"""样品序列在两个区段的坐标重新开始，不跨越空行和大间距连线。"""

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def profiles():
    def row(s, x, y):
        return [s, x, y, 0.2, 2 * y, 0.4]

    return [
        ["Sample ID", "Age", "Temperature", "Temperature-uncertainty", "Depth", "Depth_SD"],
        [None, "ka BP", "°C", "°C", "m", "m"],
        row("A1", 1, 2),
        row("A2", 3, 3),
        ["A3", 4, None, None, 5, 0.3],
        row("A4", 500, 1),
        [],
        row("B1", 2, 5),
        row("B2", 4, 3),
        row("B3", 6, 8),
        row("B4", 7, 2),
    ]


def test_separate_runs_with_paired_units_keep_both_uncertainties(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    rows = profiles()
    # 另一张表按自己的坐标采样，用户需要选区。
    path = book(
        data,
        [
            [*r, *([None] * (7 - len(r))), *extra]
            for r, extra in zip(
                [*rows, [], []], [["Date", "Trace"], *[[i, i + 5] for i in range(12)]]
            )
        ],
    )
    area = "A1:F11"
    blocks = layout.data_blocks(path, "Raw")
    assert {b["region"] for b in blocks} == {area, "H1:I13"}
    s = read(path, region=area)
    assert s.header_line == 1 and s.sections == "profiles" and len(s.rows) == 8
    assert adf.axis_label("Age", s) == "Age (ka BP)"
    assert s.col_units["Temperature"] == "°C" and s.col_units["Depth"] == "m"
    assert s.rows[3][-1] == "Rows 3–6" and s.rows[4][-1] == "Rows 8–11"
    assert read(path, region=area, header_row=1).rows == s.rows
    req = dict(table=path.name, sheet="Raw", region=area, render="lazy", understand=False)
    out = propose(client, **req, hint="Temperature through time").get_json()
    a, b = out["items"]
    assert [a["quantity"], b["quantity"]] == ["Temperature", "Depth"]
    assert a["values"]["x"] == "Age" and a["values"]["group"] == "Block"
    assert [a["error"], b["error"]] == ["unknown", "sd"]
    assert a["facts"]["drawn"] == 7 and a["facts"]["skipped_missing"] == 1
    assert b["facts"]["drawn"] == 8
    assert [layer["mark"] for layer in a["values"]["layers"]] == ["points"]
    reverse = propose(client, **req, hint="Depth over time").get_json()
    assert reverse["items"][0]["quantity"] == "Depth"
    assert commit(client, out["session"], a["id"]).get_json()["data_check"] == "verified"
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", "profiles", s.section_details, area) == (
        s.columns,
        s.rows,
    )
    rows[1][3] = "m"
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(book(data, rows), "Raw", "profiles", s.section_details, area)


@pytest.mark.parametrize(
    "i,j,v",
    [
        (1, 5, "m/s"),
        (0, 3, "Depth-error"),
        (5, 3, -1),
        (5, 2, None),
        (8, 1, 2),
        (9, 0, "A2"),
        (7, 1, "Age"),
    ],
)
def test_misaligned_runs_remain_separate(i, j, v):
    rows = profiles()
    rows[i][j] = v
    cells = [["" if value is None else str(value) for value in r] for r in rows if r]
    assert adf.sample_profiles(cells, [n for n, r in enumerate(rows, 1) if r]) is None
