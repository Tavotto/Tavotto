# ruff: noqa: F811 - project 是测试夹具
"""日期 + 时刻要保留日内变化。只有时刻的完整轮次按原行序分开，不推断日期、处理或配对。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def wind():
    return [
        ["日期", "时间", "气温℃", "地面风速m/s", "风向°"],
        *[
            [f"2025-06-{d:02d}", h / 24, 25 + h / 3, 1 + (h + d) % 5 / 5, (350 + 7 * h) % 360]
            for d in (1, 2)
            for h in range(24)
        ],
    ]


def cycles():
    return [
        ["time", "signal", "mass"],
        *[[f"{h}:00", 10 + h + i, 17 + i] for i in range(3) for h in range(0, 24, 4)],
    ]


def csv(tmp_path, rows):
    p = tmp_path / "c.csv"
    p.write_text("\n".join(",".join(map(str, row)) for row in rows), encoding="utf-8")
    return p


@pytest.mark.parametrize("source", ["xlsx", "csv"])
def test_distinct_hours_reach_the_committed_figure(project, source):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    if source == "xlsx":
        p = book(data, wind())
        s = read(p)
        assert s.rows[3][0] == "2025-06-01T03:00:00"
        assert s.rows[-1][0] == "2025-06-02T23:00:00"
        assert len({r[0] for r in s.rows}) == 48
    else:
        p = csv(data, cycles())
        s = adf.inspect_data_source(p, v2=True)
        assert [r[-1] for r in s.rows] == ["#1"] * 6 + ["#2"] * 6 + ["#3"] * 6
        assert len(s.rows) == 18 and s.rows[5][0] == "20"
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    if source == "xlsx":
        assert top["title_code"] == "trend_facets"
        assert top["values"]["y"] == s.columns[3:]
        assert top["values"]["panels"] == [0, 1]
        assert [layer["mark"] for layer in top["values"]["layers"]] == ["points"]
    else:
        assert top["title_code"] == "line_points"
        assert top["values"]["x"] == "time" and top["values"]["group"] == s.columns[-1]
        assert top["values"]["y"] == ["signal"]
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"
    (script,) = (data / "tavotto_figures").glob("*_figure*.py")
    code = script.read_text("utf-8")
    assert "tp.clock_table(" in code
    if source == "csv":
        assert "time (h)" in code


@pytest.mark.parametrize(
    "row,col,cell",
    [
        (0, 1, "exposure"),
        (12, 1, 0.01),
        (15, 0, "2025-06-01T12:00"),
        (25, 0, "2025-06-01"),
        (3, 1, None),
    ],
)
def test_calendar_requires_a_real_daily_grid(tmp_path, row, col, cell):
    rows = wind()
    rows[row][col] = cell
    s = read(book(tmp_path, rows))
    assert not s.clock_mode and s.rows[0][0] == "2025-06-01"


@pytest.mark.parametrize(
    "row,col,cell",
    [
        (0, 0, "elapsed"),
        (7, 0, "1:00"),
        (9, 0, "12:00"),
        (18, 0, "25:00"),
        (12, 2, "day"),
        (4, 0, ""),
    ],
)
def test_ambiguous_sweeps_do_not_invent_groups(tmp_path, row, col, cell):
    rows = cycles()
    rows[row][col] = cell
    s = adf.inspect_data_source(csv(tmp_path, rows), v2=True)
    assert not s.clock_mode and len(s.columns) == 3


def test_no_time_inference_for_v1_or_numeric_fraction_in_csv(tmp_path):
    assert not adf.inspect_data_source(csv(tmp_path, cycles())).clock_mode
    assert not adf.inspect_data_source(csv(tmp_path, wind()), v2=True).clock_mode
