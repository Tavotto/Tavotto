# ruff: noqa: F811 - project 是测试夹具
"""日期 + 时刻要保留日内变化。只有时刻的完整轮次按原行序分开，不推断日期、处理或配对。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_first_choice import _proposed_items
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
        *[[f"{h}:00", 10 + h + i, 17 + i + h / 100] for i in range(3) for h in range(0, 24, 4)],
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


def treated(col="dose", settings=(10, 20, 40), head=("time", "response")):
    """每一轮换一个条件：第二列是条件，不是测量值。"""
    return [
        [head[0], col, head[1]],
        *[
            [f"{h}:00", settings[i], 1.5 + h + 7 * i + h * i / 50]
            for i in range(len(settings))
            for h in range(0, 24, 3)
        ],
    ]


@pytest.mark.parametrize(
    "rows,x,y,group",
    [
        (treated(), "time", "response", "dose"),
        (treated("replicate", (1, 2, 3)), "time", "response", "replicate"),
        (treated("Plate", (1, 2), ("Time", "OD600")), "Time", "OD600", "Plate"),
        (treated("剂量", (10, 20, 40), ("时间", "响应")), "时间", "响应", "剂量"),
        ([[r[0], r[2], r[1]] for r in treated()], "time", "response", "dose"),
    ],
)
def test_a_setting_that_holds_within_each_cycle_is_the_group(tmp_path, rows, x, y, group):
    csv(tmp_path, rows)
    s = adf.inspect_data_source(tmp_path / "c.csv", v2=True)
    assert s.clock_mode == "cycles" and len(s.columns) == 3
    top = _proposed_items(tmp_path)[0]["values"]
    assert (top["x"], top["y"], top["group"]) == (x, [y], group)


@pytest.mark.parametrize(
    "rows",
    [
        treated(settings=("low", "mid", "high")),
        treated(settings=(0.5, 1.5, 2.5)),
        [["time", "dose", "plate", "response"]] + [[t, d, d // 10, v] for t, d, v in treated()[1:]],
        [["time", "flag"]] + [[f"{h % 24}:00", int(6 <= h % 24 < 18)] for h in range(0, 48, 3)],
    ],
)
def test_unclear_settings_or_no_measurement_keep_the_table_as_written(tmp_path, rows):
    s = adf.inspect_data_source(csv(tmp_path, rows), v2=True)
    assert not s.clock_mode and len(s.columns) == len(rows[0])


@pytest.mark.parametrize(
    "rows,x,y,group",
    [
        (treated(), "time", "response", "dose"),
        (treated("replicate", (1, 2, 3)), "time", "response", "replicate"),
        (treated("剂量", (10, 20, 40), ("时间", "响应")), "时间", "响应", "剂量"),
    ],
)
def test_picking_the_setting_as_x_keeps_time_as_the_group(tmp_path, rows, x, y, group):
    csv(tmp_path, rows)
    for answers in ({"x": group, "y": y}, {"x": group}):
        picked = _proposed_items(tmp_path, answers=answers)[0]
        values = picked["values"]
        assert (values["x"], values["y"], values["group"]) == (group, [y], x)
        assert picked["title_code"] == "line_points"


@pytest.mark.parametrize(
    "extra,values",
    [("light", lambda h: int(6 <= h % 24 < 18)), ("elapsed_h", lambda h: h)],
)
def test_flags_and_elapsed_time_are_not_the_result(tmp_path, extra, values):
    rows = [["time", extra, "activity"]] + [
        [f"{h % 24}:00", values(h), 3 + (h * 7) % 53 + h / 100] for h in range(0, 48, 3)
    ]
    csv(tmp_path, rows)
    assert _proposed_items(tmp_path)[0]["values"]["y"] == ["activity"]


def test_picking_another_x_does_not_bring_the_cycle_number_along(tmp_path):
    csv(tmp_path, cycles())
    top = _proposed_items(tmp_path, answers={"x": "signal", "y": "mass"})[0]
    values = top["values"]
    assert (values["x"], values["y"], values["group"]) == ("signal", ["mass"], "time")
    assert top["title_code"] == "scatter"


@pytest.mark.parametrize(
    "col,settings,step",
    [("dose", (10, 20, 40), 2), ("dose", (10, 20, 40), 1), ("剂量", (1, 2, 3), 2)],
)
def test_too_many_hours_to_group_keep_the_table_as_written(tmp_path, col, settings, step):
    rows = [["time", col, "response"]] + [
        [f"{h}:00", value, 1.5 + h + 7 * i + h * i / 50]
        for i, value in enumerate(settings)
        for h in range(0, 24, step)
    ]
    s = adf.inspect_data_source(csv(tmp_path, rows), v2=True)
    assert not s.clock_mode and s.rows[1][0] == f"{step}:00"


@pytest.mark.parametrize(
    "col,settings",
    [
        ("dose", tuple(range(10, 80, 10))),
        ("剂量", tuple(range(10, 90, 10))),
        ("sample id", (1, 2, 3)),
    ],
)
def test_a_setting_that_cannot_group_keeps_the_table_as_written(tmp_path, col, settings):
    """轮次号只在条件列接得住分组时才省掉。"""
    s = adf.inspect_data_source(csv(tmp_path, treated(col, settings)), v2=True)
    assert not s.clock_mode


@pytest.mark.parametrize(
    "answers", [{"x": "time", "y": "dose"}, {"y": "dose"}, {"x": "response", "y": "dose"}]
)
@pytest.mark.parametrize("col", ["dose", "剂量"])
def test_a_picked_column_is_not_taken_back_as_the_group(tmp_path, answers, col):
    csv(tmp_path, treated(col))
    answers = {k: col if v == "dose" else v for k, v in answers.items()}
    values = _proposed_items(tmp_path, answers=answers)[0]["values"]
    assert values["y"] == [col] and values["group"] != col
    assert values["x"] == answers.get("x", values["x"])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"answers": {"y": "dose"}},
        {"hint": "y=dose"},
        {"hint": "纵轴用 dose"},
        {"hint": "x=dose"},
    ],
)
def test_the_user_choice_of_the_setting_is_not_pooled_or_ignored(tmp_path, kwargs):
    csv(tmp_path, treated())
    values = _proposed_items(tmp_path, **kwargs)[0]["values"]
    assert values["group"] == "time"
    assert {values["x"], *values["y"]} == {"dose", "response"}


@pytest.mark.parametrize("hint", ["compare by dose", "按 dose 分组", "plot response"])
def test_naming_the_setting_without_an_axis_keeps_it_as_the_group(tmp_path, hint):
    csv(tmp_path, treated())
    values = _proposed_items(tmp_path, hint=hint)[0]["values"]
    assert (values["x"], values["y"], values["group"]) == ("time", ["response"], "dose")


def test_turning_grouping_off_does_not_draw_the_setting_as_a_reading(tmp_path):
    csv(tmp_path, treated())
    values = _proposed_items(tmp_path, answers={"group": "none"})[0]["values"]
    assert (values["y"], values["group"]) == (["response"], None)
