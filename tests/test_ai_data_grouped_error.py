# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""类别 × 几个系列、各带误差列（ADR 0178 修订 2026-12-23）：全部系列并排画；配不齐、误差说不清或混着的表照旧。"""

from __future__ import annotations

import pytest

from tests.test_ai_data_forest import ask, codes
from tests.test_ai_data_propose import commit, project  # noqa: F401

HEADER = ["Condition", "Reference", "Reference_SD", "Treated", "Treated_SD"]
ROWS = [
    ("Control", 18.4, 1.1, 22.6, 1.3),
    ("Low", 20.1, 1.2, 26.3, 1.5),
    ("High", 23.0, 1.4, 30.2, 1.7),
]


def stacked(out):
    return [i for i in out.get("items") or [] if len(i["values"]["y"]) == 2]


@pytest.mark.parametrize("which", [0, 1])
def test_every_series_is_drawn_with_its_own_errors(project, which):
    _m, client, figs, _s = project
    out = ask(client, figs, HEADER, ROWS)
    assert codes(out) == ["points_err", "bar_err"]
    assert out["roles"]["x"] == "Condition" and out["roles"]["y"] == ["Reference", "Treated"]
    item = out["items"][which]
    assert "error_column" not in item and "replicates" not in item["values"]
    assert [(c["y"], c["column"], c["kind"], c["stated"]) for c in item["error_columns"]] == [
        ("Reference", "Reference_SD", "sd", True),
        ("Treated", "Treated_SD", "sd", True),
    ]
    assert (item["facts"]["rows"], item["facts"]["drawn"]) == (3, 3)
    done = commit(client, out["session"], item["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    script = path.read_text("utf-8")
    assert "STACK_ERRS = ['Reference_SD', 'Treated_SD']" in script and "YLABEL = ''" in script


def test_each_error_stays_with_its_own_value():
    from tavotto.engine import ai_data_figure as adf

    header, rows = adf.apply_stack(
        HEADER,
        [[str(c) for c in r] for r in ROWS],
        ["Reference", "Treated"],
        "value",
        "group",
        "Condition",
        ["Reference", "Treated"],
        errs=["Reference_SD", "Treated_SD"],
    )
    assert header == ["Condition", "value", "error", "group"]
    assert rows[0] == ["Control", "18.4", "1.1", "Reference"]
    assert rows[5] == ["High", "30.2", "1.7", "Treated"]


@pytest.mark.parametrize(
    ("header", "rows"),
    [
        ([*HEADER[:4], "Treated_SEM"], ROWS),  # 一列 SD、一列 SEM：放在一张图上没法比
        ([*HEADER[:4], "Treated_err"], ROWS),  # 没写是哪种误差
        (HEADER, [*ROWS[:2], ("Low", 23.0, 1.4, 30.2, 1.7)]),  # 类别重复
        (HEADER, [*ROWS[:2], ("High", 23.0, 1.4, "", 1.7)]),  # 缺一格
        (HEADER, [*ROWS[:2], ("High", 23.0, -1.4, 30.2, 1.7)]),  # 误差是负的
        ([*HEADER, "pH"], [(*r, 7.0 + i) for i, r in enumerate(ROWS)]),  # 有一列没有误差
        (["Condition", "A_mM", "A_SD", "B_mV", "B_SD"], ROWS),  # 单位不同
    ],
)
def test_tables_that_do_not_pair_up_are_left_alone(project, header, rows):
    _m, client, figs, _s = project
    assert not [
        i for i in stacked(ask(client, figs, header, rows)) if i["title_code"] == "points_err"
    ]


def test_negative_values_get_no_bars(project):
    _m, client, figs, _s = project
    rows = [(r[0], -r[1], *r[2:]) for r in ROWS]
    assert codes(ask(client, figs, HEADER, rows)) == ["points_err"]


def test_one_series_can_still_be_picked(project):
    _m, client, figs, _s = project
    out = ask(client, figs, HEADER, ROWS, answers={"y": "Treated"})
    assert out["roles"]["y"] == ["Treated"] and not stacked(out)
